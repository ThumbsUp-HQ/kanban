# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Incremental, secret-scrubbed transcript collector for workflow gate executions (KAN-580)."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Final

from kanban.security.scrubber import scrub_transcript_payload, scrub_transcript_text

__all__ = [
    "MAX_PREVIEW_CHARS",
    "MAX_SERIALIZED_ARRAY_BYTES",
    "TranscriptCollector",
]

MAX_PREVIEW_CHARS: Final[int] = 16_384
MAX_SERIALIZED_ARRAY_BYTES: Final[int] = 900_000
MAX_HARNESS_METADATA_BYTES: Final[int] = 56_000
_MAX_PROOF_RECEIPT_BYTES: Final[int] = 4096


def _truncate_harness_metadata(scrubbed_meta: dict[str, Any]) -> dict[str, Any]:
    if len(json.dumps(scrubbed_meta).encode("utf-8")) <= MAX_HARNESS_METADATA_BYTES:
        return scrubbed_meta
    preserved_receipt = scrubbed_meta.get("proof_receipt")
    truncated: dict[str, Any] = {"truncated": True}
    if (
        isinstance(preserved_receipt, dict)
        and len(json.dumps(preserved_receipt).encode("utf-8")) <= _MAX_PROOF_RECEIPT_BYTES
    ):
        truncated["proof_receipt"] = preserved_receipt
    return truncated


