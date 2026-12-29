# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Workflow transition service and gate hook abstractions for issues (KB-P4-06)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable

from pydantic import ValidationError
from sqlalchemy import or_, select, text

from database.models.issue_lease import IssueLease  # noqa: TC001
from database.models.issues import Issue, IssueAssignee, IssueComment
from database.models.projects import Cycle, Project, WorkflowState
from database.models.workflow import WorkflowTransitionExecution, WorkflowTransitionHook
from kanban.api.problems import ProblemException
from kanban.content import ContentNormalizeError, normalize_to_markdown
from kanban.issues.lease_service import (
    DEFAULT_LEASE_TTL_SECONDS,
    acquire_or_renew_issue_lease,
    heartbeat_issue_lease,
    release_issue_lease,
    validate_caller_lease_and_fencing,
)
from kanban.issues.proof import (
    VerificationProof,
    hydrate_verification_proof,
    validate_proof_ticket_key,
    validate_reality_checker_report,
)
from kanban.issues.workpad_service import put_issue_workpad
from kanban.security.permissions import Capability, evaluate_capabilities, require_capability
from kanban.security.scrubber import scrub_text
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.issue_keys import resolve_issue_ref

_HTTP_ACCEPTED: Final[int] = 202

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext

__all__ = [
    "DefaultWorkflowGateHook",
    "GateHoldResult",
    "WorkflowGateHook",
    "begin_work",
    "complete_work",
    "get_workflow_gate_hook",
    "render_proof_table",
    "set_workflow_gate_hook",
    "transition_ticket",
]

MAX_BODY_BYTES: Final[int] = 65536
_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF


@dataclass(frozen=True, slots=True)
class GateHoldResult:
    """Provisional transition hold details emitted when a gate interceptor activates."""

    execution_id: uuid.UUID
    active_agent: str
    from_state: str
    to_state: str


@runtime_checkable
class WorkflowGateHook(Protocol):
    """Protocol for pluggable workflow transition helpers and gates."""

    async def evaluate_transition(  # noqa: PLR0913, PLR0917
        self,
        session: AsyncSession,
        caller: PrincipalContext,
        issue: Issue,
        from_state: WorkflowState,
        to_state: WorkflowState,
        verification_proof: dict[str, Any] | None = None,
    ) -> GateHoldResult | None:
        """Evaluate whether transition can proceed immediately or must be held."""
        ...


class DefaultWorkflowGateHook:
    """Default pass-through gate hook that introduces zero holds."""

    async def evaluate_transition(  # noqa: PLR0913, PLR0917
        self,
        session: AsyncSession,
        caller: PrincipalContext,
        issue: Issue,
        from_state: WorkflowState,
        to_state: WorkflowState,
        verification_proof: dict[str, Any] | None = None,
    ) -> GateHoldResult | None:
        """Allow all transitions without provisional hold."""
        del session, caller, issue, from_state, to_state, verification_proof
        return None


_ACTIVE_GATE_HOOK: WorkflowGateHook = DefaultWorkflowGateHook()


def get_workflow_gate_hook() -> WorkflowGateHook:
    """Retrieve active WorkflowGateHook."""
    return _ACTIVE_GATE_HOOK


def set_workflow_gate_hook(hook: WorkflowGateHook | None) -> None:
    """Configure active WorkflowGateHook."""
    global _ACTIVE_GATE_HOOK  # noqa: PLW0603
    _ACTIVE_GATE_HOOK = hook if hook is not None else DefaultWorkflowGateHook()


_IDEA_STATE_NAMES: Final[frozenset[str]] = frozenset(
    {"crazy_ideas", "crazy ideas", "ideas", "idea"}
)
_PASSING_GRADES: Final[frozenset[str]] = frozenset({"A", "A-", "A+"})
DEFAULT_COMPLETION_SUMMARY: Final[str] = "Completed via MCP"


def _pick_started_state(states: list[WorkflowState]) -> WorkflowState | None:
    """Pick the begin_work target among started-group states (ordered by sort_order).

    Order: is_default, exact "In Progress" (case-insensitive), first non-idea state,
    else the lowest sort_order state. Returns None when ``states`` is empty.
    """
    if not states:
        return None
    for st in states:
        if st.is_default:
            return st
    for st in states:
        if st.name.strip().lower() == "in progress":
            return st
    for st in states:
        if st.name.strip().lower() not in _IDEA_STATE_NAMES:
            return st
    return states[0]


