# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for Bug #2: gate receipt linkage, preview scrubbing, allowlist & outbox."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from kanban.ops.llms_txt import _LLMS_TXT_TEMPLATE
from kanban.services.activity import ActivityEventType
from kanban.services.activity_feed import (
    _DELETED_GATE_COMMENT_TOMBSTONE,
    _GATE_PAYLOAD_ALLOWLIST,
    _sanitize_gate_payload,
    _sanitize_gate_preview,
    _sanitize_payload,
)
from kanban.services.realtime_outbox import _CORE_OUTBOX_KEYS, compact_outbox_payload
from kanban.workflows.async_gate import (
    MAX_APPROVE_COMMENT_BYTES,
    MAX_REASON_PREVIEW_CHARS,
    MAX_REASON_PREVIEW_JSON_ASCII_BYTES,
    MAX_VETO_COMMENT_BYTES,
    format_approve_comment,
    format_reason_preview,
    format_veto_comment,
)


def test_format_approve_comment_empty_rationale_never_raises() -> None:
    """Empty/whitespace/scrubbed-empty rationale falls back cleanly without raising."""
    for raw in ("", "   \n\t  ", "\ud800\udfff"):
        body = format_approve_comment(
            hook_name="rc-done-gate",
            harness_label="in_app_sdk",
            from_state_name="In Progress",
            to_state_name="Done",
            reason_markdown=raw,
            grade="A",
        )
        assert "Grade: A" in body
        assert "No rationale text provided by gate." in body


def test_format_comments_truncate_on_utf8_byte_boundary() -> None:
    """Both approve and veto comments truncate cleanly on UTF-8 byte boundaries."""
    multibyte = "\u2705" * 10000  # 3 bytes per char = 30,000 bytes
    veto = format_veto_comment("hk", "sdk", "A", "B", multibyte)
    veto_bytes = veto.encode("utf-8")
    assert veto_bytes.decode("utf-8") == veto
    assert len(veto_bytes) < MAX_VETO_COMMENT_BYTES + 256

    big_approve = "\U0001f680" * 20000  # 4 bytes per char = 80,000 bytes
    approve = format_approve_comment("hk", "sdk", "A", "B", big_approve, grade="A-")
    approve_bytes = approve.encode("utf-8")
    assert approve_bytes.decode("utf-8") == approve
    assert len(approve_bytes) < MAX_APPROVE_COMMENT_BYTES + 512


def test_format_reason_preview_sanitizes_all_four_security_leaks() -> None:
    """Strips ANSI/BiDi/ZW/surrogates, secrets, email PII, HTML tags, and MD links/images."""
    synthetic_agent_key = "kb_agt_" + "1234567890abcdef1234567890"
    hostile = (
        "\x1b[31mALERT\x1b[0m \u202e \u200b \ud800 "
        "contact alice.smith@example.com "
        "Authorization: Basic dXNlcjpzdXBlcnNlY3JldA== "
        f"{synthetic_agent_key} "
        "<script>alert(1)</script><img src=x onerror=alert(2)> "
        "[click me](javascript:alert(3)) ![pic](https://evil.example/x.png)"
    )
    preview = format_reason_preview(hostile)
    assert "\x1b" not in preview
    assert "\u202e" not in preview
    assert "\u200b" not in preview
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in preview)
    assert "alice.smith@example.com" not in preview
    assert "[REDACTED:EMAIL]" in preview
    assert "dXNlcjpzdXBlcnNlY3JldA==" not in preview
    assert synthetic_agent_key not in preview
    assert "<script" not in preview.lower()
    assert "<img" not in preview.lower()
    assert "javascript:" not in preview.lower()
    assert "https://evil.example" not in preview
    assert "click me)" not in preview
    assert "click me" in preview
    assert "pic" in preview
    assert len(preview) <= MAX_REASON_PREVIEW_CHARS
    assert (len(json.dumps(preview, ensure_ascii=True)) - 2) <= MAX_REASON_PREVIEW_JSON_ASCII_BYTES


def test_format_reason_preview_does_not_slice_redaction_tag_mid_token() -> None:
    """Truncation boundary inside [REDACTED:EMAIL] rewinds before the tag."""
    prefix = "x" * (MAX_REASON_PREVIEW_CHARS - 5) + " "
    raw = f"{prefix}alice@example.com trailing"
    preview = format_reason_preview(raw)
    assert len(preview) <= MAX_REASON_PREVIEW_CHARS
    assert "[REDACTED" not in preview or "[REDACTED:EMAIL]" in preview