def _bound_text(text: str, max_chars: int = MAX_PREVIEW_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n...[truncated]"


@dataclass
class TranscriptCollector:
    """Incremental collector capturing turns, tool calls, and streams across gate harnesses."""

    harness_kind: str = "in_app_sdk"
    harness_label: str = ""
    provider_kind: str | None = None
    model_id: str | None = None
    outcome_status: str = "running"
    is_partial: bool = False
    error_code: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    duration_ms: int | None = None
    started_at: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC))
    completed_at: dt.datetime | None = None
    messages: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    harness_metadata: dict[str, Any] = field(default_factory=dict)
    _start_mono: float = field(default_factory=time.monotonic, repr=False)
    _ephemeral_token: str | bytes | bytearray | None = field(default=None, repr=False)
    _verdict_nonce: str | None = field(default=None, repr=False)

    def bind_secrets(
        self,
        *,
        ephemeral_token: str | bytes | bytearray | None = None,
        verdict_nonce: str | None = None,
    ) -> None:
        """Bind execution-scoped secrets so they are redacted in every recorded entry."""
        if ephemeral_token is not None:
            self._ephemeral_token = ephemeral_token
        if verdict_nonce is not None:
            self._verdict_nonce = verdict_nonce

    def _scrub(self, payload: Any) -> Any:  # noqa: ANN401
        return scrub_transcript_payload(
            payload,
            ephemeral_token=self._ephemeral_token,
            verdict_nonce=self._verdict_nonce,
        )

    def _scrub_str(self, text: str) -> str:
        secrets: list[str] = []
        if self._ephemeral_token:
            if isinstance(self._ephemeral_token, (bytes, bytearray)):
                tok = bytes(self._ephemeral_token).decode("utf-8", errors="ignore")
            else:
                tok = self._ephemeral_token
            if tok:
                secrets.append(tok)
        if self._verdict_nonce:
            secrets.append(self._verdict_nonce)
        return scrub_transcript_text(text, extra_secrets=secrets)

    def record_message(
        self,
        role: str,
        content: str,
        *,
        turn_index: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Append a scrubbed conversation turn or system/stream message."""
        idx = turn_index if turn_index is not None else len(self.messages)
        entry: dict[str, Any] = {
            "turn_index": idx,
            "role": role,
            "content": _bound_text(self._scrub_str(content)),
            "recorded_at": dt.datetime.now(dt.UTC).isoformat(),
        }
        if metadata:
            entry["metadata"] = self._scrub(metadata)
        self.messages.append(entry)

    def record_tool_call(  # noqa: PLR0913
        self,
        *,
        call_id: str,
        turn_index: int,
        tool_name: str,
        args: Any,  # noqa: ANN401
        output_preview: str,
        output_bytes: int,
        duration_ms: float,
        status: str,
        raw_output: str | None = None,
        raw_output_bytes: int | None = None,
        delivered_output: str | None = None,
        delivered_bytes: int | None = None,
        raw_sha256: str | None = None,
        delivered_sha256: str | None = None,
        truncated: bool = False,
        truncation_reason: str | None = None,
        framing_verified: bool = True,
        image_sha256: str | None = None,
        image_dims: str | None = None,
        image_mime: str | None = None,
        image_delivery_status: str | None = None,
    ) -> None:
        """Append a scrubbed tool call invocation record with post-scrub delivery digests."""
        source_delivered = delivered_output if delivered_output is not None else output_preview
        scrubbed_delivered = self._scrub_str(source_delivered)
        eff_preview = _bound_text(scrubbed_delivered)
        eff_delivered_bytes = (
            max(0, int(delivered_bytes))
            if delivered_bytes is not None
            else (
                len(scrubbed_delivered.encode("utf-8", errors="replace"))
                if delivered_output is not None
                else max(0, int(output_bytes))
            )
        )
        eff_delivered_sha256 = (
            delivered_sha256
            or hashlib.sha256(scrubbed_delivered.encode("utf-8", errors="replace")).hexdigest()
        )
        eff_raw_bytes = (
            max(0, int(raw_output_bytes))
            if raw_output_bytes is not None
            else max(0, int(output_bytes))
        )
        if raw_sha256 is not None:
            eff_raw_sha256: str | None = raw_sha256
        elif raw_output is not None:
            scrubbed_raw = self._scrub_str(raw_output)
            eff_raw_sha256 = hashlib.sha256(
                scrubbed_raw.encode("utf-8", errors="replace")
            ).hexdigest()
        elif not truncated:
            eff_raw_sha256 = eff_delivered_sha256
        else:
            eff_raw_sha256 = None

        entry: dict[str, Any] = {
            "call_id": call_id,
            "turn_index": int(turn_index),
            "tool_name": tool_name,
            "args_redacted": self._scrub(args),
            "output_preview": eff_preview,
            "output_bytes": max(0, int(output_bytes)),
            "raw_output_bytes": eff_raw_bytes,
            "delivered_bytes": eff_delivered_bytes,
            "raw_sha256": eff_raw_sha256,
            "delivered_sha256": eff_delivered_sha256,
            "truncated": bool(truncated),
            "truncation_reason": truncation_reason,
            "framing_verified": bool(framing_verified),
            "duration_ms": max(0, round(float(duration_ms))),
            "status": status,
        }
        if image_sha256 is not None:
            entry["image_sha256"] = image_sha256
        if image_dims is not None:
            entry["image_dims"] = image_dims
        if image_mime is not None:
            entry["image_mime"] = image_mime
        if image_delivery_status is not None:
            entry["image_delivery_status"] = image_delivery_status
        self.tool_calls.append(entry)

    def record_stream(
        self,
        stream_name: str,
        text: str,
        *,
        is_partial: bool = False,
    ) -> None:
        """Record stdout/stderr stream output into harness_metadata and messages."""
        scrubbed = _bound_text(self._scrub_str(text))
        if not scrubbed:
            return
        self.harness_metadata[f"{stream_name}_preview"] = scrubbed
        self.harness_metadata[f"{stream_name}_bytes"] = len(text.encode("utf-8", errors="replace"))
        if is_partial:
            self.is_partial = True
        self.record_message(
            role=stream_name,
            content=scrubbed,
            metadata={"is_partial": is_partial},
        )

    def add_tokens(self, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        """Accumulate token usage counters."""
        if prompt_tokens > 0:
            self.prompt_tokens = (self.prompt_tokens or 0) + int(prompt_tokens)
        if completion_tokens > 0:
            self.completion_tokens = (self.completion_tokens or 0) + int(completion_tokens)

    def set_outcome(
        self,
        status: str,
        *,
        is_partial: bool | None = None,
        error_code: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        """Finalize outcome status, partial flag, error_code, and elapsed duration."""
        self.outcome_status = status
        if is_partial is not None:
            self.is_partial = is_partial
        if error_code is not None:
            self.error_code = error_code
        if duration_ms is not None:
            self.duration_ms = max(0, int(duration_ms))
        elif self.duration_ms is None:
            self.duration_ms = max(0, round((time.monotonic() - self._start_mono) * 1000.0))
        if self.completed_at is None:
            self.completed_at = dt.datetime.now(dt.UTC)

    def to_persisted_fields(
        self,
        *,
        ephemeral_token: str | bytes | bytearray | None = None,
        verdict_nonce: str | None = None,
    ) -> dict[str, Any]:
        """Return scrubbed, size-bounded fields ready for WorkflowGateTranscript persistence."""
        if ephemeral_token is not None or verdict_nonce is not None:
            self.bind_secrets(ephemeral_token=ephemeral_token, verdict_nonce=verdict_nonce)

        scrubbed_messages: list[dict[str, Any]] = self._scrub(self.messages)
        scrubbed_tools: list[dict[str, Any]] = self._scrub(self.tool_calls)
        scrubbed_meta: dict[str, Any] = self._scrub(self.harness_metadata)

        # Enforce DB JSONB size limits cleanly
        while (
            len(scrubbed_messages) > 1
            and len(json.dumps(scrubbed_messages).encode("utf-8")) > MAX_SERIALIZED_ARRAY_BYTES
        ):
            scrubbed_messages.pop(0)
            scrubbed_meta["messages_truncated"] = True

        # Compact tool output_preview to 512 chars before FIFO dropping tool call entries.
        if len(json.dumps(scrubbed_tools).encode("utf-8")) > MAX_SERIALIZED_ARRAY_BYTES:
            for t_entry in scrubbed_tools:
                preview_val = t_entry.get("output_preview")
                if isinstance(preview_val, str) and len(preview_val) > 512:  # noqa: PLR2004
                    t_entry["output_preview"] = preview_val[:512]
                    scrubbed_meta["tool_previews_compacted"] = True

        while (
            len(scrubbed_tools) > 1
            and len(json.dumps(scrubbed_tools).encode("utf-8")) > MAX_SERIALIZED_ARRAY_BYTES
        ):
            scrubbed_tools.pop(0)
            scrubbed_meta["tool_calls_truncated"] = True

        scrubbed_meta = _truncate_harness_metadata(scrubbed_meta)

        raw_llm_turns = scrubbed_meta.get("llm_turn_count")
        if isinstance(raw_llm_turns, int) and not isinstance(raw_llm_turns, bool):
            eff_turn_count = raw_llm_turns
        else:
            assistant_turns = sum(1 for m in scrubbed_messages if m.get("role") == "assistant")
            eff_turn_count = assistant_turns if assistant_turns > 0 else len(scrubbed_messages)

        elapsed_ms = self.duration_ms
        if elapsed_ms is None:
            elapsed_ms = max(0, round((time.monotonic() - self._start_mono) * 1000.0))

        canonical = json.dumps(
            {
                "harness_kind": self.harness_kind,
                "harness_label": self.harness_label,
                "outcome_status": self.outcome_status,
                "is_partial": self.is_partial,
                "messages": scrubbed_messages,
                "tool_calls": scrubbed_tools,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        digest = hashlib.sha256(canonical).digest()

        return {
            "harness_kind": self.harness_kind,
            "harness_label": self.harness_label,
            "provider_kind": self.provider_kind,
            "model_id": self.model_id,
            "outcome_status": self.outcome_status,
            "is_partial": self.is_partial,
            "error_code": self.error_code,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "turn_count": eff_turn_count,
            "tool_call_count": len(scrubbed_tools),
            "duration_ms": elapsed_ms,
            "harness_metadata": scrubbed_meta,
            "messages_json": scrubbed_messages,
            "tool_calls_json": scrubbed_tools,
            "transcript_sha256": digest,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }
