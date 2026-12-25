# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Persistence, scrubbing, and retrieval helpers for workflow gate transcripts (KAN-580)."""

from __future__ import annotations

import datetime as dt
import json
import uuid  # noqa: TC003
from typing import TYPE_CHECKING, Any, Final

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text

from database.models.issues import Issue
from database.models.spine import ObjectRecord
from database.models.workflow import (
    WorkflowGateTranscript,
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
)
from kanban.api.problems import not_found
from kanban.api.timing import load_or_404
from kanban.security.permissions import Capability, evaluate_capabilities
from kanban.security.scrubber import scrub_transcript_payload
from kanban.services.issue_keys import resolve_issue_ref
from kanban.workflows.transcript_collector import (
    MAX_HARNESS_METADATA_BYTES,
    MAX_SERIALIZED_ARRAY_BYTES,
    TranscriptCollector,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext

__all__ = [
    "GateTranscriptEntryResponse",
    "GateTranscriptResponse",
    "build_transcript_api_url",
    "build_transcript_ui_link",
    "get_gate_transcript",
    "persist_gate_transcript",
    "persist_sync_hook_transcript",
]


class GateTranscriptEntryResponse(BaseModel):
    """Single hook invocation transcript within a gate execution."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    invocation_id: uuid.UUID | None = None
    hook_id: uuid.UUID | None = None
    hook_name: str
    hook_kind: str
    harness_kind: str
    harness_label: str
    provider_kind: str | None = None
    model_id: str | None = None
    outcome_status: str
    is_partial: bool = False
    error_code: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    turn_count: int = 0
    tool_call_count: int = 0
    duration_ms: int | None = None
    harness_metadata: dict[str, Any] = Field(default_factory=dict)
    messages: list[dict[str, Any]] = Field(default_factory=list)
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    transcript_sha256: str | None = None
    started_at: dt.datetime
    completed_at: dt.datetime | None = None
    created_at: dt.datetime


class GateTranscriptResponse(BaseModel):
    """REST response payload for a gate execution transcript."""

    model_config = ConfigDict(extra="forbid")

    execution_id: uuid.UUID
    issue_id: uuid.UUID
    issue_key: str | None = None
    project_id: uuid.UUID
    hook_id: uuid.UUID | None = None
    hook_name: str
    hook_kind: str
    harness_kind: str
    harness_label: str
    provider_kind: str | None = None
    model_id: str | None = None
    outcome_status: str
    is_partial: bool = False
    error_code: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    turn_count: int = 0
    tool_call_count: int = 0
    duration_ms: int | None = None
    harness_metadata: dict[str, Any] = Field(default_factory=dict)
    messages: list[dict[str, Any]] = Field(default_factory=list)
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    transcript_sha256: str | None = None
    started_at: dt.datetime
    completed_at: dt.datetime | None = None
    created_at: dt.datetime
    invoking_actor: dict[str, Any] | None = None
    entries: list[GateTranscriptEntryResponse] = Field(default_factory=list)


def build_transcript_api_url(issue_ref: str | uuid.UUID, execution_id: uuid.UUID) -> str:
    """Build canonical REST URL for fetching an execution's gate transcript."""
    return f"/api/v1/issues/{issue_ref}/gate-executions/{execution_id}/transcript"


def build_transcript_ui_link(execution_id: uuid.UUID | str) -> str:
    """Build in-app deep-link query fragment opening GateTranscriptModal."""
    return f"?gateTranscript={execution_id}"


_REDACTED_TOOL_PREVIEW_CHARS: Final[int] = 512


def _json_byte_len(val: object) -> int:
    return len(json.dumps(val, ensure_ascii=False, default=str).encode("utf-8"))


def _compact_single_entry(entry: dict[str, Any], *, is_tool: bool) -> dict[str, Any]:
    """Shrink oversized individual transcript entries to preserve DB size limits."""
    compacted = dict(entry)
    text_key = "output_preview" if is_tool else "content"
    raw_text = compacted.get(text_key)
    if isinstance(raw_text, str) and len(raw_text) > _REDACTED_TOOL_PREVIEW_CHARS:
        compacted[text_key] = raw_text[:_REDACTED_TOOL_PREVIEW_CHARS] + "\n...[truncated]"
        compacted["truncated"] = True
    if is_tool and _json_byte_len(compacted) > MAX_SERIALIZED_ARRAY_BYTES:
        compacted["args_redacted"] = {"truncated": True}
        compacted["truncated"] = True
    elif not is_tool and _json_byte_len(compacted) > MAX_SERIALIZED_ARRAY_BYTES:
        compacted.pop("metadata", None)
        compacted["truncated"] = True
    return compacted


def _bound_transcript_payloads(
    raw_meta: object,
    raw_msgs: object,
    raw_tools: object,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Enforce DB JSONB byte caps on harness_metadata, messages_json, and tool_calls_json."""
    meta: dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    msgs: list[dict[str, Any]] = (
        [dict(m) for m in raw_msgs if isinstance(m, dict)] if isinstance(raw_msgs, list) else []
    )
    tools: list[dict[str, Any]] = (
        [dict(t) for t in raw_tools if isinstance(t, dict)] if isinstance(raw_tools, list) else []
    )

    while len(msgs) > 1 and _json_byte_len(msgs) > MAX_SERIALIZED_ARRAY_BYTES:
        msgs.pop(0)
        meta["messages_truncated"] = True
    if len(msgs) == 1 and _json_byte_len(msgs) > MAX_SERIALIZED_ARRAY_BYTES:
        msgs[0] = _compact_single_entry(msgs[0], is_tool=False)
        if _json_byte_len(msgs) > MAX_SERIALIZED_ARRAY_BYTES:
            msgs = [
                {
                    "role": msgs[0].get("role", "system"),
                    "content": "...[truncated]",
                    "truncated": True,
                }
            ]
        meta["messages_truncated"] = True

    if _json_byte_len(tools) > MAX_SERIALIZED_ARRAY_BYTES:
        tools = [_compact_single_entry(t, is_tool=True) for t in tools]
        meta["tool_previews_compacted"] = True
    while len(tools) > 1 and _json_byte_len(tools) > MAX_SERIALIZED_ARRAY_BYTES:
        tools.pop(0)
        meta["tool_calls_truncated"] = True
    if len(tools) == 1 and _json_byte_len(tools) > MAX_SERIALIZED_ARRAY_BYTES:
        tools[0] = _compact_single_entry(tools[0], is_tool=True)
        if _json_byte_len(tools) > MAX_SERIALIZED_ARRAY_BYTES:
            tools = [{"tool_name": tools[0].get("tool_name", "unknown"), "truncated": True}]
        meta["tool_calls_truncated"] = True

    if _json_byte_len(meta) > MAX_HARNESS_METADATA_BYTES:
        max_receipt_bytes = 4096
        preserved_receipt = meta.get("proof_receipt")
        trunc_flags: dict[str, Any] = {
            k: bool(meta[k])
            for k in ("messages_truncated", "tool_calls_truncated", "tool_previews_compacted")
            if meta.get(k)
        }
        if (
            isinstance(preserved_receipt, dict)
            and _json_byte_len(preserved_receipt) <= max_receipt_bytes
        ):
            trunc_flags["proof_receipt"] = preserved_receipt
        meta = {"truncated": True, **trunc_flags}

    return meta, msgs, tools


async def persist_gate_transcript(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    issue_id: uuid.UUID,
    execution_id: uuid.UUID,
    invocation_id: uuid.UUID | None = None,
    hook_id: uuid.UUID | None = None,
    hook_name: str = "",
    hook_kind: str = "agent_interceptor",
    collector: TranscriptCollector | None = None,
    fields: dict[str, Any] | None = None,
    ephemeral_token: str | bytes | bytearray | None = None,
    verdict_nonce: str | None = None,
) -> WorkflowGateTranscript:
    """Persist or upsert a scrubbed WorkflowGateTranscript row inside the active transaction."""
    if fields is not None:
        data = dict(fields)
    elif collector is not None:
        data = collector.to_persisted_fields(
            ephemeral_token=ephemeral_token,
            verdict_nonce=verdict_nonce,
        )
    else:
        data = TranscriptCollector().to_persisted_fields(
            ephemeral_token=ephemeral_token,
            verdict_nonce=verdict_nonce,
        )

    scrubbed_meta, scrubbed_msgs, scrubbed_tools = _bound_transcript_payloads(
        scrub_transcript_payload(
            data.get("harness_metadata") or {},
            ephemeral_token=ephemeral_token,
            verdict_nonce=verdict_nonce,
        ),
        scrub_transcript_payload(
            data.get("messages_json") or [],
            ephemeral_token=ephemeral_token,
            verdict_nonce=verdict_nonce,
        ),
        scrub_transcript_payload(
            data.get("tool_calls_json") or [],
            ephemeral_token=ephemeral_token,
            verdict_nonce=verdict_nonce,
        ),
    )

    existing: WorkflowGateTranscript | None = None
    if invocation_id is not None:
        inv_res = await session.execute(
            select(WorkflowHookInvocation).where(WorkflowHookInvocation.id == invocation_id)
        )
        inv_row = inv_res.scalar_one_or_none()
        if inv_row is not None and (
            inv_row.workspace_id != workspace_id or inv_row.execution_id != execution_id
        ):
            not_found()

        res = await session.execute(
            select(WorkflowGateTranscript).where(
                WorkflowGateTranscript.workspace_id == workspace_id,
                WorkflowGateTranscript.execution_id == execution_id,
                WorkflowGateTranscript.invocation_id == invocation_id,
            )
        )
        existing = res.scalar_one_or_none()
        if existing is not None and (
            existing.issue_id != issue_id or existing.project_id != project_id
        ):
            not_found()

    if existing is not None:
        existing.hook_id = hook_id
        existing.hook_name = hook_name
        existing.hook_kind = hook_kind
        existing.harness_kind = str(data.get("harness_kind") or existing.harness_kind)
        existing.harness_label = str(data.get("harness_label") or existing.harness_label)
        existing.provider_kind = data.get("provider_kind")
        existing.model_id = data.get("model_id")
        existing.outcome_status = str(data.get("outcome_status") or existing.outcome_status)
        existing.is_partial = bool(data.get("is_partial", existing.is_partial))
        existing.error_code = data.get("error_code")
        existing.prompt_tokens = data.get("prompt_tokens")
        existing.completion_tokens = data.get("completion_tokens")
        existing.turn_count = int(data.get("turn_count", len(scrubbed_msgs)))
        existing.tool_call_count = int(data.get("tool_call_count", len(scrubbed_tools)))
        existing.duration_ms = data.get("duration_ms")
        existing.harness_metadata = scrubbed_meta
        existing.messages_json = scrubbed_msgs
        existing.tool_calls_json = scrubbed_tools
        existing.transcript_sha256 = data.get("transcript_sha256")
        existing.completed_at = data.get("completed_at")
        await session.flush()
        return existing

    row = WorkflowGateTranscript(
        workspace_id=workspace_id,
        project_id=project_id,
        issue_id=issue_id,
        execution_id=execution_id,
        invocation_id=invocation_id,
        hook_id=hook_id,
        hook_name=hook_name,
        hook_kind=hook_kind,
        harness_kind=str(data.get("harness_kind") or "in_app_sdk"),
        harness_label=str(data.get("harness_label") or ""),
        provider_kind=data.get("provider_kind"),
        model_id=data.get("model_id"),
        outcome_status=str(data.get("outcome_status") or "running"),
        is_partial=bool(data.get("is_partial", False)),
        error_code=data.get("error_code"),
        prompt_tokens=data.get("prompt_tokens"),
        completion_tokens=data.get("completion_tokens"),
        turn_count=int(data.get("turn_count", len(scrubbed_msgs))),
        tool_call_count=int(data.get("tool_call_count", len(scrubbed_tools))),
        duration_ms=data.get("duration_ms"),
        harness_metadata=scrubbed_meta,
        messages_json=scrubbed_msgs,
        tool_calls_json=scrubbed_tools,
        transcript_sha256=data.get("transcript_sha256"),
        started_at=data.get("started_at") or dt.datetime.now(dt.UTC),
        completed_at=data.get("completed_at"),
    )
    session.add(row)
    await session.flush()
    return row


async def persist_sync_hook_transcript(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    issue_id: uuid.UUID,
    execution_id: uuid.UUID,
    invocation_id: uuid.UUID | None,
    hook_id: uuid.UUID | None,
    hook_name: str,
    hook_kind: str,
    outcome_status: str,
    duration_ms: int,
    summary_text: str,
    input_payload: dict[str, Any] | None = None,
    output_payload: dict[str, Any] | None = None,
    error_code: str | None = None,
) -> WorkflowGateTranscript:
    """Record a structured transcript for a synchronous Wasm or deterministic provenance gate."""
    collector = TranscriptCollector(
        harness_kind=hook_kind,
        harness_label=f"sync:{hook_kind}",
    )
    if input_payload is not None:
        collector.record_message(
            "system",
            f"Sync hook `{hook_name}` ({hook_kind}) evaluated transition",
            turn_index=0,
            metadata=input_payload,
        )
    collector.record_tool_call(
        call_id=f"sync-{invocation_id or execution_id}",
        turn_index=1,
        tool_name=hook_kind,
        args=input_payload or {},
        output_preview=summary_text,
        output_bytes=len(summary_text.encode("utf-8", errors="replace")),
        duration_ms=duration_ms,
        status="ok" if outcome_status in ("approved", "mutated", "allowed") else "error",
    )
    if output_payload is not None:
        collector.harness_metadata["output"] = output_payload
    collector.record_message("assistant", summary_text, turn_index=1)
    collector.set_outcome(
        outcome_status,
        is_partial=False,
        error_code=error_code,
        duration_ms=duration_ms,
    )
    return await persist_gate_transcript(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        issue_id=issue_id,
        execution_id=execution_id,
        invocation_id=invocation_id,
        hook_id=hook_id,
        hook_name=hook_name,
        hook_kind=hook_kind,
        collector=collector,
    )


def _to_entry_response(
    row: WorkflowGateTranscript,
    *,
    include_full_details: bool = True,
) -> GateTranscriptEntryResponse:
    return GateTranscriptEntryResponse(
        id=row.id,
        invocation_id=row.invocation_id,
        hook_id=row.hook_id,
        hook_name=row.hook_name,
        hook_kind=row.hook_kind,
        harness_kind=row.harness_kind,
        harness_label=row.harness_label,
        provider_kind=row.provider_kind,
        model_id=row.model_id,
        outcome_status=row.outcome_status,
        is_partial=row.is_partial,
        error_code=row.error_code,
        prompt_tokens=row.prompt_tokens,
        completion_tokens=row.completion_tokens,
        turn_count=row.turn_count,
        tool_call_count=row.tool_call_count,
        duration_ms=row.duration_ms,
        harness_metadata=(
            dict(row.harness_metadata or {})
            if include_full_details
            else {"transcript_redacted": True}
        ),
        messages=list(row.messages_json or []) if include_full_details else [],
        tool_calls=list(row.tool_calls_json or []) if include_full_details else [],
        transcript_sha256=row.transcript_sha256.hex() if row.transcript_sha256 else None,
        started_at=row.started_at,
        completed_at=row.completed_at,
        created_at=row.created_at,
    )


async def _can_view_full_transcript(
    session: AsyncSession,
    caller: PrincipalContext,
    execution: WorkflowTransitionExecution,
) -> bool:
    """Return True only when caller is the invoking principal or an authorized admin."""
    if caller.principal_id == execution.invoking_principal_id:
        return True
    role_res = await session.execute(
        text(
            "SELECT app_principal_has_role("
            ":proj_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])"
        ),
        {"proj_id": execution.project_id},
    )
    return bool(role_res.scalar_one_or_none())


async def get_gate_transcript(
    session: AsyncSession,
    caller: PrincipalContext,
    execution_id: uuid.UUID,
    *,
    issue_ref: str | None = None,
) -> GateTranscriptResponse:
    """Load and authorize a gate execution transcript with RLS, OBO masking, and actor redaction."""
    stmt = select(WorkflowTransitionExecution).where(
        WorkflowTransitionExecution.id == execution_id,
        WorkflowTransitionExecution.workspace_id == caller.workspace_id,
    )
    execution: WorkflowTransitionExecution = await load_or_404(session, stmt)

    if issue_ref is not None:
        resolved_issue = await resolve_issue_ref(session, caller, issue_ref)
        if resolved_issue.id != execution.issue_id:
            not_found()

    # Enforce VIEW capability (and OBO cross-object read masking) on the parent issue
    caps = await evaluate_capabilities(session, caller, execution.issue_id)
    if Capability.VIEW not in caps:
        not_found()

    issue_stmt = select(Issue).where(Issue.id == execution.issue_id)
    issue_row: Issue = await load_or_404(session, issue_stmt)

    key_res = await session.execute(
        select(ObjectRecord.canonical_key).where(ObjectRecord.id == issue_row.id)
    )
    issue_key = key_res.scalar_one_or_none()

    t_res = await session.execute(
        select(WorkflowGateTranscript)
        .where(WorkflowGateTranscript.execution_id == execution.id)
        .order_by(WorkflowGateTranscript.created_at.asc())
    )
    rows = list(t_res.scalars().all())
    if not rows:
        not_found()

    from kanban.services.activity_feed import _resolve_actors  # noqa: PLC0415

    actors = await _resolve_actors(
        session, caller, {execution.invoking_principal_id}, project_id=execution.project_id
    )
    raw_actor = actors.get(execution.invoking_principal_id)
    invoking_actor = raw_actor.model_dump(mode="json") if raw_actor is not None else None

    can_view_full = await _can_view_full_transcript(session, caller, execution)
    entries = [_to_entry_response(r, include_full_details=can_view_full) for r in rows]
    primary = entries[-1]

    # Aggregate messages/tool_calls across entries if multiple hooks ran in one execution
    if len(entries) == 1:
        agg_messages = primary.messages
        agg_tools = primary.tool_calls
        total_tools = primary.tool_call_count
        total_turns = primary.turn_count
    else:
        agg_messages = [m for e in entries for m in e.messages]
        agg_tools = [t for e in entries for t in e.tool_calls]
        total_tools = sum(e.tool_call_count for e in entries)
        total_turns = sum(e.turn_count for e in entries)

    return GateTranscriptResponse(
        execution_id=execution.id,
        issue_id=execution.issue_id,
        issue_key=issue_key,
        project_id=execution.project_id,
        hook_id=primary.hook_id,
        hook_name=primary.hook_name,
        hook_kind=primary.hook_kind,
        harness_kind=primary.harness_kind,
        harness_label=primary.harness_label,
        provider_kind=primary.provider_kind,
        model_id=primary.model_id,
        outcome_status=primary.outcome_status,
        is_partial=any(e.is_partial for e in entries),
        error_code=primary.error_code,
        prompt_tokens=primary.prompt_tokens,
        completion_tokens=primary.completion_tokens,
        turn_count=total_turns,
        tool_call_count=total_tools,
        duration_ms=primary.duration_ms,
        harness_metadata=primary.harness_metadata,
        messages=agg_messages,
        tool_calls=agg_tools,
        transcript_sha256=primary.transcript_sha256,
        started_at=entries[0].started_at,
        completed_at=primary.completed_at,
        created_at=entries[0].created_at,
        invoking_actor=invoking_actor,
        entries=entries,
    )
