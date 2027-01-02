# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Async AI/CLI agent transition gate state machine and coordinator (KB-P5-18, S14.1-14.3)."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hmac
import json
import logging
import re
import uuid
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import or_, select, text
from sqlalchemy.exc import ProgrammingError

from database.models.agent_definition import AgentDefinition
from database.models.base import LinkKind
from database.models.issues import Issue, IssueComment, IssueLabel
from database.models.principals import Principal
from database.models.projects import Project, ProjectLabel, WorkflowState
from database.models.spine import ObjectLink
from database.models.workflow import (
    WorkflowGateTranscript,
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from database.outbox.broker import MAX_PAYLOAD_BYTES, enqueue_outbox_event
from kanban.api.problems import ProblemException, not_found
from kanban.content.normalize import normalize_to_markdown
from kanban.security.ephemeral_mcp_tokens import revoke_ephemeral_tokens_by_execution
from kanban.security.permissions import Capability, evaluate_capabilities
from kanban.security.scrubber import scrub_text, scrub_transcript_text
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.realtime_outbox import (
    bound_json_ascii_str,
    compact_outbox_payload,
    resolve_actor_label,
    sanitize_actor_label,
)
from kanban.workflows.engine import (
    TransitionOutcome,
    compute_issue_toctou_snapshot_digest,
)
from kanban.workflows.gate_types import (
    GateDecision,
    GateEventType,
    LinkSpec,
    compute_rework_remaining_attempts,
    format_rework_countdown_warning,
    resolve_effective_gate_timeout_ms,
    resolve_effective_max_rework_attempts,
)
from kanban.workflows.manifest import compute_hook_manifest_sha256
from kanban.workflows.mutations import apply_field_updates, validate_field_updates
from kanban.workflows.transcripts import (
    build_transcript_api_url,
    build_transcript_ui_link,
    persist_gate_transcript,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Sequence
    from contextlib import AbstractAsyncContextManager

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext

logger = logging.getLogger(__name__)


async def _resolve_transcript_activity_stats(
    session: AsyncSession,
    execution_id: uuid.UUID,
) -> tuple[int, bool]:
    """Return (total_tool_call_count, has_transcript) from persisted gate transcripts."""
    try:
        res = await session.execute(
            select(WorkflowGateTranscript.tool_call_count).where(
                WorkflowGateTranscript.execution_id == execution_id
            )
        )
        counts = list(res.scalars().all())
    except ProgrammingError:
        return 0, False
    if not counts:
        return 0, False
    total = 0
    for item in counts:
        raw_item: object = item
        if isinstance(raw_item, int) and not isinstance(raw_item, bool):
            total += max(0, raw_item)
    return total, True


MAX_VETO_COMMENT_BYTES: Final[int] = 16384
MAX_APPROVE_COMMENT_BYTES: Final[int] = 65536
MAX_REASON_PREVIEW_CHARS: Final[int] = 280
MAX_REASON_PREVIEW_JSON_ASCII_BYTES: Final[int] = 512
_EMPTY_GATE_RATIONALE_FALLBACK: Final[str] = "No rationale text provided by gate."
_RE_EMAIL_PII: Final[re.Pattern[str]] = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
_RE_SCRIPT_STYLE_BLOCK: Final[re.Pattern[str]] = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1>",
    re.IGNORECASE | re.DOTALL,
)
_RE_HTML_TAG: Final[re.Pattern[str]] = re.compile(r"<[^>]+>")
_RE_MD_IMAGE: Final[re.Pattern[str]] = re.compile(r"!\[([^\]]*)\]\((?:[^()\s]|\([^()]*\))*\)")
_RE_MD_LINK: Final[re.Pattern[str]] = re.compile(r"\[([^\]]*)\]\((?:[^()\s]|\([^()]*\))*\)")
_RE_SURROGATE: Final[re.Pattern[str]] = re.compile(r"[\ud800-\udfff]")
_RE_REDACTION_TAG: Final[re.Pattern[str]] = re.compile(r"\[REDACTED:[^\]\s]*\]")
_GATE_OUTBOX_STR_CAPS: Final[dict[str, int]] = {
    "hook_name": 256,
    "agent_slug": 256,
    "harness_label": 256,
    "from_state": 256,
    "to_state": 256,
    "to_state_name": 256,
    "reason_preview": MAX_REASON_PREVIEW_JSON_ASCII_BYTES,
    "actor_label": 128,
    "audit_comment_id": 64,
    "grade": 16,
}


_GATE_TOPIC_TO_ACTIVITY_EVENT: Final[dict[GateEventType, str]] = {
    GateEventType.DISPATCH: "GATE_DISPATCH",
    GateEventType.PENDING: "GATE_PENDING",
    GateEventType.APPROVED: "GATE_APPROVED",
    GateEventType.REJECTED: "GATE_REJECTED",
    GateEventType.TIMED_OUT: "GATE_TIMED_OUT",
    GateEventType.CANCELLED: "GATE_CANCELLED",
}


async def _enqueue_gate_outbox_event(  # noqa: PLR0913
    session: AsyncSession,
    *,
    execution: WorkflowTransitionExecution,
    issue: Issue,
    topic: GateEventType,
    activity_event_type: str | None = None,
    project_key: str,
    issue_key: str,
    actor_label: str,
    payload: dict[str, Any],
) -> None:
    """Enrich, byte-bound (<= MAX_PAYLOAD_BYTES under ensure_ascii=True), and enqueue gate event."""
    resolved_activity_event_type = activity_event_type or _GATE_TOPIC_TO_ACTIVITY_EVENT[topic]
    enriched: dict[str, Any] = {
        "issue_id": str(issue.id),
        "issue_key": issue_key,
        "project_key": project_key,
        "project_id": str(execution.project_id),
        "activity_event_type": resolved_activity_event_type,
        "actor_label": sanitize_actor_label(actor_label) or "agent",
        **payload,
    }
    for field_name, max_bytes in _GATE_OUTBOX_STR_CAPS.items():
        val = enriched.get(field_name)
        if isinstance(val, str):
            enriched[field_name] = bound_json_ascii_str(val, max_bytes)
    bounded = compact_outbox_payload(enriched, max_bytes=MAX_PAYLOAD_BYTES)
    await enqueue_outbox_event(
        session=session,
        workspace_id=execution.workspace_id,
        project_id=execution.project_id,
        object_id=issue.id,
        topic=topic,
        payload=bounded,
    )


def compute_harness_label(agent_def: AgentDefinition | None) -> str:
    """Compute human-facing harness label for display and event payloads."""
    if agent_def is None:
        return "in_app_sdk"
    kind = agent_def.harness_kind
    if kind == "cli_pipe":
        bin_id = agent_def.cli_binary_allowlist_id or "cli"
        return f"cli: {bin_id} -p" if bin_id in ("agy", "codex") else f"cli: {bin_id}"
    if kind == "in_app_sdk":
        provider = agent_def.provider_kind or "sdk"
        model = getattr(agent_def, "model_id", None) or getattr(agent_def, "default_model", None)
        if model:
            suffix = f" ({provider}/{model})"
        elif provider != "sdk":
            suffix = f" ({provider})"
        else:
            suffix = ""
        return f"in_app_sdk{suffix}"
    if kind == "remote_runner":
        return f"remote: {agent_def.remote_runner_pool_slug or 'runner'}"
    return kind


def _truncate_utf8_bytes(value: str, max_bytes: int) -> str:
    """Truncate string cleanly on a UTF-8 byte boundary without splitting code points."""
    cleaned = _RE_SURROGATE.sub("", value)
    encoded = cleaned.encode("utf-8")
    if len(encoded) <= max_bytes:
        return cleaned
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _json_ascii_byte_len(value: str) -> int:
    return len(json.dumps(value, ensure_ascii=True)) - 2


def _truncate_preserving_redaction_tags(
    value: str,
    *,
    max_chars: int = MAX_REASON_PREVIEW_CHARS,
    max_json_ascii_bytes: int = MAX_REASON_PREVIEW_JSON_ASCII_BYTES,
) -> str:
    """Bound plain text to max_chars and max_json_ascii_bytes without slicing [REDACTED:...]."""
    if len(value) <= max_chars and _json_ascii_byte_len(value) <= max_json_ascii_bytes:
        return value
    candidate = value[:max_chars]
    while candidate and _json_ascii_byte_len(candidate) > max_json_ascii_bytes:
        candidate = candidate[:-1]
    cut = len(candidate)
    # If the cut landed inside a [REDACTED:...] token, rewind to before the token.
    for match in _RE_REDACTION_TAG.finditer(value):
        if match.start() < cut < match.end():
            candidate = value[: match.start()].rstrip()
            break
    return candidate


def format_reason_preview(reason_markdown: str) -> str:
    """Format plain-text, scrubbed 2-line preview bounded to <=280 chars and <=512 JSON bytes."""
    if not reason_markdown:
        return ""
    # 1. Strip lone UTF-16 surrogates prior to any scrubbing or encoding.
    cleaned = _RE_SURROGATE.sub("", reason_markdown)
    # 2. Full transcript scrubber (ANSI/CSI/OSC, C0/C1, BiDi, ZW, Plane-14, secrets).
    cleaned = scrub_transcript_text(cleaned)
    # 3. Strip HTML script/style blocks, HTML tags, and Markdown image/link syntax.
    cleaned = _RE_SCRIPT_STYLE_BLOCK.sub(" ", cleaned)
    cleaned = _RE_MD_IMAGE.sub(r"\1", cleaned)
    cleaned = _RE_MD_LINK.sub(r"\1", cleaned)
    cleaned = _RE_HTML_TAG.sub("", cleaned)
    # 4. Redact email PII.
    cleaned = _RE_EMAIL_PII.sub("[REDACTED:EMAIL]", cleaned)
    # 5. Collapse to at most first two non-empty lines as plain text.
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    first_two = " ".join(lines[:2])
    first_two = _RE_SURROGATE.sub("", first_two)
    return _truncate_preserving_redaction_tags(
        first_two,
        max_chars=MAX_REASON_PREVIEW_CHARS,
        max_json_ascii_bytes=MAX_REASON_PREVIEW_JSON_ASCII_BYTES,
    )


def format_veto_comment(  # noqa: PLR0913
    hook_name: str,
    harness_label: str,
    from_state_name: str,
    to_state_name: str,
    reason_markdown: str,
    *,
    grade: str | None = None,
    rework_warning: str | None = None,
) -> str:
    """Format normalized, scrubbed veto comment capped at 16,384 UTF-8 bytes."""
    header = (
        f"🛑🤖 Gate `{hook_name}` ({harness_label}) vetoed {from_state_name} -> {to_state_name}"
    )
    sanitized_reason = _RE_SURROGATE.sub(
        "", reason_markdown.replace("\u2014", "-").replace("\u2013", "-")
    )
    normalized = normalize_to_markdown(sanitized_reason)
    scrubbed = scrub_text(normalized)
    capped = _truncate_utf8_bytes(scrubbed, MAX_VETO_COMMENT_BYTES)
    if grade:
        capped = f"Grade: {grade}\n\n{capped}"
    if rework_warning:
        capped = f"{capped}\n\n> Warning: {rework_warning}"
    return f"{header}\n\n{capped}"


def format_approve_comment(  # noqa: PLR0913
    hook_name: str,
    harness_label: str,
    from_state_name: str,
    to_state_name: str,
    reason_markdown: str,
    *,
    grade: str | None = None,
) -> str:
    """Format normalized, scrubbed approve comment capped at 65,536 UTF-8 bytes."""
    header = (
        f"## ✅🤖 Workflow Transition Gate Approved\n\n"
        f"- **Hook:** `{hook_name}`\n"
        f"- **Harness:** `{harness_label}`\n"
        f"- **Transition:** `{from_state_name}` -> `{to_state_name}`\n\n"
        f"### Reality Check / Gate Rationale"
    )
    sanitized_reason = _RE_SURROGATE.sub(
        "", (reason_markdown or "").replace("\u2014", "-").replace("\u2013", "-")
    )
    scrubbed = ""
    if sanitized_reason.strip():
        try:
            normalized = normalize_to_markdown(sanitized_reason)
            scrubbed = scrub_text(normalized)
        except Exception:  # noqa: BLE001  # Never raise after issue.state_id is flushed
            scrubbed = scrub_text(sanitized_reason)
    if not scrubbed.strip():
        scrubbed = _EMPTY_GATE_RATIONALE_FALLBACK
    capped = _truncate_utf8_bytes(scrubbed, MAX_APPROVE_COMMENT_BYTES)
    if grade:
        capped = f"Grade: {grade}\n\n{capped}"
    return f"{header}\n\n{capped}"


_GATE_COMMENT_ACL_MASK: Final[int] = 3  # READ (1) for trigger lookup + COMMENT (2) for insert RLS


async def _set_app_principal(session: AsyncSession, value: str) -> None:
    """Set transaction-local app.principal_id GUC."""
    await session.execute(
        text("SELECT set_config('app.principal_id', :val, true)"),
        {"val": value},
    )


async def _resolve_ephemeral_acl_target(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    issue_id: uuid.UUID,
    author_id: uuid.UUID,
) -> tuple[bool, uuid.UUID | None, int | None]:
    """Determine if author_id needs a transient bit-3 ACL and fetch any prior ALLOW entry."""
    has_cap_res = await session.execute(
        text(
            "SELECT EXISTS ("
            "  SELECT 1 FROM effective_resource_access era"
            "  WHERE era.object_id = :obj_id"
            "    AND era.workspace_id = :ws_id"
            "    AND era.principal_id = ANY (app_effective_principal_set_for(:p_id))"
            "    AND (era.allow_mask & 3) = 3"
            "    AND (era.deny_mask & 3) = 0"
            ")"
        ),
        {"obj_id": issue_id, "ws_id": workspace_id, "p_id": author_id},
    )
    if bool(has_cap_res.scalar_one()):
        return False, None, None

    prev_row = (
        await session.execute(
            text(
                "SELECT id, capability_mask FROM resource_acl_entries"
                " WHERE workspace_id = :ws_id"
                "   AND object_id = :obj_id"
                "   AND principal_id = :p_id"
                "   AND effect = 'ALLOW'"
            ),
            {"ws_id": workspace_id, "obj_id": issue_id, "p_id": author_id},
        )
    ).first()
    if prev_row is not None:
        return True, prev_row[0], int(prev_row[1])
    return True, None, None


async def _apply_or_revoke_ephemeral_acl(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    issue_id: uuid.UUID,
    author_id: uuid.UUID,
    prev_acl_id: uuid.UUID | None,
    prev_acl_mask: int | None,
    revoke: bool,
) -> None:
    """Grant transient mask-3 ACL for comment flush or atomically revert it afterward."""
    if not revoke:
        if prev_acl_id is None:
            await session.execute(
                text(
                    "INSERT INTO resource_acl_entries "
                    "(id, workspace_id, object_id, principal_id, effect, capability_mask) "
                    "VALUES (uuidv7(), :ws_id, :obj_id, :p_id, 'ALLOW', :mask)"
                ),
                {
                    "ws_id": workspace_id,
                    "obj_id": issue_id,
                    "p_id": author_id,
                    "mask": _GATE_COMMENT_ACL_MASK,
                },
            )
            return
        await session.execute(
            text(
                "UPDATE resource_acl_entries "
                "SET capability_mask = capability_mask | :mask "
                "WHERE id = :acl_id"
            ),
            {"mask": _GATE_COMMENT_ACL_MASK, "acl_id": prev_acl_id},
        )
        return

    if prev_acl_id is None:
        await session.execute(
            text(
                "DELETE FROM resource_acl_entries "
                "WHERE workspace_id = :ws_id "
                "  AND object_id = :obj_id "
                "  AND principal_id = :p_id "
                "  AND effect = 'ALLOW'"
            ),
            {"ws_id": workspace_id, "obj_id": issue_id, "p_id": author_id},
        )
    else:
        await session.execute(
            text("UPDATE resource_acl_entries SET capability_mask = :prev_mask WHERE id = :acl_id"),
            {"prev_mask": prev_acl_mask, "acl_id": prev_acl_id},
        )
    await session.flush()


@contextlib.asynccontextmanager
async def _ephemeral_agent_write_scope(  # noqa: C901, PLR0912
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    issue_id: uuid.UUID,
    actor_id: uuid.UUID,
    use_ephemeral_acl: bool,
) -> AsyncIterator[None]:
    """Run actor-scoped writes/activity with transient bit-3 ACL inside an atomic SAVEPOINT."""
    saved_p_res = await session.execute(text("SELECT current_setting('app.principal_id', true)"))
    saved_p = saved_p_res.scalar_one_or_none()
    switch_needed = saved_p != str(actor_id)

    needs_ephemeral_acl = False
    prev_acl_id: uuid.UUID | None = None
    prev_acl_mask: int | None = None
    if use_ephemeral_acl:
        needs_ephemeral_acl, prev_acl_id, prev_acl_mask = await _resolve_ephemeral_acl_target(
            session, workspace_id, issue_id, actor_id
        )

    prev_in_scope = session.info.get("_in_ephemeral_agent_scope")
    if switch_needed:
        session.info["_in_ephemeral_agent_scope"] = True

    completed_ok = False
    try:
        if not needs_ephemeral_acl:
            if switch_needed:
                await _set_app_principal(session, str(actor_id))
            try:
                yield
                completed_ok = True
            finally:
                if switch_needed:
                    await _set_app_principal(session, saved_p or "")
        else:
            async with session.begin_nested():
                await _apply_or_revoke_ephemeral_acl(
                    session,
                    workspace_id=workspace_id,
                    issue_id=issue_id,
                    author_id=actor_id,
                    prev_acl_id=prev_acl_id,
                    prev_acl_mask=prev_acl_mask,
                    revoke=False,
                )
                if switch_needed:
                    await _set_app_principal(session, str(actor_id))
                try:
                    yield
                    completed_ok = True
                finally:
                    if switch_needed:
                        await _set_app_principal(session, saved_p or "")
                await _apply_or_revoke_ephemeral_acl(
                    session,
                    workspace_id=workspace_id,
                    issue_id=issue_id,
                    author_id=actor_id,
                    prev_acl_id=prev_acl_id,
                    prev_acl_mask=prev_acl_mask,
                    revoke=True,
                )
    finally:
        if switch_needed:
            if prev_in_scope is None:
                session.info.pop("_in_ephemeral_agent_scope", None)
            else:
                session.info["_in_ephemeral_agent_scope"] = prev_in_scope
        deferred = session.info.pop("_deferred_gate_envelopes", [])

    if completed_ok and deferred:
        for fn, env in deferred:
            await fn(session, env)


async def _post_agent_gate_comment(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    issue_id: uuid.UUID,
    author_id: uuid.UUID,
    body_markdown: str,
    use_ephemeral_acl: bool,
) -> IssueComment:
    """Persist an issue comment authored by a gate agent without leaving persistent ACLs.

    Never inserts project-wide ``role_bindings`` (``MEMBER``). When ``use_ephemeral_acl``
    is ``True`` and ``author_id`` lacks ``READ | COMMENT`` capability (``3``) on
    ``issue_id``, temporarily grants ONLY capability mask ``3`` inside a SAVEPOINT while
    switching ``app.principal_id`` for ``issue_comments_workspace_biu`` and
    ``issue_comments_insert_rls``, then atomically deletes (or restores) the
    ``resource_acl_entries`` row before returning.
    """
    comment = IssueComment(
        id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
        workspace_id=workspace_id,
        issue_id=issue_id,
        author_id=author_id,
        body_markdown=body_markdown,
    )
    async with _ephemeral_agent_write_scope(
        session,
        workspace_id=workspace_id,
        issue_id=issue_id,
        actor_id=author_id,
        use_ephemeral_acl=use_ephemeral_acl,
    ):
        session.add(comment)
        await session.flush()

    return comment


def _is_valid_hook_manifest(hook: WorkflowTransitionHook) -> bool:
    """Verify compute_hook_manifest_sha256 matches persisted hook.manifest_sha256."""
    if not hook.manifest_sha256:
        return False
    recomputed = compute_hook_manifest_sha256(
        hook_kind=hook.hook_kind,
        wasm_module_sha256=hook.wasm_module_sha256,
        agent_definition_id=hook.agent_definition_id,
        allowed_mutable_fields=hook.allowed_mutable_fields,
        failure_policy=hook.failure_policy,
        from_state_id=hook.from_state_id,
        to_state_id=hook.to_state_id,
    )
    return hmac.compare_digest(recomputed, bytes(hook.manifest_sha256))


async def _reject_manifest_mismatch(
    session: AsyncSession,
    *,
    execution: WorkflowTransitionExecution,
    issue: Issue,
    hook: WorkflowTransitionHook,
    invocation: WorkflowHookInvocation | None = None,
) -> None:
    """Fail closed on agent_interceptor manifest mismatch and raise HOOK_MANIFEST_MISMATCH."""
    now = dt.datetime.now(dt.UTC)
    reason = f"Cryptographic manifest mismatch on hook '{hook.name}'"
    if invocation is not None:
        invocation.status = "error"
        invocation.error_code = "HOOK_MANIFEST_MISMATCH"
        invocation.completed_at = now
    else:
        err_inv = WorkflowHookInvocation(
            id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
            workspace_id=execution.workspace_id,
            execution_id=execution.id,
            hook_id=hook.id,
            hook_kind=hook.hook_kind,
            status="error",
            error_code="HOOK_MANIFEST_MISMATCH",
            started_at=now,
            completed_at=now,
            duration_us=0,
        )
        session.add(err_inv)
    execution.status = "rejected"
    execution.verdict_json = {
        "decision": "reject",
        "reason": reason,
        "code": "HOOK_MANIFEST_MISMATCH",
    }
    execution.completed_at = now
    issue.pending_transition_exec_id = None
    await session.flush()
    await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)
    raise ProblemException(
        code="HOOK_MANIFEST_MISMATCH",
        status=422,
        title="Hook Manifest Mismatch",
        detail=reason,
        extra={"hook_name": hook.name},
    )


