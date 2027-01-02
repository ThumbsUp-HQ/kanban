# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and mock-session tests for workpad and issue-tree push protection (KAN-963).

Verifies that both put_issue_workpad and tree_service enforce secret push
protection AFTER normalization (including fenced code blocks, HTML entities,
invisible chars, and free-text assignees) before persisting or binding attachments.
All synthetic credentials are constructed dynamically.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from database.models.issue_workpad import IssueWorkpad
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.issues.tree_service import (
    _normalize_description,
    _normalize_summary,
    _validate_resolved_node_assignees,
)
from kanban.issues.workpad_service import (
    MAX_WORKPAD_BYTES,
    get_issue_workpad,
    put_issue_workpad,
)


def _syn_aws() -> str:
    return "AK" + "IA" + "IOSFODNN7EXAMPLE"


def _syn_ghp() -> str:
    return "gh" + "p_" + ("Ab3dEf5gHi7jKl9mNp1Qr3St5Uv7Wx9Yz0Ab"[:36])


def _syn_shr() -> str:
    return "shr" + "_" + ("k9Xm2Pq7Rv4Lt8Wn1Bc5Df0Gh3Ja6YeUiOzM"[:36])


class _FakeScalarResult:
    def __init__(self, value: object) -> None:
        self._value = value

    def scalar_one_or_none(self) -> object:
        return self._value


def _make_session(existing: IssueWorkpad | None = None) -> AsyncMock:
    session = AsyncMock()
    session.execute = AsyncMock(return_value=_FakeScalarResult(existing))
    session.flush = AsyncMock()
    session.refresh = AsyncMock()
    session.add = lambda _obj: None
    return session


def _make_caller() -> PrincipalContext:
    return PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        token_scopes=("read", "write"),
    )


def _make_issue(caller: PrincipalContext) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        workspace_id=caller.workspace_id,
        project_id=uuid.uuid4(),
    )


@pytest.mark.parametrize(
    "payload",
    [
        f"Leak: {_syn_aws()}",
        f"```bash\nexport TOKEN={_syn_ghp()}\n```",
        f"<div>&#65;{_syn_aws()[1:]}</div>",
        f"Token {_syn_ghp()[:5]}\u200b{_syn_ghp()[5:]}",
        f"Share {_syn_shr()}",
        "DB_PASSWORD=sup3rS3cretPw/123",
    ],
)
async def test_put_issue_workpad_blocks_secrets_post_normalization(payload: str) -> None:
    """put_issue_workpad rejects secrets post-normalization before DB lock or bind."""
    caller = _make_caller()
    issue = _make_issue(caller)
    session = _make_session(existing=None)

    with (
        patch("kanban.issues.workpad_service.resolve_issue_ref", AsyncMock(return_value=issue)),
        patch("kanban.issues.workpad_service.require_capability", AsyncMock()),
        patch("kanban.issues.workpad_service.validate_caller_lease_and_fencing", AsyncMock()),
        patch(
            "kanban.issues.workpad_service.guard_and_bind_attachment_references", AsyncMock()
        ) as mock_bind,
        pytest.raises(ProblemException) as exc_info,
    ):
        await put_issue_workpad(session, caller, "KAN-963", payload)

    assert exc_info.value.status == 422
    assert exc_info.value.code == "SECRET_DETECTED_IN_PAYLOAD"
    assert exc_info.value.field == "body_markdown"
    mock_bind.assert_not_awaited()
    session.execute.assert_not_awaited()
    session.flush.assert_not_awaited()


async def test_put_issue_workpad_allows_clean_fenced_block_and_rejects_oversize() -> None:
    """Clean fenced code persists on create and update; oversized content maps properly."""
    caller = _make_caller()
    issue = _make_issue(caller)
    clean_md = (
        "```python\n"
        "digest = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'\n"
        "```"
    )
    session = _make_session(existing=None)

    with (
        patch("kanban.issues.workpad_service.resolve_issue_ref", AsyncMock(return_value=issue)),
        patch("kanban.issues.workpad_service.require_capability", AsyncMock()),
        patch("kanban.issues.workpad_service.validate_caller_lease_and_fencing", AsyncMock()),
        patch("kanban.issues.workpad_service.guard_and_bind_attachment_references", AsyncMock()),
    ):
        wp = await put_issue_workpad(session, caller, "KAN-963", clean_md)
        assert wp.body_markdown == clean_md
        assert wp.revision == 1

        # Update path rejects secret without mutating existing workpad
        existing = IssueWorkpad(
            id=uuid.uuid4(),
            workspace_id=issue.workspace_id,
            project_id=issue.project_id,
            issue_id=issue.id,
            principal_id=caller.principal_id,
            body_markdown=clean_md,
            revision=1,
            updated_at=datetime.now(UTC),
        )
        session_upd = _make_session(existing=existing)
        with pytest.raises(ProblemException) as exc_upd:
            await put_issue_workpad(
                session_upd,
                caller,
                "KAN-963",
                f"Updated {_syn_aws()}",
                expected_revision=1,
            )
        assert exc_upd.value.code == "SECRET_DETECTED_IN_PAYLOAD"
        assert existing.body_markdown == clean_md
        assert existing.revision == 1

        # CONTENT_TOO_LARGE from normalize_to_markdown maps to WORKPAD_PAYLOAD_TOO_LARGE
        from kanban.content.normalize import ContentNormalizeError  # noqa: PLC0415

        with (
            patch(
                "kanban.issues.workpad_service.normalize_to_markdown",
                side_effect=ContentNormalizeError("CONTENT_TOO_LARGE"),
            ),
            pytest.raises(ProblemException) as exc_large,
        ):
            await put_issue_workpad(session, caller, "KAN-963", "small")
        assert exc_large.value.status == 422
        assert exc_large.value.code == "WORKPAD_PAYLOAD_TOO_LARGE"

        # Direct byte check remains enforced
        with pytest.raises(ProblemException) as exc_bytes:
            await put_issue_workpad(session, caller, "KAN-963", "a" * (MAX_WORKPAD_BYTES + 1))
        assert exc_bytes.value.code == "WORKPAD_PAYLOAD_TOO_LARGE"

        # Non-size ContentNormalizeError maps to INVALID_UTF8_SURROGATE
        with (
            patch(
                "kanban.issues.workpad_service.normalize_to_markdown",
                side_effect=ContentNormalizeError("INVALID_UTF8_SURROGATE"),
            ),
            pytest.raises(ProblemException) as exc_norm,
        ):
            await put_issue_workpad(session, caller, "KAN-963", "bad")
        assert exc_norm.value.status == 422
        assert exc_norm.value.code == "INVALID_UTF8_SURROGATE"

        # Initial creation with non-zero expected_revision raises 412 PRECONDITION_FAILED
        with pytest.raises(ProblemException) as exc_cas0:
            await put_issue_workpad(session, caller, "KAN-963", "clean", expected_revision=2)
        assert exc_cas0.value.status == 412
        assert exc_cas0.value.code == "PRECONDITION_FAILED"

        # get_issue_workpad with explicit principal_id returns empty slot when absent
        empty_wp = await get_issue_workpad(session, caller, "KAN-963", principal_id=uuid.uuid4())
        assert empty_wp.revision == 0
        assert empty_wp.body_markdown == ""