def render_proof_table(summary_markdown: str, proof: dict[str, Any] | None) -> str:
    """Render markdown summary coupled with structured verification proof table."""
    if not proof:
        return summary_markdown.strip()
    qa_dir = str(proof.get("qa_dir", ""))
    rc_raw = proof.get("reality_checker")
    rc = rc_raw if isinstance(rc_raw, dict) and rc_raw else None
    verdict = str(rc.get("verdict", "")) if rc is not None else "Pending Gate"
    grade = str(rc.get("grade", "")) if rc is not None else "Pending Gate"
    report_path = str(rc.get("report_path", "")) if rc is not None else "Pending Gate"
    ci_run_url = str(proof.get("ci_run_url", ""))
    artifacts = proof.get("artifacts", [])
    count = len(artifacts) if isinstance(artifacts, list) else 0

    return (
        f"{summary_markdown.strip()}\n\n"
        "### Verification Proof\n"
        "| Metric | Value |\n"
        "| :--- | :--- |\n"
        f"| **QA Directory** | `{qa_dir}` |\n"
        f"| **Verdict** | `{verdict}` |\n"
        f"| **Grade** | `{grade}` |\n"
        f"| **Report** | `{report_path}` |\n"
        f"| **CI Run** | [{ci_run_url}]({ci_run_url}) |\n"
        f"| **Artifacts** | {count} files |"
    )


async def _check_if_match_etag(
    issue: Issue,
    if_match: str | None,
    session: AsyncSession | None = None,
    caller: PrincipalContext | None = None,
) -> None:
    """Validate optional If-Match ETag against composite issue ETag, SHA-256, or row_version."""
    if not if_match:
        return
    raw_etag = if_match.strip()
    if raw_etag.startswith("W/"):
        raw_etag = raw_etag[2:].strip()
    clean_match = raw_etag.strip('"')
    current_sha = issue.description_sha256.hex() if issue.description_sha256 else ""
    valid_etags = [current_sha.lower(), str(issue.row_version).lower()]

    if session is not None and caller is not None:
        from kanban.services.issues import serialize_issue  # noqa: PLC0415

        serialized = await serialize_issue(session, caller, issue)
        if serialized.etag:
            valid_etags.append(serialized.etag.strip('"').lower())

    if clean_match.lower() not in valid_etags:
        raise ProblemException(
            code="CONFLICT_ETAG",
            status=412,
            title="Precondition Failed",
            detail="If-Match ETag does not match current issue description ETag",
        )


async def _resolve_state_by_ref(
    session: AsyncSession,
    project_id: uuid.UUID,
    state_ref: str,
) -> WorkflowState:
    """Resolve workflow state in project by UUID string or exact/case-insensitive name."""
    clean_ref = state_ref.strip()
    try:
        state_uuid = uuid.UUID(clean_ref)
        res = await session.execute(
            select(WorkflowState).where(
                WorkflowState.project_id == project_id,
                WorkflowState.id == state_uuid,
            )
        )
        found = res.scalars().first()
        if found:
            return found
    except ValueError:
        pass

    res_name = await session.execute(
        select(WorkflowState).where(
            WorkflowState.project_id == project_id,
            WorkflowState.name.ilike(clean_ref),
        )
    )
    found_by_name = res_name.scalars().first()
    if found_by_name:
        return found_by_name

    valid_states_res = await session.execute(
        select(WorkflowState.name)
        .where(WorkflowState.project_id == project_id)
        .order_by(WorkflowState.sort_order.asc(), WorkflowState.id.asc())
    )
    valid_state_names = list(valid_states_res.scalars().all())
    hint = (
        f"Valid states: {', '.join(valid_state_names)}"
        if valid_state_names
        else "No states configured in project"
    )
    raise ProblemException(
        code="INVALID_TRANSITION",
        status=422,
        title="Invalid Transition",
        detail=f"Target state '{state_ref}' not found in project. {hint}",
        extra={"hint": hint, "valid_states": valid_state_names},
    )


async def _get_enabled_transition_hook_kinds(
    session: AsyncSession,
    project_id: uuid.UUID,
    from_state_id: uuid.UUID,
    to_state_id: uuid.UUID,
) -> list[str]:
    """Return hook_kind values for enabled workflow hooks matching this transition."""
    hooks_res = await session.execute(
        select(WorkflowTransitionHook.hook_kind).where(
            WorkflowTransitionHook.project_id == project_id,
            WorkflowTransitionHook.to_state_id == to_state_id,
            WorkflowTransitionHook.is_enabled.is_(True),
            or_(
                WorkflowTransitionHook.from_state_id == from_state_id,
                WorkflowTransitionHook.from_state_id.is_(None),
            ),
        )
    )
    return list(hooks_res.scalars().all())


