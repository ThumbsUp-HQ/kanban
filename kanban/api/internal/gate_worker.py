# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Internal HTTP gate-worker dispatch API for network-isolated agent-runtime (KAN-611).

All routes are mounted under /api/v1/internal/gate-worker/* with include_in_schema=False,
blocked externally at Caddy (@internal_routes -> 404), and protected by role-bound
HKDF-HMAC authentication (principal in {"agent-runtime", "kanban-api"}, CRYP-01).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, text

from database.models.activity import ActivityRecord
from database.models.agent_definition import AgentDefinition
from database.models.ai import AIProviderConfig
from database.models.issues import Issue, IssueComment
from database.models.principals import Principal
from database.models.projects import Project, WorkflowState
from database.models.repo_binding import ProjectRepoBinding
from database.models.workflow import (
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from database.session import RLSContext, RLSSessionFactory
from kanban.repos.mirror import resolve_mirror_base_dir
from kanban.security.service_auth import verify_internal_service_auth
from kanban.workflows.async_gate import GateCoordinator
from kanban.workflows.gate_types import (
    GateDecision,
    LinkSpec,
    resolve_effective_gate_timeout_ms,
)

logger = logging.getLogger(__name__)

MAX_GATE_COMMENTS = 200
_REALITY_CHECKER_SLUGS = frozenset(
    {
        "reality-checker",
        "agency-reality-checker",
        "agency-reality-checker-done-gate",
    }
)

router = APIRouter(
    prefix="/internal/gate-worker",
    tags=["internal-gate-worker"],
    include_in_schema=False,
)


async def verify_gate_worker_internal_auth(request: Request) -> str:
    """Enforce role-bound internal HMAC auth for agent-runtime or kanban-api."""
    body_bytes = await request.body()
    return verify_internal_service_auth(
        request,
        allowed_principals=("agent-runtime", "kanban-api"),
        body_bytes=body_bytes,
    )


class ClaimInvocationsRequest(BaseModel):
    """Request to claim pending agent transition gate invocations."""

    model_config = ConfigDict(extra="ignore")

    worker_id: str = Field(min_length=1, max_length=128)
    lease_ttl_s: float = Field(default=60.0, ge=5.0, le=600.0)
    limit: int = Field(default=50, ge=1, le=100)
    workspace_id: uuid.UUID | None = None
    admin_principal_id: uuid.UUID | None = None


class ExpiredInvocationPayload(BaseModel):
    """Expired invocation metadata returned for timeout reporting."""

    model_config = ConfigDict(extra="ignore")

    invocation_id: str
    execution_id: str
    hook_id: str
    workspace_id: str
    admin_principal_id: str


class DispatchInvocationPayload(BaseModel):
    """Claimed active gate invocation with hydrated entities for remote execution."""

    model_config = ConfigDict(extra="ignore")

    invocation_id: str
    execution_id: str
    hook_id: str
    workspace_id: str
    admin_principal_id: str
    agent_principal_id: str = ""
    agent_definition_id: str = ""
    deadline_at: str | None = None
    timeout_ms: int = 60_000
    execution: dict[str, Any] = Field(default_factory=dict)
    issue: dict[str, Any] = Field(default_factory=dict)
    agent_def: dict[str, Any] = Field(default_factory=dict)
    repo_context: dict[str, Any] | None = None
    mcp_urls: dict[str, Any] | None = None


class ClaimInvocationsResponse(BaseModel):
    """Claimed pending and expired gate invocations."""

    model_config = ConfigDict(extra="ignore")

    expired: list[ExpiredInvocationPayload] = Field(default_factory=list)
    dispatches: list[DispatchInvocationPayload] = Field(default_factory=list)


class HeartbeatRequest(BaseModel):
    """Lease renewal request for a claimed gate invocation."""

    model_config = ConfigDict(extra="ignore")

    invocation_id: uuid.UUID
    worker_id: str = Field(min_length=1, max_length=128)
    workspace_id: uuid.UUID
    admin_principal_id: uuid.UUID
    new_expiry: str


class LinkSpecPayload(BaseModel):
    """Serialized object link specification proposed by a gate verdict."""

    model_config = ConfigDict(extra="ignore")

    link_type: Literal["RELATES_TO", "BLOCKS", "BLOCKED_BY", "VERIFIED_BY_DOC"]
    target: str


class GateDecisionPayload(BaseModel):
    """Serialized GateDecision returned by agent-runtime."""

    model_config = ConfigDict(extra="ignore")

    decision: Literal["approve", "reject"]
    reason_markdown: str
    field_updates: dict[str, Any] = Field(default_factory=dict)
    add_labels: list[str] = Field(default_factory=list)
    add_links: list[LinkSpecPayload] = Field(default_factory=list)
    cited_files: list[str] = Field(default_factory=list)
    verdict_sha256_hex: str = ""
    latency_ms: int = 0
    grade: str | None = None


class RecordDecisionRequest(BaseModel):
    """Request to persist a validated gate decision."""

    model_config = ConfigDict(extra="ignore")

    execution_id: uuid.UUID
    hook_id: uuid.UUID
    workspace_id: uuid.UUID
    admin_principal_id: uuid.UUID
    decision: GateDecisionPayload


class RecordFailureRequest(BaseModel):
    """Request to persist a gate failure or timeout."""

    model_config = ConfigDict(extra="ignore")

    execution_id: uuid.UUID
    hook_id: uuid.UUID
    workspace_id: uuid.UUID
    admin_principal_id: uuid.UUID
    code: str = Field(min_length=1, max_length=128)
    invocation_id: uuid.UUID | None = None
    detail: str | None = None


class RecordTranscriptRequest(BaseModel):
    """Request to persist a scrubbed gate transcript."""

    model_config = ConfigDict(extra="ignore")

    execution_id: uuid.UUID
    hook_id: uuid.UUID | None = None
    workspace_id: uuid.UUID
    admin_principal_id: uuid.UUID
    transcript_fields: dict[str, Any] = Field(default_factory=dict)


class InternalAckResponse(BaseModel):
    """Simple acknowledgment response for internal gate-worker writes."""

    model_config = ConfigDict(extra="ignore")

    status: str = "ok"


def _get_session_factory(request: Request) -> RLSSessionFactory | None:
    sf = getattr(request.app.state, "session_factory", None)
    return sf if isinstance(sf, RLSSessionFactory) else None


async def _resolve_workspace_and_admin(
    sf: RLSSessionFactory,
    workspace_id: uuid.UUID | None,
    admin_principal_id: uuid.UUID | None,
) -> tuple[uuid.UUID, uuid.UUID]:
    ws_id = workspace_id
    admin_pid = admin_principal_id
    if ws_id is None or admin_pid is None:
        engine = getattr(sf, "engine", None) or getattr(sf, "_engine", None)
        if engine is not None:
            with contextlib.suppress(Exception):
                async with engine.connect() as conn:
                    if ws_id is None:
                        res = await conn.execute(text("SELECT get_default_workspace_id()"))
                        ws_id = res.scalar()
                    if admin_pid is None:
                        res = await conn.execute(
                            text("SELECT principal_id FROM kb_auth.local_get_credential('admin')")
                        )
                        row = res.first()
                        if row is not None:
                            admin_pid = row[0]
    return ws_id or uuid.UUID(int=0), admin_pid or uuid.UUID(int=0)


async def _load_comments_plain(session: Any, issue_id: uuid.UUID) -> list[dict[str, Any]]:  # noqa: ANN401
    rows = (
        (
            await session.execute(
                select(IssueComment)
                .where(
                    IssueComment.issue_id == issue_id,
                    IssueComment.deleted_at.is_(None),
                    IssueComment.author_id.not_in(
                        select(AgentDefinition.principal_id).where(
                            AgentDefinition.workspace_id == IssueComment.workspace_id,
                            AgentDefinition.principal_id.is_not(None),
                        )
                    ),
                    IssueComment.author_id.not_in(
                        select(Principal.id).where(
                            Principal.workspace_id == IssueComment.workspace_id,
                            Principal.principal_type.in_(("AGENT", "SERVICE_PRINCIPAL")),
                        )
                    ),
                )
                .order_by(IssueComment.created_at.asc())
                .limit(MAX_GATE_COMMENTS)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "body": c.body_markdown,
            "author": str(c.author_id),
            "provenance_tier": c.provenance_tier,
        }
        for c in rows
    ]


async def _load_latest_proof_plain(
    session: Any,  # noqa: ANN401
    issue_id: uuid.UUID,
) -> dict[str, Any] | None:
    act_proof: dict[str, Any] | None = None
    try:
        row = (
            await session.execute(
                select(ActivityRecord)
                .where(
                    ActivityRecord.object_id == issue_id,
                    ActivityRecord.event_type == "WORK_COMPLETED",
                )
                .order_by(ActivityRecord.recorded_at.desc(), ActivityRecord.chain_seq.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if row is not None:
            payload = getattr(row, "payload", None)
            if isinstance(payload, dict) and any(
                k in payload for k in ("artifacts", "reality_checker", "qa_dir")
            ):
                act_proof = dict(payload)
    except Exception:  # noqa: BLE001
        act_proof = None

    try:
        pending_exec = (
            await session.execute(
                select(WorkflowTransitionExecution)
                .where(
                    WorkflowTransitionExecution.issue_id == issue_id,
                    WorkflowTransitionExecution.status == "pending_async",
                )
                .order_by(WorkflowTransitionExecution.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if pending_exec is not None and (
            isinstance(pending_exec, WorkflowTransitionExecution)
            or hasattr(pending_exec, "verdict_json")
        ):
            verdict = getattr(pending_exec, "verdict_json", None)
            if isinstance(verdict, dict) and verdict.get("pending_complete_work"):
                vp = verdict.get("verification_proof")
                if isinstance(vp, dict) and any(
                    k in vp for k in ("artifacts", "reality_checker", "qa_dir")
                ):
                    return dict(vp)
                return None
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not check pending_complete_work proof for issue %s: %s", issue_id, exc)

    return act_proof


@router.post(
    "/claim",
    response_model=ClaimInvocationsResponse,
    include_in_schema=False,
    dependencies=[Depends(verify_gate_worker_internal_auth)],
)
async def claim_gate_invocations(  # noqa: C901, PLR0912, PLR0915
    request: Request,
    body: ClaimInvocationsRequest,
) -> ClaimInvocationsResponse:
    """Claim pending agent transition gate invocations and hydrate dispatch payloads."""
    sf = _get_session_factory(request)
    if sf is None:
        return ClaimInvocationsResponse()

    now = dt.datetime.now(dt.UTC)
    bound_ws, bound_pid = await _resolve_workspace_and_admin(
        sf,
        body.workspace_id,
        body.admin_principal_id,
    )
    admin_ctx = RLSContext(
        principal_id=bound_pid,
        workspace_id=bound_ws,
        token_scopes=("session",),
        aal_level=2,
    )

    expired: list[ExpiredInvocationPayload] = []
    dispatches: list[DispatchInvocationPayload] = []

    async with sf.session(admin_ctx) as session:
        sweep_stmt = (
            select(WorkflowHookInvocation)
            .where(
                WorkflowHookInvocation.status == "running",
                WorkflowHookInvocation.hook_kind == "agent_interceptor",
                or_(
                    WorkflowHookInvocation.claim_expires_at.is_(None),
                    WorkflowHookInvocation.claim_expires_at <= now,
                    WorkflowHookInvocation.claimed_by_worker == body.worker_id,
                ),
            )
            .order_by(WorkflowHookInvocation.started_at)
            .limit(body.limit)
            .with_for_update(skip_locked=True)
        )
        raw_candidates = list((await session.execute(sweep_stmt)).scalars().all())
        for inv in raw_candidates:
            inv.claimed_by_worker = body.worker_id
            inv.claim_expires_at = now + dt.timedelta(seconds=body.lease_ttl_s)
        await session.flush()

        for inv in raw_candidates:
            hook = await session.get(WorkflowTransitionHook, inv.hook_id)
            execution = await session.get(WorkflowTransitionExecution, inv.execution_id)
            project = (
                await session.get(Project, execution.project_id)
                if execution is not None
                else (
                    await session.get(Project, hook.project_id)
                    if hook is not None and hook.project_id is not None
                    else None
                )
            )
            agent_def = (
                await session.get(AgentDefinition, hook.agent_definition_id)
                if hook is not None and hook.agent_definition_id is not None
                else None
            )
            issue = await session.get(Issue, execution.issue_id) if execution is not None else None
            from_state = (
                await session.get(WorkflowState, execution.from_state_id)
                if execution is not None
                else None
            )
            to_state = (
                await session.get(WorkflowState, execution.to_state_id)
                if execution is not None
                else None
            )

            provider_timeout_ms: int | None = None
            provider_meta: dict[str, Any] = {}
            if agent_def is not None and agent_def.provider_kind:
                prov_row = (
                    await session.execute(
                        select(AIProviderConfig)
                        .where(
                            AIProviderConfig.workspace_id == bound_ws,
                            AIProviderConfig.provider_kind == agent_def.provider_kind,
                            AIProviderConfig.is_enabled.is_(True),
                        )
                        .order_by(AIProviderConfig.priority.asc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if prov_row is not None:
                    prov_settings = dict(prov_row.settings_json or {})
                    raw_pt = prov_settings.get("timeout_ms")
                    if raw_pt is not None and int(raw_pt) > 0:
                        provider_timeout_ms = int(raw_pt)
                    provider_meta = {
                        "provider_config_id": str(prov_row.id),
                        "base_url": prov_row.base_url,
                        "residency_tier": prov_row.residency_tier,
                        "model_allowlist": list(prov_row.model_allowlist or []),
                    }

            timeout_ms = resolve_effective_gate_timeout_ms(
                hook_timeout_ms=hook.timeout_ms if hook else None,
                project_default_timeout_ms=project.default_gate_timeout_ms if project else None,
                agent_timeout_ms=agent_def.timeout_ms if agent_def else None,
            )
            if provider_timeout_ms is not None and provider_timeout_ms > 0:
                timeout_ms = min(provider_timeout_ms, timeout_ms)

            out_json = getattr(inv, "output_json", None) or {}
            raw_deadline = getattr(inv, "deadline_at", None) or out_json.get("deadline_at")
            if isinstance(raw_deadline, str):
                try:
                    deadline: dt.datetime | None = dt.datetime.fromisoformat(raw_deadline)
                except ValueError:
                    deadline = None
            else:
                deadline = raw_deadline
            if deadline is None and getattr(inv, "started_at", None) is not None:
                deadline = inv.started_at + dt.timedelta(milliseconds=timeout_ms)

            inv_ws = getattr(inv, "workspace_id", bound_ws)
            if deadline is not None and deadline < now:
                expired.append(
                    ExpiredInvocationPayload(
                        invocation_id=str(inv.id),
                        execution_id=str(inv.execution_id),
                        hook_id=str(inv.hook_id),
                        workspace_id=str(inv_ws),
                        admin_principal_id=str(bound_pid),
                    )
                )
                continue

            to_state_name = (
                to_state.name if to_state is not None and isinstance(to_state.name, str) else "Done"
            )
            to_state_group = (
                to_state.state_group
                if to_state is not None and isinstance(to_state.state_group, str)
                else None
            )
            exec_ws = getattr(execution, "workspace_id", None) if execution else None
            exec_proj = getattr(execution, "project_id", None) if execution else None
            hook_proj = getattr(hook, "project_id", None) if hook else None
            exec_issue = getattr(execution, "issue_id", None) if execution else None
            exec_invoker = getattr(execution, "invoking_principal_id", None) if execution else None
            exec_status = getattr(execution, "status", None) if execution else None
            exec_hop = getattr(execution, "hop_depth", None) if execution else None
            hook_en = getattr(hook, "is_enabled", True) if hook else True
            exec_dict: dict[str, Any] = {
                "id": str(execution.id) if execution else str(inv.execution_id),
                "workspace_id": str(exec_ws) if exec_ws is not None else str(inv_ws),
                "project_id": str(exec_proj) if exec_proj is not None else None,
                "hook_project_id": str(hook_proj) if hook_proj is not None else None,
                "issue_id": str(exec_issue) if exec_issue is not None else None,
                "invoking_principal_id": str(exec_invoker) if exec_invoker is not None else None,
                "execution_status": exec_status if isinstance(exec_status, str) else None,
                "hop_depth": (
                    int(exec_hop)
                    if isinstance(exec_hop, int) and not isinstance(exec_hop, bool)
                    else 0
                ),
                "hook_enabled": bool(hook_en),
                "project_key": project.identifier if project else "KAN",
                "from_state": from_state.name if from_state else "Unknown",
                "to_state": to_state_name,
                "to_state_group": to_state_group,
                "actor": str(execution.invoking_principal_id) if execution else "@system",
                "allowed_mutable_fields": list(
                    hook.allowed_mutable_fields if hook else ("labels", "priority")
                ),
            }
            issue_dict: dict[str, Any] = {
                "key": (
                    f"{project.identifier}-{issue.sequence_id}"
                    if project and issue
                    else str(issue.id if issue else "")
                ),
                "summary": issue.summary if issue else "",
                "description_markdown": issue.description_markdown if issue else "",
            }
            if issue is not None:
                issue_dict["comments"] = await _load_comments_plain(session, issue.id)

            ag_pid = getattr(agent_def, "principal_id", None) if agent_def else None
            ag_ws = getattr(agent_def, "workspace_id", None) if agent_def else None
            ag_proj = getattr(agent_def, "project_id", None) if agent_def else None
            agent_dict: dict[str, Any] = {
                "slug": agent_def.slug if agent_def else "agent",
                "agent_principal_id": str(ag_pid) if ag_pid is not None else None,
                "agent_workspace_id": str(ag_ws) if ag_ws is not None else None,
                "agent_project_id": str(ag_proj) if ag_proj is not None else None,
                "harness_kind": agent_def.harness_kind if agent_def else "in_app_sdk",
                "timeout_ms": timeout_ms,
                "repo_access_mode": agent_def.repo_access_mode if agent_def else "read-only",
                "cli_binary_allowlist_id": (
                    agent_def.cli_binary_allowlist_id if agent_def else None
                ),
                "model": agent_def.model_id if agent_def else None,
                "model_identifier": agent_def.model_id if agent_def else None,
                "provider_kind": agent_def.provider_kind if agent_def else None,
                "system_instructions_md": agent_def.system_instructions_md if agent_def else "",
                "mcp_allowed_tools": list(agent_def.mcp_allowed_tools or []) if agent_def else [],
                "to_state": to_state_name,
                "to_state_group": to_state_group,
                "reality_checker": bool(
                    getattr(agent_def, "reality_checker", False)
                    or (
                        agent_def is not None
                        and (agent_def.slug or "").strip().lower() in _REALITY_CHECKER_SLUGS
                    )
                ),
                **provider_meta,
            }

            is_done_target = (
                to_state_group == "completed" or to_state_name.strip().lower() == "done"
            )
            if is_done_target and issue is not None:
                proof_payload = await _load_latest_proof_plain(session, issue.id)
                if proof_payload is not None:
                    exec_dict["verification_proof"] = proof_payload
                    agent_dict["verification_proof"] = proof_payload

            repo_ctx_dict: dict[str, Any] | None = None
            if execution is not None and agent_def and agent_def.repo_access_mode != "none":
                binding = (
                    await session.execute(
                        select(ProjectRepoBinding)
                        .where(ProjectRepoBinding.project_id == execution.project_id)
                        .order_by(ProjectRepoBinding.slug.asc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if binding is not None:
                    mirror_root = resolve_mirror_base_dir()
                    mirror_path = mirror_root / str(binding.workspace_id) / f"{binding.id}.git"
                    if mirror_path.exists():
                        agent_dict["allowed_mirror_root"] = str(mirror_root)
                        repo_ctx_dict = {
                            "head_commit": getattr(binding, "last_synced_commit", None) or "HEAD",
                            "mirror_path": str(mirror_path),
                        }

            dispatches.append(
                DispatchInvocationPayload(
                    invocation_id=str(inv.id),
                    execution_id=str(inv.execution_id),
                    hook_id=str(inv.hook_id),
                    workspace_id=str(inv_ws),
                    admin_principal_id=str(bound_pid),
                    agent_principal_id=(
                        str(agent_def.principal_id) if agent_def is not None else ""
                    ),
                    agent_definition_id=str(agent_def.id) if agent_def else "",
                    deadline_at=deadline.isoformat() if deadline is not None else None,
                    timeout_ms=timeout_ms,
                    execution=exec_dict,
                    issue=issue_dict,
                    agent_def=agent_dict,
                    repo_context=repo_ctx_dict,
                    mcp_urls=None,
                )
            )
        await session.commit()

    return ClaimInvocationsResponse(expired=expired, dispatches=dispatches)


@router.post(
    "/heartbeat",
    response_model=InternalAckResponse,
    include_in_schema=False,
    dependencies=[Depends(verify_gate_worker_internal_auth)],
)
async def heartbeat_gate_invocation(
    request: Request,
    body: HeartbeatRequest,
) -> InternalAckResponse:
    """Extend worker claim lease for an active gate invocation."""
    sf = _get_session_factory(request)
    if sf is None:
        return InternalAckResponse(status="ok")

    new_expiry = dt.datetime.fromisoformat(body.new_expiry)
    admin_ctx = RLSContext(
        principal_id=body.admin_principal_id,
        workspace_id=body.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    async with sf.session(admin_ctx) as session:
        await session.execute(
            text(
                "UPDATE workflow_hook_invocations "
                "SET claim_expires_at = :new_expiry "
                "WHERE id = :inv_id "
                "  AND status = 'running' "
                "  AND claimed_by_worker = :worker_id"
            ),
            {
                "new_expiry": new_expiry,
                "inv_id": body.invocation_id,
                "worker_id": body.worker_id,
            },
        )
        await session.commit()
    return InternalAckResponse(status="ok")


@router.post(
    "/decision",
    response_model=InternalAckResponse,
    include_in_schema=False,
    dependencies=[Depends(verify_gate_worker_internal_auth)],
)
async def record_gate_decision(
    request: Request,
    body: RecordDecisionRequest,
) -> InternalAckResponse:
    """Persist a validated gate decision forwarded from agent-runtime."""
    sf = _get_session_factory(request)
    if sf is None:
        return InternalAckResponse(status="ok")

    verdict_sha = (
        bytes.fromhex(body.decision.verdict_sha256_hex) if body.decision.verdict_sha256_hex else b""
    )
    decision = GateDecision(
        decision=body.decision.decision,
        reason_markdown=body.decision.reason_markdown,
        field_updates=dict(body.decision.field_updates),
        add_labels=tuple(body.decision.add_labels),
        add_links=tuple(
            LinkSpec(link_type=link.link_type, target=link.target)
            for link in body.decision.add_links
        ),
        cited_files=tuple(body.decision.cited_files),
        verdict_sha256=verdict_sha,
        latency_ms=body.decision.latency_ms,
        grade=body.decision.grade,
    )
    admin_ctx = RLSContext(
        principal_id=body.admin_principal_id,
        workspace_id=body.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    async with sf.session(admin_ctx) as session:
        await GateCoordinator.record_decision(
            session=session,
            execution_id=body.execution_id,
            hook_id=body.hook_id,
            decision=decision,
        )
        await session.commit()
    return InternalAckResponse(status="ok")


@router.post(
    "/failure",
    response_model=InternalAckResponse,
    include_in_schema=False,
    dependencies=[Depends(verify_gate_worker_internal_auth)],
)
async def record_gate_failure(
    request: Request,
    body: RecordFailureRequest,
) -> InternalAckResponse:
    """Persist a gate failure or timeout forwarded from agent-runtime."""
    sf = _get_session_factory(request)
    if sf is None:
        return InternalAckResponse(status="ok")

    admin_ctx = RLSContext(
        principal_id=body.admin_principal_id,
        workspace_id=body.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    async with sf.session(admin_ctx) as session:
        await GateCoordinator.record_failure(
            session=session,
            execution_id=body.execution_id,
            hook_id=body.hook_id,
            code=body.code,
            invocation_id=body.invocation_id,
            detail=body.detail,
        )
        await session.commit()
    return InternalAckResponse(status="ok")


@router.post(
    "/transcript",
    response_model=InternalAckResponse,
    include_in_schema=False,
    dependencies=[Depends(verify_gate_worker_internal_auth)],
)
async def record_gate_transcript(
    request: Request,
    body: RecordTranscriptRequest,
) -> InternalAckResponse:
    """Persist a scrubbed gate transcript forwarded from agent-runtime."""
    sf = _get_session_factory(request)
    if sf is None:
        return InternalAckResponse(status="ok")

    admin_ctx = RLSContext(
        principal_id=body.admin_principal_id,
        workspace_id=body.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    normalized_fields = dict(body.transcript_fields)
    for dt_key in ("started_at", "finished_at"):
        raw_dt = normalized_fields.get(dt_key)
        if isinstance(raw_dt, str) and raw_dt:
            with contextlib.suppress(ValueError):
                normalized_fields[dt_key] = dt.datetime.fromisoformat(raw_dt)

    async with sf.session(admin_ctx) as session:
        await GateCoordinator.record_transcript(
            session=session,
            execution_id=body.execution_id,
            hook_id=body.hook_id,
            transcript_fields=normalized_fields,
        )
        await session.commit()
    return InternalAckResponse(status="ok")