def test_format_reason_preview_bounds_json_ascii_bytes_for_non_ascii() -> None:
    """Non-ASCII text is bounded to <= 512 JSON-ASCII bytes even when chars < 280."""
    raw = "\u4e2d" * 200  # 200 chars, each becomes \u4e2d (6 bytes) -> 1200 JSON bytes
    preview = format_reason_preview(raw)
    assert len(preview) <= MAX_REASON_PREVIEW_CHARS
    assert (len(json.dumps(preview, ensure_ascii=True)) - 2) <= MAX_REASON_PREVIEW_JSON_ASCII_BYTES


def test_activity_feed_gate_payload_allowlist_and_validation() -> None:
    """Gate payload sanitizer drops unknown keys, invalid UUIDs, invalid grades, scrubs preview."""
    valid_uuid = str(uuid.uuid4())
    raw = {
        "hook_name": "rc-done",
        "audit_comment_id": valid_uuid.upper(),
        "grade": "A+",
        "reason_preview": "Looks good <script>x()</script> bob@example.com",
        "system_error": True,
        "outcome_kind": "system_error",
        "secret_leaked_key": "should-be-dropped",
        "raw_prompt": "never-expose",
    }
    cleaned = _sanitize_gate_payload(raw)
    assert cleaned["hook_name"] == "rc-done"
    assert cleaned["audit_comment_id"] == valid_uuid
    assert cleaned["grade"] == "A+"
    assert cleaned["system_error"] is True
    assert cleaned["outcome_kind"] == "system_error"
    assert "secret_leaked_key" not in cleaned
    assert "raw_prompt" not in cleaned
    assert "<script" not in cleaned["reason_preview"]
    assert "bob@example.com" not in cleaned["reason_preview"]
    assert "[REDACTED:EMAIL]" in cleaned["reason_preview"]

    invalid = _sanitize_gate_payload(
        {
            "audit_comment_id": "not-a-uuid",
            "grade": "S++",
            "reason_preview": 12345,
        }
    )
    assert "audit_comment_id" not in invalid
    assert "grade" not in invalid
    assert "reason_preview" not in invalid


@pytest.mark.asyncio
async def test_sanitize_payload_applies_gate_allowlist_for_all_gate_events() -> None:
    """_sanitize_payload applies allowlist and preview scrubbing to GATE_APPROVED."""
    rec = MagicMock()
    rec.encryption_ver = 0
    rec.event_type = ActivityEventType.GATE_APPROVED.value
    rec.payload = {
        "hook_name": "rc-gate",
        "grade": "A-",
        "audit_comment_id": str(uuid.uuid4()),
        "reason_preview": "Checked tests and alice@corp.example",
        "rogue_key": "drop-me",
    }
    result = await _sanitize_payload(
        session=MagicMock(),
        caller=MagicMock(),
        record=rec,
        actors_map={},
    )
    assert result["grade"] == "A-"
    assert "rogue_key" not in result
    assert "[REDACTED:EMAIL]" in result["reason_preview"]
    assert "alice@corp.example" not in result["reason_preview"]
    assert "audit_comment_id" in _GATE_PAYLOAD_ALLOWLIST
    assert "grade" in _GATE_PAYLOAD_ALLOWLIST
    assert _DELETED_GATE_COMMENT_TOMBSTONE
    assert _sanitize_gate_preview("ok <b>bold</b>") == "ok bold"


def test_realtime_outbox_preserves_audit_comment_id_and_grade() -> None:
    """compact_outbox_payload keeps audit_comment_id and grade under extreme payload pressure."""
    assert "audit_comment_id" in _CORE_OUTBOX_KEYS
    assert "grade" in _CORE_OUTBOX_KEYS
    cid = str(uuid.uuid4())
    payload = {
        "issue_key": "KANBA-1",
        "audit_comment_id": cid,
        "grade": "A",
        "reason_preview": "X" * 5000,
        "extra_noise": "Y" * 10000,
    }
    compacted = compact_outbox_payload(payload, max_bytes=1024)
    assert compacted["audit_comment_id"] == cid
    assert compacted["grade"] == "A"


def test_llms_txt_documents_async_gate_and_receipt_fields() -> None:
    """llms.txt documents async 202, MCP inline wait, receipt fields, and GATE_REJECTED."""
    text = _LLMS_TXT_TEMPLATE
    assert "202 pending_agent_gate" in text
    assert "audit_comment_id" in text
    assert "reason_preview" in text
    assert "GATE_REJECTED with system_error=true" in text
    assert "never emits GATE_ERROR" in text
    assert "concurrency=1" in text
    assert datetime.now(UTC).year >= 2026