async def _refresh_pending_gate_snapshot(
    session: AsyncSession,
    issue: Issue,
    gate_hold: GateHoldResult | None,
) -> None:
    """Recompute composite TOCTOU snapshot after dispatch-transaction comment creation."""
    if gate_hold is None:
        return
    from kanban.workflows.engine import compute_issue_toctou_snapshot_digest  # noqa: PLC0415

    exec_row = await session.get(WorkflowTransitionExecution, gate_hold.execution_id)
    if exec_row is not None and exec_row.status == "pending_async":
        exec_row.issue_body_sha256_snapshot = await compute_issue_toctou_snapshot_digest(
            session, issue
        )


async def _execute_hooks_or_gate(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    issue: Issue,
    from_state: WorkflowState,
    target_state: WorkflowState,
    *,
    has_hooks: bool,
    engine_if_match: str | None = None,
    is_complete_work: bool = False,
    verification_proof: dict[str, Any] | None = None,
    reset_rework_on_human: bool = False,
) -> GateHoldResult | None:
    """Route transition through TransitionEngine when DB hooks exist, else WorkflowGateHook."""
    gate_hold: GateHoldResult | None = None
    if has_hooks:
        from kanban.workflows.engine import TransitionEngine  # noqa: PLC0415

        engine = TransitionEngine(session)
        outcome = await engine.execute_transition(
            issue_key=str(issue.id),
            to_state=target_state.id,
            actor=caller,
            if_match=engine_if_match,
            is_complete_work=is_complete_work,
            verification_proof=verification_proof,
        )
        if outcome.status_code == _HTTP_ACCEPTED or outcome.status == "pending_agent_gate":
            active_ag = (
                outcome.field_updates.get("active_agent", "") if outcome.field_updates else ""
            )
            gate_hold = GateHoldResult(
                execution_id=outcome.execution_id
                or (uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4()),
                active_agent=active_ag,
                from_state=from_state.name,
                to_state=target_state.name,
            )
            issue.pending_transition_exec_id = gate_hold.execution_id
        return gate_hold

    hook = get_workflow_gate_hook()
    gate_hold = await hook.evaluate_transition(
        session,
        caller,
        issue,
        from_state,
        target_state,
        verification_proof=verification_proof,
    )
    if gate_hold is not None:
        issue.pending_transition_exec_id = gate_hold.execution_id
    elif issue.state_id != target_state.id:
        await session.execute(text("SELECT set_config('app.transition_exec_id', 'bypass', true)"))
        old_id = issue.state_id
        issue.state_id = target_state.id
        if reset_rework_on_human and not caller.is_agent_or_mcp_caller:
            issue.rework_rejection_streak = 0
            issue.rework_tripped_at = None
        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            object_id=issue.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.ISSUE_STATE_CHANGED,
            payload={
                "from_state_id": str(old_id),
                "to_state_id": str(target_state.id),
                "from_state": from_state.name,
                "to_state": target_state.name,
            },
        )
    return gate_hold


async def begin_work(  # noqa: C901, PLR0912, PLR0913, PLR0915, PLR0917
    session: AsyncSession,
    caller: PrincipalContext,
    issue_ref: str,
    plan_markdown: str | None = None,
    if_match: str | None = None,
    ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS,
    fencing_token: int | None = None,
    *,
    use_workpad: bool = True,
) -> tuple[Issue, WorkflowState, WorkflowState, str, GateHoldResult | None, IssueLease]:
    """Execute atomic begin_work operation on an issue in a single transaction."""
    issue = await resolve_issue_ref(session, caller, issue_ref)
    stmt_lock = select(Issue).where(Issue.id == issue.id).with_for_update()
    locked_issue = (await session.execute(stmt_lock)).scalar_one_or_none()
    if locked_issue is not None:
        issue = locked_issue

    await require_capability(
        session,
        caller,
        issue.id,
        Capability.EDIT | Capability.TRANSITION,
    )

    await _check_if_match_etag(issue, if_match, session=session, caller=caller)

    if fencing_token is not None and fencing_token < issue.fencing_token:
        raise ProblemException(
            code="FENCING_TOKEN_STALE",
            status=409,
            title="Fencing Token Stale",
            detail=(
                f"Supplied fencing_token {fencing_token} is older than current issue "
                f"fencing_token {issue.fencing_token}"
            ),
        )

    lease = await acquire_or_renew_issue_lease(session, caller, issue, ttl_seconds=ttl_seconds)

    if issue.pending_transition_exec_id is not None:
        raise ProblemException(
            code="TRANSITION_HELD",
            status=409,
            title="Transition Held",
            detail="Issue transition is currently held by an active gate hook",
        )

    if issue.rework_tripped_at is not None and caller.is_agent_or_mcp_caller:
        raise ProblemException(
            code="REWORK_LOOP_LIMIT_EXCEEDED",
            status=409,
            title="Rework Loop Limit Exceeded",
            detail="Issue rework circuit breaker is tripped. Human intervention required.",
        )

    # Validate optional plan_markdown (lone surrogates and byte bounds)
    has_plan = False
    normalized_plan = ""
    if plan_markdown is not None:
        for idx, ch in enumerate(plan_markdown):
            cp = ord(ch)
            if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
                raise ProblemException(
                    code="VALIDATION_FAILED",
                    status=422,
                    title="Validation Failed",
                    detail=f"plan_markdown contains invalid UTF-16 lone surrogate at offset {idx}",
                )
        encoded_plan = plan_markdown.encode("utf-8")
        if len(encoded_plan) > MAX_BODY_BYTES:
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Validation Failed",
                detail="plan_markdown length must be <= 65536 bytes",
            )
        if plan_markdown.strip():
            has_plan = True
            normalized_plan = normalize_to_markdown(plan_markdown)

    # 1. Assign caller principal if not already assigned
    assigned_row = (
        await session.execute(
            select(IssueAssignee.id).where(
                IssueAssignee.issue_id == issue.id,
                IssueAssignee.principal_id == caller.principal_id,
            )
        )
    ).scalar_one_or_none()

    if assigned_row is None:
        await session.execute(
            text(
                "INSERT INTO issue_assignees (workspace_id, issue_id, principal_id) "
                "VALUES (:ws, :iss, :p)"
            ),
            {"ws": caller.workspace_id, "iss": issue.id, "p": caller.principal_id},
        )
        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            object_id=issue.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.ASSIGNEE_ADDED,
            payload={"kind": "principal", "principal_id": str(caller.principal_id)},
        )

    # 2. Attach project's single active cycle if issue currently has none
    if issue.cycle_id is None:
        active_cycle = (
            (
                await session.execute(
                    select(Cycle).where(
                        Cycle.project_id == issue.project_id,
                        Cycle.status == "active",
                    )
                )
            )
            .scalars()
            .first()
        )
        if active_cycle is not None:
            issue.cycle_id = active_cycle.id
            await record_activity(
                session,
                workspace_id=caller.workspace_id,
                object_id=issue.id,
                actor_principal_id=caller.principal_id,
                event_type=ActivityEventType.ISSUE_CYCLE_CHANGED,
                payload={"cycle_id": str(active_cycle.id)},
            )

    # 3. Locate lowest sort_order state with group = 'started'
    stmt_state = (
        select(WorkflowState)
        .where(
            WorkflowState.project_id == issue.project_id,
            WorkflowState.state_group == "started",
        )
        .order_by(WorkflowState.sort_order.asc(), WorkflowState.id.asc())
    )
    started_state = _pick_started_state(list((await session.execute(stmt_state)).scalars().all()))
    if started_state is None:
        raise ProblemException(
            code="NO_STARTED_STATE",
            status=409,
            title="No Started State",
            detail="Project has no workflow state configured in the 'started' group",
        )

    from_state = await session.get(WorkflowState, issue.state_id)
    if from_state is None:
        raise ProblemException(
            code="INVALID_TRANSITION",
            status=422,
            title="Invalid Transition",
            detail="Current issue state could not be resolved",
        )

    # Evaluate DB hooks via TransitionEngine when transitioning into started_state;
    # else use WorkflowGateHook (for hookless projects or same-state plan updates).
    has_hooks = False
    if issue.state_id != started_state.id:
        hook_kinds = await _get_enabled_transition_hook_kinds(
            session, issue.project_id, from_state.id, started_state.id
        )
        has_hooks = bool(hook_kinds)

    gate_hold = await _execute_hooks_or_gate(
        session,
        caller,
        issue,
        from_state,
        started_state,
        has_hooks=has_hooks,
        engine_if_match=None,
    )

    proj = await session.get(Project, issue.project_id)
    p_ident = proj.identifier if proj else "ISSUE"

    if has_plan and use_workpad:
        await put_issue_workpad(session, caller, issue_ref, normalized_plan)
        comment_ref = f"{p_ident}-{issue.sequence_id}#workpad"
    elif has_plan:
        # 4. Post plan_markdown as an issue comment
        comment = IssueComment(
            workspace_id=caller.workspace_id,
            issue_id=issue.id,
            author_id=caller.principal_id,
            body_markdown=normalized_plan,
        )
        session.add(comment)
        await session.flush()
        await session.refresh(comment)
        await _refresh_pending_gate_snapshot(session, issue, gate_hold)

        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            object_id=issue.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.COMMENT_CREATED,
            payload={
                "comment_id": str(comment.id),
                "body_sha256": comment.body_sha256.hex() if comment.body_sha256 else "",
            },
        )
        comment_ref = f"{p_ident}-{issue.sequence_id}#c-{str(comment.id)[:8]}"
    else:
        comment_ref = ""

    await session.flush()
    await session.refresh(issue)
    return issue, from_state, started_state, comment_ref, gate_hold, lease


async def transition_ticket(  # noqa: PLR0913, PLR0917
    session: AsyncSession,
    caller: PrincipalContext,
    issue_ref: str,
    to_state_ref: str,
    comment_markdown: str | None = None,
    verification_proof: dict[str, Any] | None = None,
    if_match: str | None = None,
    fencing_token: int | None = None,
    lease_action: str | None = None,
) -> tuple[Issue, WorkflowState, WorkflowState, GateHoldResult | None]:
    """Execute intermediate state transition on an issue."""
    issue = await resolve_issue_ref(session, caller, issue_ref)
    await require_capability(session, caller, issue.id, Capability.TRANSITION)

    await validate_caller_lease_and_fencing(session, caller, issue, fencing_token=fencing_token)

    if lease_action in ("renew", "heartbeat"):
        await heartbeat_issue_lease(session, caller, str(issue.id), fencing_token=fencing_token)
    elif lease_action == "release":
        await release_issue_lease(session, caller, str(issue.id), fencing_token=fencing_token)

    await _check_if_match_etag(issue, if_match, session=session, caller=caller)

    if issue.pending_transition_exec_id is not None:
        raise ProblemException(
            code="TRANSITION_HELD",
            status=409,
            title="Transition Held",
            detail="Issue transition is currently held by an active gate hook",
        )

    if issue.rework_tripped_at is not None and caller.is_agent_or_mcp_caller:
        raise ProblemException(
            code="REWORK_LOOP_LIMIT_EXCEEDED",
            status=409,
            title="Rework Loop Limit Exceeded",
            detail="Issue rework circuit breaker is tripped. Human intervention required.",
        )

    target_state = await _resolve_state_by_ref(session, issue.project_id, to_state_ref)

    if target_state.state_group == "completed":
        raise ProblemException(
            code="USE_COMPLETE_WORK",
            status=422,
            title="Use Complete Work",
            detail=(
                f"Cannot transition to terminal state '{target_state.name}' using "
                "transition_ticket. Use complete_work with verification proof."
            ),
        )

    from_state = await session.get(WorkflowState, issue.state_id)
    if from_state is None:
        raise ProblemException(
            code="INVALID_TRANSITION",
            status=422,
            title="Invalid Transition",
            detail="Current issue state could not be resolved",
        )

    if comment_markdown and len(comment_markdown.encode("utf-8")) > MAX_BODY_BYTES:
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=422,
            title="Validation Failed",
            detail="comment_markdown length must be <= 65536 bytes",
        )

    hook_kinds = await _get_enabled_transition_hook_kinds(
        session, issue.project_id, from_state.id, target_state.id
    )
    has_hooks = bool(hook_kinds)

    gate_hold = await _execute_hooks_or_gate(
        session,
        caller,
        issue,
        from_state,
        target_state,
        has_hooks=has_hooks,
        engine_if_match=if_match,
        verification_proof=verification_proof,
        reset_rework_on_human=True,
    )

    if comment_markdown:
        encoded = comment_markdown.encode("utf-8")
        if len(encoded) > MAX_BODY_BYTES:
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Validation Failed",
                detail="comment_markdown length must be <= 65536 bytes",
            )
        normalized_comment = normalize_to_markdown(comment_markdown)
        c = IssueComment(
            workspace_id=caller.workspace_id,
            issue_id=issue.id,
            author_id=caller.principal_id,
            body_markdown=normalized_comment,
        )
        session.add(c)
        await session.flush()
        await _refresh_pending_gate_snapshot(session, issue, gate_hold)
        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            object_id=issue.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.COMMENT_CREATED,
            payload={
                "comment_id": str(c.id),
                "body_sha256": c.body_sha256.hex() if c.body_sha256 else "",
            },
        )

    await session.flush()
    await session.refresh(issue)
    return issue, from_state, target_state, gate_hold


