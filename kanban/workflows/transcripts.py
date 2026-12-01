# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Persistence, scrubbing, and retrieval helpers for workflow gate transcripts (KAN-580)."""

from __future__ import annotations

import datetime as dt
import uuid  # noqa: TC003
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from database.models.issues import Issue
from database.models.spine import ObjectRecord
from database.models.workflow import WorkflowGateTranscript, WorkflowTransitionExecution
from kanban.api.problems import not_found
from kanban.api.timing import load_or_404
from kanban.security.permissions import Capability, evaluate_capabilities
from kanban.security.scrubber import scrub_transcript_payload
from kanban.services.issue_keys import resolve_issue_ref
from kanban.workflows.transcript_collector import TranscriptCollector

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

    scrubbed_meta = scrub_transcript_payload(
        data.get("harness_metadata") or {},
        ephemeral_token=ephemeral_token,
        verdict_nonce=verdict_nonce,
    )
    scrubbed_msgs = scrub_transcript_payload(
        data.get("messages_json") or [],
        ephemeral_token=ephemeral_token,
        verdict_nonce=verdict_nonce,
    )
    scrubbed_tools = scrub_transcript_payload(
        data.get("tool_calls_json") or [],
        ephemeral_token=ephemeral_token,
        verdict_nonce=verdict_nonce,
    )

    existing: WorkflowGateTranscript | None = None
    if invocation_id is not None:
        res = await session.execute(
            select(WorkflowGateTranscript).where(
                WorkflowGateTranscript.invocation_id == invocation_id
            )
        )
        existing = res.scalar_one_or_none()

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
        existing.harness_metadata = scrubbed_meta if isinstance(scrubbed_meta, dict) else {}
        existing.messages_json = scrubbed_msgs if isinstance(scrubbed_msgs, list) else []
        existing.tool_calls_json = scrubbed_tools if isinstance(scrubbed_tools, list) else []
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
        harness_metadata=scrubbed_meta if isinstance(scrubbed_meta, dict) else {},
        messages_json=scrubbed_msgs if isinstance(scrubbed_msgs, list) else [],
        tool_calls_json=scrubbed_tools if isinstance(scrubbed_tools, list) else [],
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


def _to_entry_response(row: WorkflowGateTranscript) -> GateTranscriptEntryResponse:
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
        harness_metadata=dict(row.harness_metadata or {}),
        messages=list(row.messages_json or []),
        tool_calls=list(row.tool_calls_json or []),
        transcript_sha256=row.transcript_sha256.hex() if row.transcript_sha256 else None,
        started_at=row.started_at,
        completed_at=row.completed_at,
        created_at=row.created_at,
    )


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

    entries = [_to_entry_response(r) for r in rows]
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