def test_tree_service_normalizers_enforce_push_protection_post_normalize() -> None:
    """tree_service summary, description, and free-text assignees scan AFTER normalization."""
    entity_aws = f"&#65;{_syn_aws()[1:]}"
    split_ghp = f"{_syn_ghp()[:5]}\u200b{_syn_ghp()[5:]}"

    with pytest.raises(ProblemException) as exc_sum:
        _normalize_summary(f"<b>{entity_aws}</b>")
    assert exc_sum.value.status == 422
    assert exc_sum.value.code == "SECRET_DETECTED_IN_PAYLOAD"
    assert exc_sum.value.field == "summary"

    with pytest.raises(ProblemException) as exc_desc:
        _normalize_description(f"<div>{entity_aws}</div>")
    assert exc_desc.value.status == 422
    assert exc_desc.value.code == "SECRET_DETECTED_IN_PAYLOAD"
    assert exc_desc.value.field == "description_markdown"

    with pytest.raises(ProblemException) as exc_desc_zw:
        _normalize_description(f"```\n{split_ghp}\n```")
    assert exc_desc_zw.value.status == 422
    assert exc_desc_zw.value.code == "SECRET_DETECTED_IN_PAYLOAD"

    item: dict[str, Any] = {"assignee_entries": [(f"<b>{entity_aws}</b>", False, None)]}
    with pytest.raises(ProblemException) as exc_ft:
        _validate_resolved_node_assignees(item, set())
    assert exc_ft.value.status == 422
    assert exc_ft.value.code == "SECRET_DETECTED_IN_PAYLOAD"
    assert exc_ft.value.field == "assignees"

    # Clean values pass normalization and push protection
    assert _normalize_summary("Clean Tree Summary") == "Clean Tree Summary"
    assert _normalize_description("Clean description") == "Clean description"
    clean_item: dict[str, Any] = {"assignee_entries": [("Vendor QA", False, None)]}
    _validate_resolved_node_assignees(clean_item, set())
    assert clean_item["free_texts"] == ["Vendor QA"]


@pytest.mark.parametrize(
    ("label", "evasion"),
    [
        ("zwsp", "\u200b"),
        ("bidi_rlo", "\u202e"),
        ("c1_csi", "\u009b31m"),
        ("c1_osc", "\u009d0;title\x07"),
    ],
)
def test_tree_service_blocks_evasion_split_secrets_all_fields(label: str, evasion: str) -> None:
    """Zero-width, BiDi, and C1-ANSI split secrets are blocked across tree_service fields."""
    ghp = _syn_ghp()
    split_ghp = f"{ghp[:6]}{evasion}{ghp[6:]}"

    with pytest.raises(ProblemException) as exc_sum:
        _normalize_summary(f"Task {split_ghp}")
    assert exc_sum.value.code == "SECRET_DETECTED_IN_PAYLOAD", label
    assert exc_sum.value.field == "summary"

    with pytest.raises(ProblemException) as exc_desc:
        _normalize_description(f"```sh\nexport K={split_ghp}\n```")
    assert exc_desc.value.code == "SECRET_DETECTED_IN_PAYLOAD", label
    assert exc_desc.value.field == "description_markdown"

    item: dict[str, Any] = {"assignee_entries": [(split_ghp, False, None)]}
    with pytest.raises(ProblemException) as exc_ft:
        _validate_resolved_node_assignees(item, set())
    assert exc_ft.value.code == "SECRET_DETECTED_IN_PAYLOAD", label
    assert exc_ft.value.field == "assignees"