async def _collect_open_blockers(
    session: AsyncSession,
    caller: PrincipalContext,
    issue: Issue,
) -> list[str]:
    """Inspect recursive child issues and incoming BLOCKS / outgoing BLOCKED_BY links."""
    visible_keys: list[str] = []
    redacted_count = 0
    seen_ids: set[uuid.UUID] = set()

    # 1. Recursive child issues filtering deleted_at IS NULL
    stmt_children = text(
        "WITH RECURSIVE descendants AS ("
        "    SELECT i.id, i.project_id, i.state_id, i.sequence_id "
        "    FROM issues i "
        "    JOIN objects o ON o.id = i.id "
        "    WHERE i.parent_issue_id = :iid AND o.deleted_at IS NULL "
        "    UNION ALL "
        "    SELECT i.id, i.project_id, i.state_id, i.sequence_id "
        "    FROM issues i "
        "    JOIN descendants d ON i.parent_issue_id = d.id "
        "    JOIN objects o ON o.id = i.id "
        "    WHERE o.deleted_at IS NULL "
        ") "
        "SELECT d.id, d.project_id, d.sequence_id, p.identifier "
        "FROM descendants d "
        "JOIN projects p ON p.id = d.project_id "
        "JOIN workflow_states ws ON ws.id = d.state_id "
        "WHERE ws.state_group NOT IN ('completed', 'cancelled')"
    )
    child_rows = (await session.execute(stmt_children, {"iid": issue.id})).all()
    for row in child_rows:
        b_id, _, b_seq, b_pident = row[0], row[1], row[2], row[3]
        if b_id in seen_ids:
            continue
        seen_ids.add(b_id)
        caps = await evaluate_capabilities(session, caller, b_id)
        if Capability.VIEW in caps:
            visible_keys.append(f"{b_pident}-{b_seq}")
        else:
            redacted_count += 1

    # 2. Inbound BLOCKS and outgoing BLOCKED_BY links
    stmt_links = text(
        "SELECT blocker_id FROM ("
        "  SELECT ol.source_id AS blocker_id "
        "  FROM object_links ol "
        "  WHERE ol.target_id = :iid "
        "    AND ol.link_type = 'BLOCKS' "
        "    AND ol.link_state = 'ACTIVE' "
        "  UNION "
        "  SELECT ol.target_id AS blocker_id "
        "  FROM object_links ol "
        "  WHERE ol.source_id = :iid "
        "    AND ol.link_type = 'BLOCKED_BY' "
        "    AND ol.link_state = 'ACTIVE' "
        ") blockers"
    )
    link_rows = (await session.execute(stmt_links, {"iid": issue.id})).all()
    for row in link_rows:
        src_id = row[0]
        if src_id in seen_ids:
            continue
        seen_ids.add(src_id)

        caps = await evaluate_capabilities(session, caller, src_id)
        if Capability.VIEW not in caps:
            redacted_count += 1
            continue

        # For readable blocker, check whether its state is non-terminal
        src_state_stmt = text(
            "SELECT p.identifier, src.sequence_id, ws.state_group "
            "FROM issues src "
            "JOIN objects o ON o.id = src.id "
            "JOIN projects p ON p.id = src.project_id "
            "JOIN workflow_states ws ON ws.id = src.state_id "
            "WHERE src.id = :sid AND o.deleted_at IS NULL"
        )
        src_state_row = (await session.execute(src_state_stmt, {"sid": src_id})).first()
        if src_state_row is not None:
            p_ident, seq, state_grp = src_state_row[0], src_state_row[1], src_state_row[2]
            if state_grp not in ("completed", "cancelled"):
                visible_keys.append(f"{p_ident}-{seq}")

    result_keys = visible_keys[:20]
    if redacted_count > 0:
        plural = "blocker" if redacted_count == 1 else "blockers"
        result_keys.append(f"redacted: {redacted_count} hidden {plural}")

    return result_keys