async def _find_next_agent_hooks(
    session: AsyncSession,
    execution: WorkflowTransitionExecution,
    current_hook: WorkflowTransitionHook,
) -> list[WorkflowTransitionHook]:
    """Query remaining enabled agent_interceptor hooks matching execution's transition."""
    remaining_stmt = (
        select(WorkflowTransitionHook)
        .where(
            WorkflowTransitionHook.project_id == execution.project_id,
            WorkflowTransitionHook.to_state_id == execution.to_state_id,
            WorkflowTransitionHook.is_enabled.is_(True),
            WorkflowTransitionHook.hook_kind == "agent_interceptor",
            or_(
                WorkflowTransitionHook.from_state_id == execution.from_state_id,
                WorkflowTransitionHook.from_state_id.is_(None),
            ),
        )
        .order_by(WorkflowTransitionHook.sort_rank.collate("C"), WorkflowTransitionHook.id)
    )
    all_agent_hooks = list((await session.execute(remaining_stmt)).scalars().all())
    current_key = (current_hook.sort_rank, str(current_hook.id))
    return [h for h in all_agent_hooks if (h.sort_rank, str(h.id)) > current_key]


async def _open_next_agent_invocation(  # noqa: PLR0913
    session: AsyncSession,
    *,
    execution: WorkflowTransitionExecution,
    issue: Issue,
    next_hook: WorkflowTransitionHook,
    now: dt.datetime,
    actor_channel: str | None = None,
) -> WorkflowTransitionExecution:
    """Verify next agent hook manifest and dispatch its running invocation."""
    if not _is_valid_hook_manifest(next_hook):
        await _reject_manifest_mismatch(
            session,
            execution=execution,
            issue=issue,
            hook=next_hook,
        )

    next_agent_def = (
        await session.get(AgentDefinition, next_hook.agent_definition_id)
        if next_hook.agent_definition_id
        else None
    )
    project = await session.get(Project, execution.project_id)
    proj_timeout = project.default_gate_timeout_ms if project else None
    next_timeout = resolve_effective_gate_timeout_ms(
        hook_timeout_ms=next_hook.timeout_ms,
        project_default_timeout_ms=proj_timeout,
        agent_timeout_ms=next_agent_def.timeout_ms if next_agent_def else None,
    )
    next_deadline = now + dt.timedelta(milliseconds=next_timeout)

    out_payload: dict[str, Any] = {"deadline_at": next_deadline.isoformat()}
    if actor_channel in ("human", "agent_delegated"):
        out_payload["actor_channel"] = actor_channel

    next_inv = WorkflowHookInvocation(
        id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
        workspace_id=execution.workspace_id,
        execution_id=execution.id,
        hook_id=next_hook.id,
        hook_kind="agent_interceptor",
        status="running",
        started_at=now,
        deadline_at=next_deadline,
        output_json=out_payload,
    )
    session.add(next_inv)
    await session.flush()

    next_project_key = project.identifier if project else ""
    next_issue_key = (
        f"{next_project_key}-{issue.sequence_id}" if next_project_key else str(issue.id)
    )
    next_to_state = await session.get(WorkflowState, execution.to_state_id)
    next_actor_label = await resolve_actor_label(session, execution.invoking_principal_id)
    await _enqueue_gate_outbox_event(
        session,
        execution=execution,
        issue=issue,
        topic=GateEventType.DISPATCH,
        activity_event_type="GATE_DISPATCH",
        project_key=next_project_key,
        issue_key=next_issue_key,
        actor_label=next_actor_label,
        payload={
            "execution_id": str(execution.id),
            "hook_id": str(next_hook.id),
            "hook_name": next_hook.name,
            "agent_definition_id": str(next_hook.agent_definition_id),
            "agent_slug": next_agent_def.slug if next_agent_def else "agent",
            "from_state_id": str(execution.from_state_id),
            "to_state_id": str(execution.to_state_id),
            "to_state": next_to_state.name if next_to_state else "",
            "to_state_name": next_to_state.name if next_to_state else "",
            "deadline_at": next_deadline.isoformat(),
        },
    )
    return execution


class AgentGateDispatcher:
    """Dispatches asynchronous AI/CLI agent transition helpers (KB-P5-18)."""

    async def dispatch(
        self,
        session: AsyncSession,
        execution: WorkflowTransitionExecution,
        hooks: Sequence[WorkflowTransitionHook],
        caller: PrincipalContext,
    ) -> TransitionOutcome:
        """Dispatch async agent gate hold, returning HTTP 202 TransitionOutcome."""
        caller_channel = caller.actor_channel
        now = dt.datetime.now(dt.UTC)

        # 1. Lock issue
        issue = (
            await session.execute(
                select(Issue)
                .where(Issue.id == execution.issue_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if issue is None:  # pragma: no cover
            not_found()

        # 2. Order agent hooks by sort_rank COLLATE "C", id and verify cryptographic manifests
        agent_hooks = sorted(
            [h for h in hooks if h.hook_kind == "agent_interceptor"],
            key=lambda h: (h.sort_rank, str(h.id)),
        )
        if not agent_hooks:  # pragma: no cover
            msg = "No agent_interceptor hooks provided to AgentGateDispatcher"
            raise ValueError(msg)

        for agent_hook in agent_hooks:
            if not _is_valid_hook_manifest(agent_hook):
                await _reject_manifest_mismatch(
                    session,
                    execution=execution,
                    issue=issue,
                    hook=agent_hook,
                )

        # 3. Put execution in pending_async status and set hold on issue
        execution.status = "pending_async"
        issue.pending_transition_exec_id = execution.id

        first_hook = agent_hooks[0]

        # 4. Resolve agent definition & compute deadline
        agent_def = (
            await session.get(AgentDefinition, first_hook.agent_definition_id)
            if first_hook.agent_definition_id
            else None
        )
        project = await session.get(Project, execution.project_id)
        proj_timeout = project.default_gate_timeout_ms if project else None
        agent_timeout = agent_def.timeout_ms if agent_def else None
        timeout_ms = resolve_effective_gate_timeout_ms(
            hook_timeout_ms=first_hook.timeout_ms,
            project_default_timeout_ms=proj_timeout,
            agent_timeout_ms=agent_timeout,
        )
        deadline_at = now + dt.timedelta(milliseconds=timeout_ms)

        # 5. Insert workflow_hook_invocations row status='running' for FIRST hook only
        inv = WorkflowHookInvocation(
            id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
            workspace_id=execution.workspace_id,
            execution_id=execution.id,
            hook_id=first_hook.id,
            hook_kind="agent_interceptor",
            status="running",
            started_at=now,
            deadline_at=deadline_at,
            output_json={
                "deadline_at": deadline_at.isoformat(),
                "actor_channel": caller_channel,
            },
        )
        session.add(inv)
        await session.flush()

        # 6. Resolve states, project, and issue key for event payloads
        from_state = await session.get(WorkflowState, execution.from_state_id)
        to_state = await session.get(WorkflowState, execution.to_state_id)
        issue_key = f"{project.identifier}-{issue.sequence_id}" if project else str(issue.id)

        agent_slug = agent_def.slug if agent_def else "agent"
        harness_kind = agent_def.harness_kind if agent_def else "in_app_sdk"
        harness_label = compute_harness_label(agent_def)

        # 7. Insert outbox events: workflow.gate.dispatch and workflow.gate.pending
        dispatch_project_key = project.identifier if project else ""
        dispatch_actor_label = await resolve_actor_label(session, execution.invoking_principal_id)
        to_state_name = to_state.name if to_state else ""
        await _enqueue_gate_outbox_event(
            session,
            execution=execution,
            issue=issue,
            topic=GateEventType.DISPATCH,
            activity_event_type="GATE_DISPATCH",
            project_key=dispatch_project_key,
            issue_key=issue_key,
            actor_label=dispatch_actor_label,
            payload={
                "execution_id": str(execution.id),
                "hook_id": str(first_hook.id),
                "hook_name": first_hook.name,
                "agent_definition_id": str(first_hook.agent_definition_id),
                "agent_slug": agent_slug,
                "from_state_id": str(execution.from_state_id),
                "to_state_id": str(execution.to_state_id),
                "to_state": to_state_name,
                "to_state_name": to_state_name,
                "deadline_at": deadline_at.isoformat(),
            },
        )

        await _enqueue_gate_outbox_event(
            session,
            execution=execution,
            issue=issue,
            topic=GateEventType.PENDING,
            activity_event_type="GATE_PENDING",
            project_key=dispatch_project_key,
            issue_key=issue_key,
            actor_label=dispatch_actor_label,
            payload={
                "execution_id": str(execution.id),
                "hook_name": first_hook.name,
                "agent_slug": agent_slug,
                "harness_kind": harness_kind,
                "harness_label": harness_label,
                "from_state": from_state.name if from_state else "",
                "to_state": to_state_name,
                "to_state_name": to_state_name,
                "from_state_id": str(execution.from_state_id),
                "to_state_id": str(execution.to_state_id),
                "started_at": now.isoformat(),
            },
        )

        # 8. Record GATE_PENDING activity
        await record_activity(
            session=session,
            workspace_id=execution.workspace_id,
            object_id=issue.id,
            actor_principal_id=execution.invoking_principal_id,
            event_type=ActivityEventType.GATE_PENDING,
            payload={
                "hook_name": first_hook.name,
                "harness_label": harness_label,
                "agent_slug": agent_slug,
                "execution_id": str(execution.id),
                "actor_channel": caller_channel,
                "tool_call_count": 0,
                "has_transcript": False,
                "transcript_url": build_transcript_api_url(issue.id, execution.id),
            },
        )

        return TransitionOutcome(
            status_code=202,
            execution_id=execution.id,
            status="pending_agent_gate",
            state=from_state.name if from_state else "In Progress",
            from_state_id=execution.from_state_id,
            to_state_id=execution.to_state_id,
            hook_name=first_hook.name,
            field_updates={
                "active_agent": agent_slug,
                "hook_name": first_hook.name,
                "harness_kind": harness_kind,
                "harness_label": harness_label,
                "deadline_at": deadline_at.isoformat(),
            },
        )


_ALLOWED_ISSUE_LINK_KINDS: Final[frozenset[str]] = frozenset(
    {
        LinkKind.RELATES_TO.value,
        LinkKind.BLOCKS.value,
        LinkKind.BLOCKED_BY.value,
        LinkKind.DUPLICATES.value,
    }
)


class GateCoordinator:
    """Coordinates verdicts, timeouts, failures, and cancellations for async agent gates."""

    @classmethod
    async def record_transcript(
        cls,
        session: AsyncSession,
        execution_id: uuid.UUID,
        hook_id: uuid.UUID | None,
        transcript_fields: dict[str, Any],
    ) -> None:
        """Persist scrubbed agent gate transcript for an execution/hook invocation."""
        execution = await session.get(WorkflowTransitionExecution, execution_id)
        if execution is None:
            return
        hook: WorkflowTransitionHook | None = None
        if hook_id is not None:
            hook = await session.get(WorkflowTransitionHook, hook_id)
        inv: WorkflowHookInvocation | None = None
        if hook_id is not None:
            inv_res = await session.execute(
                select(WorkflowHookInvocation).where(
                    WorkflowHookInvocation.execution_id == execution_id,
                    WorkflowHookInvocation.hook_id == hook_id,
                )
            )
            inv = inv_res.scalar_one_or_none()
        await persist_gate_transcript(
            session,
            workspace_id=execution.workspace_id,
            project_id=execution.project_id,
            issue_id=execution.issue_id,
            execution_id=execution_id,
            invocation_id=inv.id if inv is not None else None,
            hook_id=hook_id,
            hook_name=hook.name if hook is not None else "",
            hook_kind=hook.hook_kind if hook is not None else "agent_interceptor",
            fields=transcript_fields,
        )

    def __init__(self, session: AsyncSession | None = None) -> None:
        """Initialize coordinator optionally bound to an active database session."""
        self.session = session
        if session is not None:
            self.record_failure = self._record_failure_instance  # type: ignore[assignment]

    async def _record_failure_instance(  # noqa: PLR0913
        self,
        execution_id: uuid.UUID | str | None = None,
        hook_id: uuid.UUID | str | None = None,
        code: str = "GATE_TIMEOUT",
        *,
        invocation_id: uuid.UUID | str | None = None,
        error_code: str | None = None,
        detail: str | None = None,
    ) -> WorkflowTransitionExecution:
        if self.session is None:
            msg = "session is required on GateCoordinator instance"
            raise ValueError(msg)
        return await GateCoordinator.record_failure(
            self.session,
            execution_id=execution_id,
            hook_id=hook_id,
            code=code,
            invocation_id=invocation_id,
            error_code=error_code,
            detail=detail,
        )

    @classmethod
    async def _resolve_execution_actor_channel(
        cls,
        session: AsyncSession,
        execution_id: uuid.UUID,
        invocation: WorkflowHookInvocation | None = None,
        inv_rows: Sequence[WorkflowHookInvocation] = (),
    ) -> str:
        """Resolve the original invoking actor_channel ('human' or 'agent_delegated')."""
        candidates: list[object] = []
        if invocation is not None:
            candidates.append(invocation.output_json)
        candidates.extend(row.output_json for row in inv_rows)
        if not candidates:
            rows = (
                await session.execute(
                    select(WorkflowHookInvocation.output_json)
                    .where(WorkflowHookInvocation.execution_id == execution_id)
                    .order_by(WorkflowHookInvocation.started_at.asc())
                )
            ).scalars()
            candidates.extend(rows)

        for out in candidates:
            if isinstance(out, dict):
                ch = out.get("actor_channel")
                if ch in ("human", "agent_delegated"):
                    return str(ch)

        raw_sess_ch = session.info.get("actor_channel")
        if raw_sess_ch in ("human", "agent_delegated"):
            return str(raw_sess_ch)
        return "human"

    @classmethod
    async def record_decision(  # noqa: C901, PLR0911, PLR0912, PLR0915
        cls,
        session: AsyncSession,
        execution_id: uuid.UUID | str,
        hook_id: uuid.UUID | str,
        decision: GateDecision,
    ) -> WorkflowTransitionExecution:
        """Record an agent gate decision within an atomic transaction."""
        exec_uuid = uuid.UUID(str(execution_id))
        hook_uuid = uuid.UUID(str(hook_id))
        now = dt.datetime.now(dt.UTC)

        # 1. Lock execution and running invocation
        exec_stmt = (
            select(WorkflowTransitionExecution)
            .where(WorkflowTransitionExecution.id == exec_uuid)
            .with_for_update()
        )
        execution = (await session.execute(exec_stmt)).scalar_one_or_none()
        if execution is None:
            raise ProblemException(
                code="EXECUTION_NOT_FOUND",
                status=404,
                title="Execution Not Found",
                detail="Workflow transition execution not found",
            )

        inv_stmt = (
            select(WorkflowHookInvocation)
            .where(
                WorkflowHookInvocation.execution_id == exec_uuid,
                WorkflowHookInvocation.hook_id == hook_uuid,
            )
            .with_for_update()
        )
        invocation = (await session.execute(inv_stmt)).scalar_one_or_none()

        verdict_hex = decision.verdict_sha256.hex() if decision.verdict_sha256 else ""

        # Check for out-of-order or duplicate identical decision
        if (
            execution.status != "pending_async"
            or invocation is None
            or invocation.status != "running"
        ):
            if (
                invocation is not None
                and invocation.output_json
                and invocation.output_json.get("verdict_sha256") == verdict_hex
            ):
                return execution
            if (
                execution.verdict_json
                and execution.verdict_json.get("verdict_sha256") == verdict_hex
            ):
                return execution
            raise ProblemException(
                code="GATE_DECISION_OUT_OF_ORDER",
                status=409,
                title="Gate Decision Out Of Order",
                detail="Invocation is not currently running or execution is not pending_async",
            )

        # 2. Lock issue and resolve metadata
        issue_stmt = (
            select(Issue)
            .where(Issue.id == execution.issue_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        issue = (await session.execute(issue_stmt)).scalar_one_or_none()
        if issue is None:  # pragma: no cover
            not_found()

        hook = await session.get(WorkflowTransitionHook, hook_uuid)
        if hook is None:  # pragma: no cover
            not_found()

        if not _is_valid_hook_manifest(hook):
            await _reject_manifest_mismatch(
                session,
                execution=execution,
                issue=issue,
                hook=hook,
                invocation=invocation,
            )

        agent_def = (
            await session.get(AgentDefinition, hook.agent_definition_id)
            if hook.agent_definition_id
            else None
        )
        from_state = await session.get(WorkflowState, execution.from_state_id)
        to_state = await session.get(WorkflowState, execution.to_state_id)
        project = await session.get(Project, execution.project_id)

        issue_key = f"{project.identifier}-{issue.sequence_id}" if project else str(issue.id)
        from_name = from_state.name if from_state else "Unknown"
        to_name = to_state.name if to_state else "Unknown"
        agent_slug = agent_def.slug if agent_def else "agent"
        harness_kind = agent_def.harness_kind if agent_def else "in_app_sdk"
        harness_label = compute_harness_label(agent_def)

        # 3. Validate decision.field_updates against hook.allowed_mutable_fields
        fail_open_warn_code: str | None = None
        if decision.field_updates:
            try:
                validate_field_updates(hook.allowed_mutable_fields, dict(decision.field_updates))
            except ProblemException:
                if hook.failure_policy == "fail_open_warn":
                    fail_open_warn_code = "HOOK_MUTATION_NOT_ALLOWED"
                    inv_actor = (
                        agent_def.principal_id if agent_def else execution.invoking_principal_id
                    )
                    async with _ephemeral_agent_write_scope(
                        session,
                        workspace_id=execution.workspace_id,
                        issue_id=issue.id,
                        actor_id=inv_actor,
                        use_ephemeral_acl=bool(agent_def and agent_def.principal_id is not None),
                    ):
                        await record_activity(
                            session=session,
                            workspace_id=execution.workspace_id,
                            object_id=issue.id,
                            actor_principal_id=inv_actor,
                            event_type=ActivityEventType.HOOK_FAIL_OPEN_WARN,
                            payload={
                                "hook_name": hook.name,
                                "error": "HOOK_MUTATION_NOT_ALLOWED",
                                "execution_id": str(execution.id),
                                "gate_evaluated": False,
                                "fail_open_warn": True,
                            },
                        )
                    decision = GateDecision(
                        decision=decision.decision,
                        reason_markdown=decision.reason_markdown,
                        field_updates={},
                        add_labels=decision.add_labels,
                        add_links=decision.add_links,
                        verdict_sha256=decision.verdict_sha256,
                        latency_ms=decision.latency_ms,
                        cited_files=decision.cited_files,
                        grade=decision.grade,
                    )
                else:
                    return await cls.record_failure(
                        session, execution.id, hook.id, "HOOK_MUTATION_NOT_ALLOWED"
                    )

        invoker_channel = await cls._resolve_execution_actor_channel(
            session, execution.id, invocation=invocation
        )

        # 4. Handle REJECT verdict
        if decision.decision == "reject":
            project_default_rework = (
                getattr(project, "default_max_rework_attempts", None)
                if project is not None
                else None
            )
            max_rework = resolve_effective_max_rework_attempts(
                hook_max=getattr(hook, "max_rework_attempts", None),
                project_default=project_default_rework,
            )
            if max_rework > 0:
                issue.rework_rejection_streak = (issue.rework_rejection_streak or 0) + 1
                if issue.rework_rejection_streak >= max_rework:
                    issue.rework_tripped_at = now
                is_tripped = issue.rework_tripped_at is not None
                rework_warning = format_rework_countdown_warning(
                    issue.rework_rejection_streak,
                    max_rework,
                    is_tripped=is_tripped,
                )
            else:
                is_tripped = False
                rework_warning = None

            rework_streak = int(issue.rework_rejection_streak or 0)
            rework_remaining = compute_rework_remaining_attempts(
                rework_streak,
                max_rework,
                is_tripped=is_tripped,
            )
            rework_tripped_iso = (
                issue.rework_tripped_at.isoformat() if issue.rework_tripped_at is not None else None
            )

            duration_us = int(decision.latency_ms * 1000)
            reason_preview = format_reason_preview(decision.reason_markdown)

            invocation.status = "rejected"
            invocation.duration_us = duration_us
            invocation.completed_at = now
            invocation.output_json = {
                "decision": "reject",
                "reason": decision.reason_markdown,
                "verdict_sha256": verdict_hex,
                "cited_files": list(decision.cited_files),
                "grade": decision.grade,
                "rework_rejection_streak": rework_streak,
                "rework_max_attempts": max_rework,
                "rework_remaining_attempts": rework_remaining,
                "rework_tripped_at": rework_tripped_iso,
                "rework_warning": rework_warning,
            }

            execution.status = "rejected"
            execution.verdict_json = {
                "decision": "reject",
                "hook_name": hook.name,
                "reason": decision.reason_markdown,
                "verdict_sha256": verdict_hex,
                "latency_ms": decision.latency_ms,
                "cited_files": list(decision.cited_files),
                "grade": decision.grade,
                "rework_rejection_streak": rework_streak,
                "rework_max_attempts": max_rework,
                "rework_remaining_attempts": rework_remaining,
                "rework_tripped_at": rework_tripped_iso,
                "rework_warning": rework_warning,
            }
            execution.completed_at = now

            # Clear hold and flush execution/issue updates under caller/admin context
            # before posting agent-authored comment and activity.
            issue.pending_transition_exec_id = None
            await session.flush()
            await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)

            # Post veto comment authored by agent principal via ephemeral scoped write path
            reject_comment: IssueComment | None = None
            if agent_def is not None and agent_def.principal_id is not None:
                veto_body = format_veto_comment(
                    hook.name,
                    harness_label,
                    from_name,
                    to_name,
                    decision.reason_markdown,
                    grade=decision.grade,
                    rework_warning=rework_warning,
                )
                veto_body = (
                    f"{veto_body}\n\n"
                    f"[View gate transcript ->]({build_transcript_ui_link(execution.id)})"
                )
                reject_comment = await _post_agent_gate_comment(
                    session,
                    workspace_id=issue.workspace_id,
                    issue_id=issue.id,
                    author_id=agent_def.principal_id,
                    body_markdown=veto_body,
                    use_ephemeral_acl=True,
                )

            reject_actor_id = (
                agent_def.principal_id if agent_def else execution.invoking_principal_id
            )
            tool_call_count, has_transcript = await _resolve_transcript_activity_stats(
                session, execution.id
            )
            reject_activity_payload: dict[str, Any] = {
                "hook_name": hook.name,
                "harness_label": harness_label,
                "verdict_sha256": verdict_hex,
                "latency_ms": decision.latency_ms,
                "reason_preview": reason_preview,
                "execution_id": str(execution.id),
                "actor_channel": invoker_channel,
                "tool_call_count": tool_call_count,
                "has_transcript": has_transcript,
                "transcript_url": build_transcript_api_url(issue.id, execution.id),
                "rework_rejection_streak": rework_streak,
                "rework_max_attempts": max_rework,
                "rework_remaining_attempts": rework_remaining,
                "rework_tripped_at": rework_tripped_iso,
                "rework_warning": rework_warning,
            }
            if reject_comment is not None:
                reject_activity_payload["audit_comment_id"] = str(reject_comment.id)
            if decision.grade is not None:
                reject_activity_payload["grade"] = decision.grade
            # Record GATE_REJECTED activity
            async with _ephemeral_agent_write_scope(
                session,
                workspace_id=execution.workspace_id,
                issue_id=issue.id,
                actor_id=reject_actor_id,
                use_ephemeral_acl=bool(agent_def and agent_def.principal_id is not None),
            ):
                await record_activity(
                    session=session,
                    workspace_id=execution.workspace_id,
                    object_id=issue.id,
                    actor_principal_id=reject_actor_id,
                    event_type=ActivityEventType.GATE_REJECTED,
                    payload=reject_activity_payload,
                )

            # Emit workflow.gate.rejected outbox event
            reject_project_key = project.identifier if project else ""
            reject_actor_label = (
                await resolve_actor_label(session, agent_def.principal_id)
                if agent_def and agent_def.principal_id is not None
                else agent_slug
            )
            reject_outbox_payload: dict[str, Any] = {
                "execution_id": str(execution.id),
                "hook_name": hook.name,
                "agent_slug": agent_slug,
                "harness_kind": harness_kind,
                "harness_label": harness_label,
                "from_state": from_name,
                "to_state": to_name,
                "to_state_name": to_name,
                "from_state_id": str(execution.from_state_id),
                "to_state_id": str(execution.to_state_id),
                "started_at": execution.created_at.isoformat(),
                "completed_at": now.isoformat(),
                "latency_ms": decision.latency_ms,
                "verdict_sha256": verdict_hex,
                "reason_preview": reason_preview,
                "rework_rejection_streak": rework_streak,
                "rework_max_attempts": max_rework,
                "rework_remaining_attempts": rework_remaining,
                "rework_tripped_at": rework_tripped_iso,
                "rework_warning": rework_warning,
            }
            if reject_comment is not None:
                reject_outbox_payload["audit_comment_id"] = str(reject_comment.id)
            if decision.grade is not None:
                reject_outbox_payload["grade"] = decision.grade
            await _enqueue_gate_outbox_event(
                session,
                execution=execution,
                issue=issue,
                topic=GateEventType.REJECTED,
                activity_event_type="GATE_REJECTED",
                project_key=reject_project_key,
                issue_key=issue_key,
                actor_label=reject_actor_label,
                payload=reject_outbox_payload,
            )

            await session.flush()
            return execution

        # 5. Handle APPROVE verdict
        # Check if more agent hooks exist sequentially
        next_hooks = await _find_next_agent_hooks(session, execution, hook)

        if next_hooks:
            # More agent hooks remain: mark current allowed and open next invocation
            duration_us = int(decision.latency_ms * 1000)
            invocation.status = "allowed"
            invocation.duration_us = duration_us
            invocation.completed_at = now
            invocation.output_json = {
                "decision": "approve",
                "field_updates": dict(decision.field_updates),
                "verdict_sha256": verdict_hex,
                "actor_channel": invoker_channel,
                **({"fail_open_warn": fail_open_warn_code} if fail_open_warn_code else {}),
            }
            await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)

            return await _open_next_agent_invocation(
                session,
                execution=execution,
                issue=issue,
                next_hook=next_hooks[0],
                now=now,
                actor_channel=invoker_channel,
            )

        # 6. Last agent hook approved: check composite TOCTOU invariants
        current_snapshot_sha256 = await compute_issue_toctou_snapshot_digest(session, issue)

        if (
            not hmac.compare_digest(
                current_snapshot_sha256, bytes(execution.issue_body_sha256_snapshot)
            )
            or issue.state_id != execution.from_state_id
        ):
            # TOCTOU MISMATCH: STALE SNAPSHOT!
            duration_us = int(decision.latency_ms * 1000)
            invocation.status = "error"
            invocation.error_code = "STALE_SNAPSHOT"
            invocation.duration_us = duration_us
            invocation.completed_at = now

            execution.status = "cancelled"
            execution.verdict_json = {
                "decision": "cancelled",
                "reason": "Issue modified concurrently (stale snapshot)",
                "verdict_sha256": verdict_hex,
            }
            execution.completed_at = now

            # Clear hold
            issue.pending_transition_exec_id = None
            await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)

            # Record GATE_ABORTED_STALE activity
            tool_call_count, has_transcript = await _resolve_transcript_activity_stats(
                session, execution.id
            )
            async with _ephemeral_agent_write_scope(
                session,
                workspace_id=execution.workspace_id,
                issue_id=issue.id,
                actor_id=execution.invoking_principal_id,
                use_ephemeral_acl=False,
            ):
                await record_activity(
                    session=session,
                    workspace_id=execution.workspace_id,
                    object_id=issue.id,
                    actor_principal_id=execution.invoking_principal_id,
                    event_type=ActivityEventType.GATE_ABORTED_STALE,
                    payload={
                        "hook_name": hook.name,
                        "reason": "STALE_SNAPSHOT",
                        "execution_id": str(execution.id),
                        "actor_channel": invoker_channel,
                        "tool_call_count": tool_call_count,
                        "has_transcript": has_transcript,
                        "transcript_url": build_transcript_api_url(issue.id, execution.id),
                    },
                )

            # Emit workflow.gate.cancelled outbox event
            stale_project_key = project.identifier if project else ""
            stale_actor_label = await resolve_actor_label(session, execution.invoking_principal_id)
            await _enqueue_gate_outbox_event(
                session,
                execution=execution,
                issue=issue,
                topic=GateEventType.CANCELLED,
                activity_event_type="GATE_CANCELLED",
                project_key=stale_project_key,
                issue_key=issue_key,
                actor_label=stale_actor_label,
                payload={
                    "execution_id": str(execution.id),
                    "hook_name": hook.name,
                    "agent_slug": agent_slug,
                    "harness_kind": harness_kind,
                    "harness_label": harness_label,
                    "from_state": from_name,
                    "to_state": to_name,
                    "to_state_name": to_name,
                    "from_state_id": str(execution.from_state_id),
                    "to_state_id": str(execution.to_state_id),
                    "started_at": execution.created_at.isoformat(),
                    "completed_at": now.isoformat(),
                    "reason_preview": "STALE_SNAPSHOT: Issue modified concurrently",
                },
            )

            await session.flush()
            return execution

        # 7. TOCTOU verified: COMMIT TRANSITION!
        duration_us = int(decision.latency_ms * 1000)
        bounded_reason = (decision.reason_markdown or "")[:16384]
        reason_preview = format_reason_preview(decision.reason_markdown or "")
        invocation.status = "allowed"
        invocation.duration_us = duration_us
        invocation.completed_at = now
        invocation.output_json = {
            "decision": "approve",
            "field_updates": dict(decision.field_updates),
            "verdict_sha256": verdict_hex,
            "reason": bounded_reason,
            "reason_preview": reason_preview,
            "grade": decision.grade,
            "actor_channel": invoker_channel,
            **({"fail_open_warn": fail_open_warn_code} if fail_open_warn_code else {}),
        }

        # Apply accumulated field updates across all hook invocations
        inv_list_stmt = (
            select(WorkflowHookInvocation)
            .where(WorkflowHookInvocation.execution_id == execution.id)
            .order_by(WorkflowHookInvocation.started_at)
        )
        inv_rows = (await session.execute(inv_list_stmt)).scalars().all()
        has_prior_fail_open_warn = any(
            bool((r.output_json or {}).get("fail_open_warn")) for r in inv_rows
        )
        has_fail_open_warn = fail_open_warn_code is not None or has_prior_fail_open_warn
        has_degraded_hook = any(
            r.status in ("error", "timed_out", "rejected", "skipped") for r in inv_rows
        )
        is_clean_gate_pass = not has_fail_open_warn and not has_degraded_hook
        accumulated_updates: dict[str, Any] = {}
        for r in inv_rows:
            if r.output_json and isinstance(r.output_json.get("field_updates"), dict):
                accumulated_updates.update(r.output_json["field_updates"])
        if decision.field_updates:
            accumulated_updates.update(decision.field_updates)

        invoking_principal = await session.get(Principal, execution.invoking_principal_id)
        if accumulated_updates and invoking_principal:
            from kanban.api.deps import PrincipalContext  # noqa: PLC0415

            fake_caller = PrincipalContext(
                principal_id=execution.invoking_principal_id,
                workspace_id=execution.workspace_id,
            )
            await apply_field_updates(session, issue, accumulated_updates, fake_caller)

        # Apply add_labels
        if decision.add_labels:
            await cls._apply_labels(session, issue, decision.add_labels)

        # Apply add_links
        if decision.add_links:
            await cls._apply_links(
                session, issue, decision.add_links, execution.invoking_principal_id
            )

        # Release any active lease BEFORE mutating issue.state_id so autoflush
        # does not trigger LEASE_HELD on UPDATE issues while lease row still exists.
        if to_state is not None and to_state.state_group == "completed":
            from kanban.api.deps import PrincipalContext  # noqa: PLC0415
            from kanban.issues.lease_service import release_issue_lease  # noqa: PLC0415

            lease_caller = PrincipalContext(
                principal_id=execution.invoking_principal_id,
                workspace_id=execution.workspace_id,
                token_scopes=("session",),
                is_server_admin=True,
            )
            try:
                await release_issue_lease(session, lease_caller, str(issue.id))
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Failed to release lease for completed issue %s: %s",
                    issue.id,
                    exc,
                )

        # Set transaction-local execution ID for DB guard trigger and update state
        await session.execute(
            text("SELECT set_config('app.transition_exec_id', :val, true)"),
            {"val": str(execution.id)},
        )

        issue.state_id = execution.to_state_id
        issue.pending_transition_exec_id = None

        # Reset rework circuit breaker on successful human transition
        invoking_principal = await session.get(Principal, execution.invoking_principal_id)
        if invoking_principal is not None and invoking_principal.principal_type == "USER":
            issue.rework_rejection_streak = 0
            issue.rework_tripped_at = None

        prior_verdict = dict(execution.verdict_json or {})
        pending_complete_work = bool(prior_verdict.get("pending_complete_work"))
        pending_verification_proof = (
            dict(prior_verdict["verification_proof"])
            if isinstance(prior_verdict.get("verification_proof"), dict)
            else {}
        )
        preserved_attestations: dict[str, Any] = {
            k: prior_verdict[k]
            for k in ("commit_attestation", "slsa_provenance", "ci_check_run")
            if k in prior_verdict
        }

        execution.status = "approved"
        execution.verdict_json = {
            **preserved_attestations,
            "decision": "approve",
            "hook_name": hook.name,
            "verdict_sha256": verdict_hex,
            "latency_ms": decision.latency_ms,
            "cited_files": list(decision.cited_files),
            "reason": bounded_reason,
            "reason_preview": reason_preview,
            "grade": decision.grade,
            "gate_evaluated": is_clean_gate_pass,
            "fail_open_warn": fail_open_warn_code or has_prior_fail_open_warn,
            "gate_bypassed": False,
        }
        execution.completed_at = now

        # Flush execution/issue updates under caller/admin context before posting
        # approval comment via ephemeral scoped write path and actor-scoped activities.
        await session.flush()
        await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)
        approve_author_id = (
            agent_def.principal_id
            if agent_def and agent_def.principal_id is not None
            else execution.invoking_principal_id
        )
        approve_comment_body = format_approve_comment(
            hook.name,
            harness_label,
            from_name,
            to_name,
            decision.reason_markdown or "",
            grade=decision.grade,
        )
        approve_comment_body = (
            f"{approve_comment_body}\n\n"
            f"[View gate transcript ->]({build_transcript_ui_link(execution.id)})"
        )
        comment = await _post_agent_gate_comment(
            session,
            workspace_id=issue.workspace_id,
            issue_id=issue.id,
            author_id=approve_author_id,
            body_markdown=approve_comment_body,
            use_ephemeral_acl=bool(agent_def and agent_def.principal_id is not None),
        )
        tool_call_count, has_transcript = await _resolve_transcript_activity_stats(
            session, execution.id
        )
        async with _ephemeral_agent_write_scope(
            session,
            workspace_id=execution.workspace_id,
            issue_id=issue.id,
            actor_id=approve_author_id,
            use_ephemeral_acl=bool(agent_def and agent_def.principal_id is not None),
        ):
            await record_activity(
                session=session,
                workspace_id=execution.workspace_id,
                object_id=issue.id,
                actor_principal_id=approve_author_id,
                event_type=ActivityEventType.COMMENT_CREATED,
                payload={"comment_id": str(comment.id)},
            )

            # Record GATE_APPROVED activity
            approve_activity_payload: dict[str, Any] = {
                "hook_name": hook.name,
                "harness_label": harness_label,
                "verdict_sha256": verdict_hex,
                "latency_ms": decision.latency_ms,
                "execution_id": str(execution.id),
                "actor_channel": invoker_channel,
                "gate_evaluated": is_clean_gate_pass,
                "fail_open_warn": has_fail_open_warn,
                "gate_bypassed": False,
                "tool_call_count": tool_call_count,
                "has_transcript": has_transcript,
                "transcript_url": build_transcript_api_url(issue.id, execution.id),
                "audit_comment_id": str(comment.id),
                "reason_preview": reason_preview,
            }
            if decision.grade is not None:
                approve_activity_payload["grade"] = decision.grade
            await record_activity(
                session=session,
                workspace_id=execution.workspace_id,
                object_id=issue.id,
                actor_principal_id=approve_author_id,
                event_type=ActivityEventType.GATE_APPROVED,
                payload=approve_activity_payload,
            )

        async with _ephemeral_agent_write_scope(
            session,
            workspace_id=execution.workspace_id,
            issue_id=issue.id,
            actor_id=execution.invoking_principal_id,
            use_ephemeral_acl=False,
        ):
            await record_activity(
                session=session,
                workspace_id=execution.workspace_id,
                object_id=issue.id,
                actor_principal_id=execution.invoking_principal_id,
                event_type=ActivityEventType.ISSUE_STATE_CHANGED,
                payload={
                    "from_state_id": str(execution.from_state_id),
                    "to_state_id": str(execution.to_state_id),
                    "from_state": from_name,
                    "to_state": to_name,
                    "transition_execution_id": str(execution.id),
                },
            )
            if pending_complete_work:
                await record_activity(
                    session=session,
                    workspace_id=execution.workspace_id,
                    object_id=issue.id,
                    actor_principal_id=execution.invoking_principal_id,
                    event_type=ActivityEventType.WORK_COMPLETED,
                    payload=pending_verification_proof,
                )

        # Emit workflow.gate.approved outbox event
        approve_project_key = project.identifier if project else ""
        approve_actor_label = (
            await resolve_actor_label(session, agent_def.principal_id)
            if agent_def and agent_def.principal_id is not None
            else agent_slug
        )
        approve_outbox_payload: dict[str, Any] = {
            "execution_id": str(execution.id),
            "hook_name": hook.name,
            "agent_slug": agent_slug,
            "harness_kind": harness_kind,
            "harness_label": harness_label,
            "from_state": from_name,
            "to_state": to_name,
            "to_state_name": to_name,
            "from_state_id": str(execution.from_state_id),
            "to_state_id": str(execution.to_state_id),
            "started_at": execution.created_at.isoformat(),
            "completed_at": now.isoformat(),
            "latency_ms": decision.latency_ms,
            "verdict_sha256": verdict_hex,
            "reason_preview": reason_preview,
            "audit_comment_id": str(comment.id),
        }
        if decision.grade is not None:
            approve_outbox_payload["grade"] = decision.grade
        await _enqueue_gate_outbox_event(
            session,
            execution=execution,
            issue=issue,
            topic=GateEventType.APPROVED,
            activity_event_type="GATE_APPROVED",
            project_key=approve_project_key,
            issue_key=issue_key,
            actor_label=approve_actor_label,
            payload=approve_outbox_payload,
        )

        await session.flush()
        await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)
        return execution

    @classmethod
    async def record_failure(  # noqa: C901, PLR0912, PLR0913, PLR0915
        cls,
        session: AsyncSession | None = None,
        execution_id: uuid.UUID | str | None = None,
        hook_id: uuid.UUID | str | None = None,
        code: str = "GATE_TIMEOUT",
        *,
        invocation_id: uuid.UUID | str | None = None,
        error_code: str | None = None,
        detail: str | None = None,
    ) -> WorkflowTransitionExecution:
        """Record a gate timeout or error execution failure."""
        if session is None:
            msg = "session must be provided to record_failure"
            raise ValueError(msg)
        if invocation_id is not None and (execution_id is None or hook_id is None):
            inv_lookup = await session.get(WorkflowHookInvocation, uuid.UUID(str(invocation_id)))
            if inv_lookup is None:
                raise ProblemException(
                    code="INVOCATION_NOT_FOUND",
                    status=404,
                    title="Invocation Not Found",
                    detail="Hook invocation not found",
                )
            execution_id = inv_lookup.execution_id
            hook_id = inv_lookup.hook_id

        if execution_id is None or hook_id is None:
            msg = "execution_id and hook_id, or invocation_id must be provided"
            raise ValueError(msg)

        raw_code = error_code or code
        effective_code, legacy_detail = _split_failure_code(raw_code)
        detail = _bound_detail(detail if detail is not None else legacy_detail)
        exec_uuid = uuid.UUID(str(execution_id))
        hook_uuid = uuid.UUID(str(hook_id))
        now = dt.datetime.now(dt.UTC)

        exec_stmt = (
            select(WorkflowTransitionExecution)
            .where(WorkflowTransitionExecution.id == exec_uuid)
            .with_for_update()
        )
        execution = (await session.execute(exec_stmt)).scalar_one_or_none()
        if execution is None:
            raise ProblemException(
                code="EXECUTION_NOT_FOUND",
                status=404,
                title="Execution Not Found",
                detail="Workflow transition execution not found",
            )

        inv_stmt = (
            select(WorkflowHookInvocation)
            .where(
                WorkflowHookInvocation.execution_id == exec_uuid,
                WorkflowHookInvocation.hook_id == hook_uuid,
            )
            .with_for_update()
        )
        invocation = (await session.execute(inv_stmt)).scalar_one_or_none()
        if invocation is None:
            raise ProblemException(
                code="INVOCATION_NOT_FOUND",
                status=404,
                title="Invocation Not Found",
                detail="Hook invocation not found",
            )

        # Terminal-state idempotency: late or duplicate failures never overwrite a verdict.
        if execution.status != "pending_async" or invocation.status != "running":
            return execution

        issue_stmt = (
            select(Issue)
            .where(Issue.id == execution.issue_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        issue = (await session.execute(issue_stmt)).scalar_one_or_none()
        if issue is None:  # pragma: no cover
            not_found()

        hook = await session.get(WorkflowTransitionHook, hook_uuid)
        if hook is None:  # pragma: no cover
            not_found()

        if not _is_valid_hook_manifest(hook):
            effective_code = "HOOK_MANIFEST_MISMATCH"
            detail = f"Cryptographic manifest mismatch on hook '{hook.name}'"

        agent_def = (
            await session.get(AgentDefinition, hook.agent_definition_id)
            if hook.agent_definition_id
            else None
        )
        from_state = await session.get(WorkflowState, execution.from_state_id)
        to_state = await session.get(WorkflowState, execution.to_state_id)
        project = await session.get(Project, execution.project_id)

        issue_key = f"{project.identifier}-{issue.sequence_id}" if project else str(issue.id)
        from_name = from_state.name if from_state else "Unknown"
        to_name = to_state.name if to_state else "Unknown"
        agent_slug = agent_def.slug if agent_def else "agent"
        harness_kind = agent_def.harness_kind if agent_def else "in_app_sdk"
        harness_label = compute_harness_label(agent_def)

        is_timeout = effective_code in {"TIMED_OUT", "GATE_TIMEOUT"}
        invoker_channel = await cls._resolve_execution_actor_channel(
            session, execution.id, invocation=invocation
        )

        # Check failure_policy: fail_open_warn vs fail_closed (completed state MUST fail closed)
        is_completed_target = to_state is not None and to_state.state_group == "completed"
        if (
            hook.failure_policy == "fail_open_warn"
            and not is_completed_target
            and effective_code not in _FAIL_CLOSED_SECURITY_CODES
        ):
            inv_status = "timed_out" if is_timeout else "error"
            invocation.status = inv_status
            invocation.error_code = effective_code
            invocation.output_json = {
                **(invocation.output_json or {}),
                "fail_open_warn": effective_code,
                "gate_evaluated": False,
                "actor_channel": invoker_channel,
            }
            invocation.completed_at = now

            tool_call_count, has_transcript = await _resolve_transcript_activity_stats(
                session, execution.id
            )
            fail_warn_actor = (
                agent_def.principal_id if agent_def else execution.invoking_principal_id
            )
            async with _ephemeral_agent_write_scope(
                session,
                workspace_id=execution.workspace_id,
                issue_id=issue.id,
                actor_id=fail_warn_actor,
                use_ephemeral_acl=bool(agent_def and agent_def.principal_id is not None),
            ):
                await record_activity(
                    session=session,
                    workspace_id=execution.workspace_id,
                    object_id=issue.id,
                    actor_principal_id=fail_warn_actor,
                    event_type=ActivityEventType.GATE_FAIL_OPEN_WARN,
                    payload={
                        "hook_name": hook.name,
                        "error": effective_code,
                        "execution_id": str(execution.id),
                        "actor_channel": invoker_channel,
                        "gate_evaluated": False,
                        "fail_open_warn": True,
                        "tool_call_count": tool_call_count,
                        "has_transcript": has_transcript,
                        "transcript_url": build_transcript_api_url(issue.id, execution.id),
                    },
                )

            # Check if more agent hooks exist sequentially
            next_hooks = await _find_next_agent_hooks(session, execution, hook)

            if next_hooks:
                await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)
                return await _open_next_agent_invocation(
                    session,
                    execution=execution,
                    issue=issue,
                    next_hook=next_hooks[0],
                    now=now,
                    actor_channel=invoker_channel,
                )

            # Last hook with fail_open_warn -> check composite TOCTOU and commit
            current_snapshot_sha256 = await compute_issue_toctou_snapshot_digest(session, issue)

            if (
                not hmac.compare_digest(
                    current_snapshot_sha256, bytes(execution.issue_body_sha256_snapshot)
                )
                or issue.state_id != execution.from_state_id
            ):
                execution.status = "cancelled"
                execution.completed_at = now
                issue.pending_transition_exec_id = None
                await session.flush()
                await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)
                return execution

            await session.execute(
                text("SELECT set_config('app.transition_exec_id', :val, true)"),
                {"val": str(execution.id)},
            )
            issue.state_id = execution.to_state_id
            issue.pending_transition_exec_id = None
            execution.status = "approved"
            execution.verdict_json = {
                "decision": "approve",
                "fail_open_warn": effective_code,
                "gate_evaluated": False,
                "gate_bypassed": False,
            }
            execution.completed_at = now
            await session.flush()
            await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)
            return execution

        # Fail closed: reject/time out
        final_status = "timed_out" if is_timeout else "rejected"
        timeout_ms = resolve_effective_gate_timeout_ms(
            hook_timeout_ms=hook.timeout_ms,
            project_default_timeout_ms=project.default_gate_timeout_ms if project else None,
            agent_timeout_ms=agent_def.timeout_ms if agent_def else None,
        )
        if is_timeout:
            reason_text = detail or f"Gate timed out after {timeout_ms} ms"
        else:
            reason_text = detail or f"Gate failed: {effective_code}"

        invocation.status = "timed_out" if is_timeout else "error"
        invocation.error_code = effective_code
        invocation.completed_at = now

        verdict_payload: dict[str, Any] = {
            "decision": "timed_out" if is_timeout else "error",
            "system_error": not is_timeout,
            "outcome_kind": "timeout" if is_timeout else "system_error",
            "hook_name": hook.name,
            "reason": reason_text,
            "code": effective_code,
        }
        execution.status = final_status
        execution.verdict_json = verdict_payload
        invocation.output_json = {**(invocation.output_json or {}), **verdict_payload}
        execution.completed_at = now

        # Clear hold
        issue.pending_transition_exec_id = None
        if hasattr(issue, "pending_gate_invocation_id"):
            issue.pending_gate_invocation_id = None

        # Flush execution/issue updates under caller/admin context before posting
        # agent-authored comment via ephemeral scoped write path and actor-scoped activity.
        await session.flush()
        await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)

        # Post veto comment authored by agent principal via ephemeral scoped write path
        fail_comment: IssueComment | None = None
        if agent_def is not None and agent_def.principal_id is not None:
            if is_timeout:
                header = (
                    f"🛑🤖 Gate `{hook.name}` ({harness_label}) vetoed {from_name} -> {to_name}"
                )
            else:
                header = (
                    f"⚠️🤖 Gate `{hook.name}` ({harness_label}) encountered a system error "
                    f"({effective_code}) during {from_name} -> {to_name} (not a QA content veto)"
                )
            veto_comment_body = (
                f"{header}\n\n{reason_text}\n\n"
                f"[View gate transcript ->]({build_transcript_ui_link(execution.id)})"
            )
            fail_comment = await _post_agent_gate_comment(
                session,
                workspace_id=issue.workspace_id,
                issue_id=issue.id,
                author_id=agent_def.principal_id,
                body_markdown=veto_comment_body,
                use_ephemeral_acl=True,
            )

        fail_actor_id = agent_def.principal_id if agent_def else execution.invoking_principal_id
        act_type = (
            ActivityEventType.GATE_TIMED_OUT if is_timeout else ActivityEventType.GATE_REJECTED
        )
        fail_reason_preview = format_reason_preview(reason_text)
        tool_call_count, has_transcript = await _resolve_transcript_activity_stats(
            session, execution.id
        )
        fail_activity_payload: dict[str, Any] = {
            "hook_name": hook.name,
            "harness_label": harness_label,
            "error": effective_code,
            "reason_preview": fail_reason_preview,
            "execution_id": str(execution.id),
            "actor_channel": invoker_channel,
            "tool_call_count": tool_call_count,
            "has_transcript": has_transcript,
            "transcript_url": build_transcript_api_url(issue.id, execution.id),
        }
        if fail_comment is not None:
            fail_activity_payload["audit_comment_id"] = str(fail_comment.id)
        if not is_timeout:
            fail_activity_payload["system_error"] = True
            fail_activity_payload["outcome_kind"] = "system_error"

        # Record failure activity under transient actor-scoped visibility context
        async with _ephemeral_agent_write_scope(
            session,
            workspace_id=execution.workspace_id,
            issue_id=issue.id,
            actor_id=fail_actor_id,
            use_ephemeral_acl=bool(agent_def and agent_def.principal_id is not None),
        ):
            await record_activity(
                session=session,
                workspace_id=execution.workspace_id,
                object_id=issue.id,
                actor_principal_id=fail_actor_id,
                event_type=act_type,
                payload=fail_activity_payload,
            )

        outbox_topic = GateEventType.TIMED_OUT if is_timeout else GateEventType.REJECTED
        fail_project_key = project.identifier if project else ""
        fail_actor_label = (
            await resolve_actor_label(session, agent_def.principal_id)
            if agent_def and agent_def.principal_id is not None
            else agent_slug
        )
        fail_outbox_payload: dict[str, Any] = {
            "execution_id": str(execution.id),
            "hook_name": hook.name,
            "agent_slug": agent_slug,
            "harness_kind": harness_kind,
            "harness_label": harness_label,
            "from_state": from_name,
            "to_state": to_name,
            "to_state_name": to_name,
            "from_state_id": str(execution.from_state_id),
            "to_state_id": str(execution.to_state_id),
            "started_at": execution.created_at.isoformat(),
            "completed_at": now.isoformat(),
            "reason_preview": fail_reason_preview,
        }
        if fail_comment is not None:
            fail_outbox_payload["audit_comment_id"] = str(fail_comment.id)
        if not is_timeout:
            fail_outbox_payload["system_error"] = True
            fail_outbox_payload["outcome_kind"] = "system_error"
        await _enqueue_gate_outbox_event(
            session,
            execution=execution,
            issue=issue,
            topic=outbox_topic,
            activity_event_type="GATE_TIMED_OUT" if is_timeout else "GATE_REJECTED",
            project_key=fail_project_key,
            issue_key=issue_key,
            actor_label=fail_actor_label,
            payload=fail_outbox_payload,
        )

        await session.flush()
        await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)
        return execution

    @classmethod
    async def cancel(
        cls,
        session: AsyncSession,
        execution_id: uuid.UUID | str,
        actor: PrincipalContext,
    ) -> WorkflowTransitionExecution:
        """Cancel a pending async transition execution (invoking user or project admin)."""
        exec_uuid = uuid.UUID(str(execution_id))
        now = dt.datetime.now(dt.UTC)

        exec_stmt = (
            select(WorkflowTransitionExecution)
            .where(WorkflowTransitionExecution.id == exec_uuid)
            .with_for_update()
        )
        execution = (await session.execute(exec_stmt)).scalar_one_or_none()
        if execution is None or execution.status != "pending_async":
            not_found()

        # Authorization: caller is invoking principal OR has PROJECT_ADMIN
        is_invoker = actor.principal_id == execution.invoking_principal_id
        if not is_invoker:
            caps = await evaluate_capabilities(session, actor, execution.project_id)
            if Capability.ADMIN not in caps:
                not_found()

        issue_stmt = select(Issue).where(Issue.id == execution.issue_id).with_for_update()
        issue = (await session.execute(issue_stmt)).scalar_one_or_none()
        if issue is None:  # pragma: no cover
            not_found()

        from_state = await session.get(WorkflowState, execution.from_state_id)
        to_state = await session.get(WorkflowState, execution.to_state_id)
        project = await session.get(Project, execution.project_id)
        issue_key = f"{project.identifier}-{issue.sequence_id}" if project else str(issue.id)

        # Cancel running invocation if present
        inv_stmt = (
            select(WorkflowHookInvocation)
            .where(
                WorkflowHookInvocation.execution_id == execution.id,
                WorkflowHookInvocation.status == "running",
            )
            .with_for_update()
        )
        inv = (await session.execute(inv_stmt)).scalar_one_or_none()
        if inv:
            inv.status = "error"
            inv.error_code = "CANCELLED"
            inv.completed_at = now

        execution.status = "cancelled"
        execution.verdict_json = {"decision": "cancelled", "actor": str(actor.principal_id)}
        execution.completed_at = now

        if issue.pending_transition_exec_id == execution.id:
            issue.pending_transition_exec_id = None

        tool_call_count, has_transcript = await _resolve_transcript_activity_stats(
            session, execution.id
        )
        await record_activity(
            session=session,
            workspace_id=execution.workspace_id,
            object_id=issue.id,
            actor_principal_id=actor.principal_id,
            event_type=ActivityEventType.GATE_CANCELLED,
            payload={
                "transition_execution_id": str(execution.id),
                "execution_id": str(execution.id),
                "tool_call_count": tool_call_count,
                "has_transcript": has_transcript,
                "transcript_url": build_transcript_api_url(issue.id, execution.id),
            },
        )

        cancel_hook = (
            await session.get(WorkflowTransitionHook, inv.hook_id) if inv is not None else None
        )
        cancel_agent_def = (
            await session.get(AgentDefinition, cancel_hook.agent_definition_id)
            if cancel_hook and cancel_hook.agent_definition_id
            else None
        )
        cancel_project_key = project.identifier if project else ""
        cancel_actor_label = await resolve_actor_label(session, actor.principal_id)
        cancel_to_name = to_state.name if to_state else ""
        await _enqueue_gate_outbox_event(
            session,
            execution=execution,
            issue=issue,
            topic=GateEventType.CANCELLED,
            activity_event_type="GATE_CANCELLED",
            project_key=cancel_project_key,
            issue_key=issue_key,
            actor_label=cancel_actor_label,
            payload={
                "execution_id": str(execution.id),
                "hook_name": cancel_hook.name if cancel_hook else "agent_gate",
                "agent_slug": cancel_agent_def.slug if cancel_agent_def else "agent",
                "harness_kind": (
                    cancel_agent_def.harness_kind if cancel_agent_def else "in_app_sdk"
                ),
                "harness_label": compute_harness_label(cancel_agent_def),
                "from_state": from_state.name if from_state else "",
                "to_state": cancel_to_name,
                "to_state_name": cancel_to_name,
                "from_state_id": str(execution.from_state_id),
                "to_state_id": str(execution.to_state_id),
                "started_at": execution.created_at.isoformat(),
                "completed_at": now.isoformat(),
                "reason_preview": "Cancelled by operator",
            },
        )

        await session.flush()
        await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)
        return execution

    @classmethod
    async def _apply_labels(
        cls, session: AsyncSession, issue: Issue, labels: Sequence[str]
    ) -> None:
        """Apply labels proposed by gate decision."""
        if not labels:
            return
        lbl_stmt = select(ProjectLabel).where(
            ProjectLabel.project_id == issue.project_id,
            ProjectLabel.name.in_(labels),
        )
        matching = list((await session.execute(lbl_stmt)).scalars().all())
        for lbl in matching:
            existing = (
                await session.execute(
                    select(IssueLabel).where(
                        IssueLabel.issue_id == issue.id,
                        IssueLabel.label_id == lbl.id,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    IssueLabel(
                        workspace_id=issue.workspace_id,
                        issue_id=issue.id,
                        label_id=lbl.id,
                    )
                )

    @classmethod
    async def _apply_links(
        cls,
        session: AsyncSession,
        issue: Issue,
        links: Sequence[LinkSpec],
        creator_id: uuid.UUID,
    ) -> None:
        """Apply object links proposed by gate decision within same-project & caller scope."""
        from kanban.api.deps import PrincipalContext  # noqa: PLC0415

        source_proj = await session.get(Project, issue.project_id)
        creator_ctx = PrincipalContext(
            principal_id=creator_id,
            workspace_id=issue.workspace_id,
            token_scopes=("session",),
        )

        async with session.begin_nested():
            for lspec in links:
                link_kind = str(lspec.link_type).strip().upper()
                if link_kind not in _ALLOWED_ISSUE_LINK_KINDS:
                    raise ProblemException(
                        code="HOOK_MUTATION_NOT_ALLOWED",
                        status=422,
                        title="Hook Link Not Allowed",
                        detail=f"Link kind '{link_kind}' is not permitted for issue gate links",
                    )

                target_key = lspec.target.strip()
                if "-" not in target_key:
                    continue
                parts = target_key.rsplit("-", 1)
                proj_ident = parts[0]
                try:
                    seq_num = int(parts[1])
                except ValueError:
                    continue

                if source_proj is None or proj_ident.upper() != source_proj.identifier.upper():
                    raise ProblemException(
                        code="HOOK_MUTATION_NOT_ALLOWED",
                        status=422,
                        title="Hook Link Not Allowed",
                        detail=(
                            "Target issue link is not permitted outside project scope "
                            "or without target capabilities."
                        ),
                    )

                target_issue_stmt = select(Issue).where(
                    Issue.workspace_id == issue.workspace_id,
                    Issue.project_id == issue.project_id,
                    Issue.sequence_id == seq_num,
                )
                target_issue = (await session.execute(target_issue_stmt)).scalar_one_or_none()
                if target_issue is None or target_issue.id == issue.id:
                    continue

                target_caps = await evaluate_capabilities(session, creator_ctx, target_issue.id)
                if Capability.VIEW not in target_caps or Capability.EDIT not in target_caps:
                    raise ProblemException(
                        code="HOOK_MUTATION_NOT_ALLOWED",
                        status=422,
                        title="Hook Link Not Allowed",
                        detail=(
                            "Target issue link is not permitted outside project scope "
                            "or without target capabilities."
                        ),
                    )

                link_exists = (
                    await session.execute(
                        select(ObjectLink).where(
                            ObjectLink.workspace_id == issue.workspace_id,
                            ObjectLink.source_id == issue.id,
                            ObjectLink.target_id == target_issue.id,
                            ObjectLink.link_type == link_kind,
                            ObjectLink.link_state == "ACTIVE",
                        )
                    )
                ).scalar_one_or_none()

                if link_exists is None:
                    new_link = ObjectLink(
                        id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
                        workspace_id=issue.workspace_id,
                        source_id=issue.id,
                        source_type="issue",
                        target_id=target_issue.id,
                        target_type="issue",
                        link_type=link_kind,
                        link_state="ACTIVE",
                        created_by_id=creator_id,
                    )
                    session.add(new_link)


_FAIL_CLOSED_SECURITY_CODES: Final[frozenset[str]] = frozenset(
    {
        "VERDICT_NONCE_MISMATCH",
        "VERDICT_AMBIGUOUS",
        "VERDICT_OUTPUT_TOO_LARGE",
        "VERDICT_NON_SUBSTANTIVE_REASON",
        "TOOL_NOT_PERMITTED",
        "TOOL_LOOP_LIMIT_EXCEEDED",
        "MCP_CALL_CAP_EXCEEDED",
        "HOOK_MANIFEST_MISMATCH",
        "HOOK_MUTATION_NOT_ALLOWED",
        "EGRESS_DENIED",
        "POLICY_ERROR",
        "REDIRECT_REFUSED",
        "TOO_MANY_TOOL_CALLS",
        "TOOL_NOT_ALLOWED",
    }
)
_MAX_SHORT_CODE_CHARS: Final[int] = 64
_MAX_DETAIL_CHARS: Final[int] = 16384


def _split_failure_code(raw: str) -> tuple[str, str | None]:
    """Split a legacy ``"CODE: detail"`` string into a bounded code and scrubbed detail."""
    code, sep, rest = (raw or "GATE_FAILED").partition(":")
    code = code.strip()[:_MAX_SHORT_CODE_CHARS] or "GATE_FAILED"
    return code, (rest.strip() if sep and rest.strip() else None)


def _bound_detail(detail: str | None) -> str | None:
    """Scrub secrets from detail text and bound its length."""
    if detail is None:
        return None
    return scrub_text(detail)[:_MAX_DETAIL_CHARS]


_TERMINAL_GATE_STATUSES: Final[frozenset[str]] = frozenset(
    {"approved", "rejected", "timed_out", "cancelled", "error", "failed"}
)


def _gate_result_from_row(
    execution_id: uuid.UUID, status: str, verdict: dict[str, Any] | None
) -> dict[str, Any]:
    """Map a terminal execution row to the structured MCP gate result."""
    verdict = verdict or {}
    comment = str(verdict.get("reason") or verdict.get("reason_preview") or "")
    findings = verdict.get("cited_files") or []
    grade = verdict.get("grade")
    if verdict.get("system_error") or verdict.get("decision") == "error":
        return {
            "grade": None,
            "passed": False,
            "status": "failed",
            "verdict": "error",
            "system_error": True,
            "error_code": verdict.get("code") or "GATE_FAILED",
            "comment": comment,
            "findings": [],
            "execution_id": str(execution_id),
        }
    if status in ("approved", "rejected"):
        out: dict[str, Any] = {
            "grade": grade,
            "passed": status == "approved",
            "status": status,
            "verdict": verdict.get("decision", status),
            "comment": comment,
            "findings": list(findings),
            "execution_id": str(execution_id),
        }
        for rw_key in (
            "rework_rejection_streak",
            "rework_max_attempts",
            "rework_remaining_attempts",
            "rework_tripped_at",
            "rework_warning",
        ):
            if rw_key in verdict and verdict[rw_key] is not None:
                out[rw_key] = verdict[rw_key]
        return out
    return {
        "grade": grade,
        "passed": False,
        "status": "failed",
        "verdict": verdict.get("decision", status),
        "comment": comment,
        "findings": list(findings),
        "error_code": verdict.get("code") or "GATE_FAILED",
        "execution_id": str(execution_id),
    }


async def wait_for_gate_execution(
    session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]],
    execution_id: uuid.UUID | str,
    *,
    timeout_ms: int,
    poll_interval_s: float = 0.25,
) -> dict[str, Any]:
    """Await a dispatched gate without holding a DB transaction during sleeps.

    Each poll opens a short session that is closed before sleeping. On deadline
    returns GATE_TIMEOUT without cancelling the background gate.
    """
    exec_uuid = uuid.UUID(str(execution_id))
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(timeout_ms, 0) / 1000.0
    while True:
        async with session_factory() as session:
            row = (
                await session.execute(
                    select(
                        WorkflowTransitionExecution.status,
                        WorkflowTransitionExecution.verdict_json,
                    ).where(WorkflowTransitionExecution.id == exec_uuid)
                )
            ).first()
        if row is None:
            return {
                "passed": False,
                "status": "failed",
                "error_code": "EXECUTION_NOT_FOUND",
                "execution_id": str(exec_uuid),
            }
        if row[0] in _TERMINAL_GATE_STATUSES:
            return _gate_result_from_row(exec_uuid, row[0], row[1])
        remaining = deadline - loop.time()
        if remaining <= 0:
            return {
                "passed": False,
                "status": "timeout",
                "error_code": "GATE_TIMEOUT",
                "execution_id": str(exec_uuid),
            }
        await asyncio.sleep(min(poll_interval_s, remaining))