async def complete_work(  # noqa: C901, PLR0912, PLR0913, PLR0915, PLR0917
    session: AsyncSession,
    caller: PrincipalContext,
    issue_ref: str,
    summary_markdown: str,
    verification_proof: dict[str, Any] | None = None,
    to_state_ref: str | None = None,
    if_match: str | None = None,
    fencing_token: int | None = None,
    lease_action: str | None = None,
) -> tuple[Issue, WorkflowState, WorkflowState, dict[str, Any], str, GateHoldResult | None]:
    """Execute complete_work workflow: blocker audit, QA gate verification, and transition."""
    del lease_action  # auto-released on completion
    issue = await resolve_issue_ref(session, caller, issue_ref)
    await require_capability(session, caller, issue.id, Capability.TRANSITION)

    await validate_caller_lease_and_fencing(session, caller, issue, fencing_token=fencing_token)

    await _check_if_match_etag(issue, if_match, session=session, caller=caller)

    if issue.pending_transition_exec_id is not None:
        raise ProblemException(
            code="TRANSITION_HELD",
            status=409,
            title="Transition Held",
            detail="Issue transition is currently held by an active gate hook",
        )

    if issue.rework_tripped_at is not None and caller.is_agent_or_mcp_caller:
        raise ProblemException(
            code="REWORK_LOOP_LIMIT_EXCEEDED",
            status=409,
            title="Rework Loop Limit Exceeded",
            detail="Issue rework circuit breaker is tripped. Human intervention required.",
        )

    # 1. Check open child blockers and inbound BLOCKS links
    blockers = await _collect_open_blockers(session, caller, issue)
    if blockers:
        raise ProblemException(
            code="OPEN_CHILD_BLOCKERS",
            status=409,
            title="Open Child Blockers",
            detail=f"Issue has open blockers: {', '.join(blockers)}",
            extra={"blockers": blockers},
        )

    # 2. Validate summary_markdown (lone surrogates and byte bounds)
    if not summary_markdown or not summary_markdown.strip():
        summary_markdown = DEFAULT_COMPLETION_SUMMARY
    for idx, ch in enumerate(summary_markdown):
        cp = ord(ch)
        if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Validation Failed",
                detail=f"summary_markdown contains invalid UTF-16 lone surrogate at offset {idx}",
            )
    encoded_summary = summary_markdown.encode("utf-8")
    if len(encoded_summary) > MAX_BODY_BYTES:
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=422,
            title="Validation Failed",
            detail="summary_markdown length must be between 1 and 65536 bytes",
        )

    # Resolve target completed state and active hooks before proof gate checks
    if to_state_ref:
        target_state = await _resolve_state_by_ref(session, issue.project_id, to_state_ref)
        if target_state.state_group != "completed":
            valid_comp_res = await session.execute(
                select(WorkflowState.name)
                .where(
                    WorkflowState.project_id == issue.project_id,
                    WorkflowState.state_group == "completed",
                )
                .order_by(WorkflowState.sort_order.asc(), WorkflowState.id.asc())
            )
            valid_comp_names = list(valid_comp_res.scalars().all())
            hint = (
                f"Valid completed states: {', '.join(valid_comp_names)}"
                if valid_comp_names
                else "No completed states configured in project"
            )
            raise ProblemException(
                code="INVALID_TRANSITION",
                status=422,
                title="Invalid Transition",
                detail=(
                    f"Target state '{target_state.name}' is not in the 'completed' group. {hint}"
                ),
                extra={"hint": hint, "valid_states": valid_comp_names},
            )
    else:
        stmt_comp = (
            select(WorkflowState)
            .where(
                WorkflowState.project_id == issue.project_id,
                WorkflowState.state_group == "completed",
            )
            .order_by(WorkflowState.sort_order.asc(), WorkflowState.id.asc())
        )
        comp_state = (await session.execute(stmt_comp)).scalars().first()
        if comp_state is None:
            valid_res = await session.execute(
                select(WorkflowState.name)
                .where(WorkflowState.project_id == issue.project_id)
                .order_by(WorkflowState.sort_order.asc(), WorkflowState.id.asc())
            )
            valid_names = list(valid_res.scalars().all())
            hint = (
                f"Valid states: {', '.join(valid_names)}"
                if valid_names
                else "No states configured in project"
            )
            raise ProblemException(
                code="INVALID_TRANSITION",
                status=422,
                title="Invalid Transition",
                detail=(
                    f"Project has no workflow state configured in the 'completed' group. {hint}"
                ),
                extra={"hint": hint, "valid_states": valid_names},
            )
        target_state = comp_state

    from_state = await session.get(WorkflowState, issue.state_id)
    if from_state is None:
        raise ProblemException(
            code="INVALID_TRANSITION",
            status=422,
            title="Invalid Transition",
            detail="Current issue state could not be resolved",
        )

    hook_kinds = await _get_enabled_transition_hook_kinds(
        session, issue.project_id, from_state.id, target_state.id
    )
    has_hooks = bool(hook_kinds)
    has_agent_interceptor = "agent_interceptor" in hook_kinds

    if verification_proof is None:
        if not has_agent_interceptor:
            raise ProblemException(
                code="QA_VERDICT_NOT_READY",
                status=422,
                title="QA Verdict Not Ready",
                detail=(
                    "verification_proof.reality_checker is required with READY verdict and "
                    "grade A, A- or A+ when no active agent_interceptor hook is attached"
                ),
            )
    else:
        proj = await session.get(Project, issue.project_id)
        issue_key = f"{proj.identifier}-{issue.sequence_id}" if proj else str(issue.id)
        try:
            verification_proof = hydrate_verification_proof(verification_proof, issue_key)
            parsed_proof = VerificationProof.model_validate(verification_proof)
            validate_proof_ticket_key(parsed_proof, issue_key)
        except (ValueError, TypeError, ValidationError) as exc:
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Validation Failed",
                detail=str(exc),
            ) from exc

        if parsed_proof.reality_checker is not None:
            if (
                parsed_proof.reality_checker.verdict != "READY"
                or parsed_proof.reality_checker.grade not in _PASSING_GRADES
            ):
                raise ProblemException(
                    code="QA_VERDICT_NOT_READY",
                    status=422,
                    title="QA Verdict Not Ready",
                    detail=(
                        "Reality-Checker verdict must be READY with grade A, A- or A+ "
                        f"(got {parsed_proof.reality_checker.verdict} / "
                        f"{parsed_proof.reality_checker.grade})"
                    ),
                )

            try:
                validate_reality_checker_report(summary_markdown, require_ready=True)
            except ValueError as exc:
                raise ProblemException(
                    code="INVALID_REALITY_CHECKER_REPORT",
                    status=422,
                    title="Invalid Reality-Checker Report",
                    detail=str(exc),
                ) from exc
        elif not has_agent_interceptor:
            raise ProblemException(
                code="QA_VERDICT_NOT_READY",
                status=422,
                title="QA Verdict Not Ready",
                detail=(
                    "verification_proof.reality_checker is required with READY verdict and "
                    "grade A, A- or A+ when no active agent_interceptor hook is attached"
                ),
            )

    # 3-4. Post summary comment + COMMENT_CREATED BEFORE gate evaluation inside a savepoint
    # so COMMENT_CREATED gets chain_seq = N and GATE_PENDING gets chain_seq = N + 1,
    # while sync/deterministic hook failures roll back the comment & activity atomically.
    comment_content = render_proof_table(summary_markdown, verification_proof)
    try:
        normalized_content = scrub_text(normalize_to_markdown(comment_content))
    except ContentNormalizeError as exc:
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=422,
            title="Validation Failed",
            detail=str(exc),
        ) from exc

    # Preserve circuit-breaker streak/tripped state updated by TransitionEngine on sync
    # rejections even when the enclosing savepoint rolls back comment + COMMENT_CREATED.
    pre_rework_state = (int(issue.rework_rejection_streak or 0), issue.rework_tripped_at)
    post_rework_state: tuple[int, datetime | None] | None = None
    try:
        async with session.begin_nested():
            comment = IssueComment(
                workspace_id=caller.workspace_id,
                issue_id=issue.id,
                author_id=caller.principal_id,
                body_markdown=normalized_content,
            )
            session.add(comment)
            await session.flush()
            await record_activity(
                session,
                workspace_id=caller.workspace_id,
                object_id=issue.id,
                actor_principal_id=caller.principal_id,
                event_type=ActivityEventType.COMMENT_CREATED,
                payload={
                    "comment_id": str(comment.id),
                    "body_sha256": comment.body_sha256.hex() if comment.body_sha256 else "",
                },
            )

            try:
                gate_hold = await _execute_hooks_or_gate(
                    session,
                    caller,
                    issue,
                    from_state,
                    target_state,
                    has_hooks=has_hooks,
                    engine_if_match=if_match,
                    is_complete_work=True,
                    verification_proof=verification_proof,
                )
            except ProblemException:
                post_rework_state = (
                    int(issue.rework_rejection_streak or 0),
                    issue.rework_tripped_at,
                )
                raise
    except ProblemException:
        if post_rework_state is not None and post_rework_state != pre_rework_state:
            issue.rework_rejection_streak, issue.rework_tripped_at = post_rework_state
            await session.flush()
        raise
    await _refresh_pending_gate_snapshot(session, issue, gate_hold)

    # 5. Record WORK_COMPLETED immediately when ungated; defer onto verdict_json when held
    if gate_hold is None:
        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            object_id=issue.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.WORK_COMPLETED,
            payload=verification_proof or {},
        )
        # Auto-release active caller lease upon completion
        await release_issue_lease(session, caller, str(issue.id), fencing_token=fencing_token)
    else:
        exec_row = await session.get(WorkflowTransitionExecution, gate_hold.execution_id)
        if exec_row is not None:
            cur_verdict = dict(exec_row.verdict_json or {})
            cur_verdict["pending_complete_work"] = True
            cur_verdict["verification_proof"] = verification_proof or {}
            exec_row.verdict_json = cur_verdict

    proj = await session.get(Project, issue.project_id)
    p_ident = proj.identifier if proj else "ISSUE"
    comment_ref = f"{p_ident}-{issue.sequence_id}#c-{str(comment.id)[:8]}"

    await session.flush()
    await session.refresh(issue)
    return issue, from_state, target_state, verification_proof or {}, comment_ref, gate_hold
