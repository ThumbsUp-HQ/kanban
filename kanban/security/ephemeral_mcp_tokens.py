# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Ephemeral kb_agt_eph_* read-only MCP tokens (KB-P4-13 / S14.3)."""

from __future__ import annotations

import base64
import contextlib
import secrets
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from sqlalchemy import select, text

from database.models.mcp_ephemeral_token import McpEphemeralToken
from database.models.principals import Principal
from database.models.projects import Project
from database.models.workflow import WorkflowTransitionExecution
from kanban.api.problems import ProblemException
from kanban.security.lemmas.attenuation import (
    MAX_DELEGATION_DEPTH,
    DelegationAttenuationError,
    DelegationRevokedError,
    DelegationStep,
    fingerprint_token_12,
    verify_attenuation_chain,
)
from kanban.security.lemmas.primitives import Capability
from kanban.security.mcp_keys import McpIntrospectionResult, hash_mcp_api_key

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "ALLOWED_EPHEMERAL_TOOLS",
    "EPHEMERAL_TOKEN_PREFIX",
    "MAX_ALLOWED_EPHEMERAL_TOOLS",
    "MAX_EPHEMERAL_CALLS",
    "MAX_EPHEMERAL_TTL_SECONDS",
    "SURFACE_ALLOWED_EPHEMERAL_TOOLS",
    "generate_ephemeral_mcp_token",
    "introspect_and_consume_ephemeral_token",
    "mint_ephemeral_token",
    "renew_ephemeral_token",
    "revoke_ephemeral_tokens_by_execution",
    "verify_ephemeral_delegation_chain",
]

EPHEMERAL_TOKEN_PREFIX: Final[str] = "kb_agt_eph_"  # noqa: S105
MAX_EPHEMERAL_TTL_SECONDS: Final[int] = 3600
MAX_EPHEMERAL_CALLS: Final[int] = 25
MAX_ALLOWED_EPHEMERAL_TOOLS: Final[int] = 4

ACTIVE_EXECUTION_STATUSES: Final[frozenset[str]] = frozenset({"running_sync", "pending_async"})

ALLOWED_EPHEMERAL_TOOLS: Final[frozenset[str]] = frozenset(
    {"search_tickets", "read_ticket", "search_knowledge", "read_doc", "search"}
)

SURFACE_ALLOWED_EPHEMERAL_TOOLS: Final[dict[str, frozenset[str]]] = {
    "agent": frozenset({"search_tickets", "read_ticket"}),
    "docs": frozenset({"search_knowledge", "read_doc", "search"}),
}

SURFACE_EPHEMERAL_SCOPES: Final[dict[str, tuple[str, ...]]] = {
    "agent": ("agent:read",),
    "docs": ("docs:read",),
}


def generate_ephemeral_mcp_token() -> tuple[str, bytes]:
    """Generate high-entropy ephemeral agent token.

    Format: kb_agt_eph_<base64url(os.urandom(32)) without padding>

    Returns:
        (plaintext_token, sha256_digest)

    """
    raw_bytes = secrets.token_bytes(32)
    b64 = base64.urlsafe_b64encode(raw_bytes).decode("ascii").rstrip("=")
    token = f"{EPHEMERAL_TOKEN_PREFIX}{b64}"
    digest = hash_mcp_api_key(token)
    return token, digest


async def _verify_active_execution_binding(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    execution_id: uuid.UUID,
    invoking_principal_id: uuid.UUID,
    agent_principal_id: uuid.UUID,
    project_id: uuid.UUID,
) -> datetime | None:
    """Verify execution_id is active and bound to hook; return active invocation deadline_at."""
    execution = await session.get(WorkflowTransitionExecution, execution_id, populate_existing=True)
    if execution is None:
        raise ProblemException(
            code="INVALID_EXECUTION",
            status=422,
            title="Invalid Execution",
            detail="execution_id does not exist in workflow_transition_executions.",
        )

    if execution.status not in ACTIVE_EXECUTION_STATUSES:
        raise ProblemException(
            code="INACTIVE_EXECUTION",
            status=422,
            title="Inactive Execution",
            detail=(
                f"execution_id is in inactive status {execution.status!r}; "
                "must be 'running_sync' or 'pending_async'."
            ),
        )

    if (
        execution.workspace_id != workspace_id
        or execution.project_id != project_id
        or execution.invoking_principal_id != invoking_principal_id
    ):
        raise ProblemException(
            code="EXECUTION_SCOPE_MISMATCH",
            status=403,
            title="Execution Scope Mismatch",
            detail=(
                "execution_id tuple does not match "
                "(workspace_id, invoking_principal_id, project_id)."
            ),
        )

    hook_binding_stmt = text(
        """
        SELECT
            (
                SELECT whi.deadline_at
                FROM workflow_hook_invocations whi
                WHERE whi.execution_id = :exec_id
                  AND whi.hook_id = wth.id
                  AND whi.workspace_id = :ws_id
                  AND whi.status = 'running'
                ORDER BY whi.started_at DESC
                LIMIT 1
            ) AS inv_deadline_at,
            (
                SELECT whi.output_json->>'deadline_at'
                FROM workflow_hook_invocations whi
                WHERE whi.execution_id = :exec_id
                  AND whi.hook_id = wth.id
                  AND whi.workspace_id = :ws_id
                  AND whi.status = 'running'
                ORDER BY whi.started_at DESC
                LIMIT 1
            ) AS inv_output_deadline_at
        FROM workflow_transition_hooks wth
        JOIN agent_definitions ad ON ad.id = wth.agent_definition_id
        WHERE wth.workspace_id = :ws_id
          AND wth.project_id = :proj_id
          AND ad.workspace_id = :ws_id
          AND ad.principal_id = :agent_pid
          AND (
              (
                  wth.is_enabled IS TRUE
                  AND wth.to_state_id = :to_state_id
                  AND (wth.from_state_id IS NULL OR wth.from_state_id = :from_state_id)
              )
              OR EXISTS (
                  SELECT 1
                  FROM workflow_hook_invocations whi
                  WHERE whi.execution_id = :exec_id
                    AND whi.hook_id = wth.id
                    AND whi.workspace_id = :ws_id
                    AND whi.status = 'running'
              )
          )
        ORDER BY (
            EXISTS (
                SELECT 1
                FROM workflow_hook_invocations whi
                WHERE whi.execution_id = :exec_id
                  AND whi.hook_id = wth.id
                  AND whi.workspace_id = :ws_id
                  AND whi.status = 'running'
            )
        ) DESC
        LIMIT 1
        """
    )
    bound_hook = (
        await session.execute(
            hook_binding_stmt,
            {
                "ws_id": workspace_id,
                "proj_id": project_id,
                "agent_pid": agent_principal_id,
                "to_state_id": execution.to_state_id,
                "from_state_id": execution.from_state_id,
                "exec_id": execution_id,
            },
        )
    ).first()
    if bound_hook is None:
        raise ProblemException(
            code="EXECUTION_AGENT_MISMATCH",
            status=403,
            title="Execution Agent Mismatch",
            detail=(
                "execution_id is not bound to an attached workflow hook whose "
                "agent_definition_id owns agent_principal_id."
            ),
        )

    raw_deadline, raw_output_deadline = bound_hook[0], bound_hook[1]
    execution_deadline: datetime | None = None
    if isinstance(raw_deadline, datetime):
        execution_deadline = (
            raw_deadline if raw_deadline.tzinfo is not None else raw_deadline.replace(tzinfo=UTC)
        )
    elif isinstance(raw_output_deadline, str) and raw_output_deadline.strip():
        with contextlib.suppress(ValueError):
            parsed_dl = datetime.fromisoformat(raw_output_deadline.strip())
            execution_deadline = (
                parsed_dl if parsed_dl.tzinfo is not None else parsed_dl.replace(tzinfo=UTC)
            )
    return execution_deadline


def _expiry_to_mono_ns(expires_at: datetime, now_utc: datetime, now_ns: int) -> int:
    """Translate a UTC expiration datetime to a monotonic nanosecond timestamp."""
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    delta_ns = int((expires_at - now_utc).total_seconds() * 1_000_000_000)
    return now_ns + delta_ns


def verify_ephemeral_delegation_chain(  # noqa: PLR0913
    *,
    token_fingerprint: str,
    workspace_id: uuid.UUID,
    execution_id: uuid.UUID | None,
    invoking_principal_id: uuid.UUID,
    agent_principal_id: uuid.UUID,
    project_id: uuid.UUID,
    allowed_tools: list[str],
    max_calls: int,
    calls_used: int,
    expires_at: datetime,
    surface: str | None = None,
    tool_name: str | None = None,
    active: bool = True,
    parent_active: bool = True,
    execution_active: bool = True,
    parent_step: DelegationStep | None = None,
    execution_deadline: datetime | None = None,
    issued_at_utc: datetime | None = None,
    now_utc: datetime | None = None,
) -> None:
    """Validate an ephemeral token delegation chain via AMEP I1..I6 (raises on violation)."""
    eff_now_utc = datetime.now(UTC) if now_utc is None else now_utc
    now_ns = time.monotonic_ns()
    exp_ns = _expiry_to_mono_ns(expires_at, eff_now_utc, now_ns)
    eff_issued_ns = (
        _expiry_to_mono_ns(issued_at_utc, eff_now_utc, now_ns)
        if issued_at_utc is not None
        else now_ns
    )
    exec_deadline_ns = (
        _expiry_to_mono_ns(execution_deadline, eff_now_utc, now_ns)
        if execution_deadline is not None
        else None
    )
    remaining = max_calls - calls_used
    if parent_step is not None:
        root_step = (
            parent_step
            if (parent_active and execution_active)
            else replace(parent_step, active=False)
        )
        if exec_deadline_ns is not None:
            capped_parent_exp = (
                min(root_step.expires_at_mono_ns, exec_deadline_ns)
                if root_step.expires_at_mono_ns is not None
                else exec_deadline_ns
            )
            root_step = replace(root_step, expires_at_mono_ns=capped_parent_exp)
    else:
        default_root_exp = max(exp_ns, now_ns + MAX_EPHEMERAL_TTL_SECONDS * 1_000_000_000)
        root_exp_ns = (
            min(default_root_exp, exec_deadline_ns)
            if exec_deadline_ns is not None
            else default_root_exp
        )
        root_step = DelegationStep(
            step_kind="workflow_execution",
            credential_id=execution_id,
            token_fingerprint_12=None,
            principal_id=invoking_principal_id,
            agent_principal_id=agent_principal_id,
            workspace_allowlist=frozenset({workspace_id}),
            project_allowlist=frozenset({project_id}),
            capability_mask=int(Capability.VIEW),
            allowed_tools=ALLOWED_EPHEMERAL_TOOLS,
            remaining_calls=MAX_EPHEMERAL_CALLS,
            expires_at_mono_ns=root_exp_ns,
            depth=0,
            max_depth=MAX_DELEGATION_DEPTH,
            active=parent_active and execution_active,
            surface=surface,
        )
    eph_step = DelegationStep(
        step_kind="ephemeral_token",
        credential_id=execution_id,
        token_fingerprint_12=token_fingerprint,
        principal_id=invoking_principal_id,
        agent_principal_id=agent_principal_id,
        workspace_allowlist=frozenset({workspace_id}),
        project_allowlist=frozenset({project_id}),
        capability_mask=int(Capability.VIEW),
        allowed_tools=frozenset(allowed_tools),
        remaining_calls=remaining,
        issued_at_mono_ns=eff_issued_ns,
        expires_at_mono_ns=exp_ns,
        depth=root_step.depth + 1,
        max_depth=root_step.max_depth,
        active=active and execution_active,
        surface=surface,
    )
    chain: list[DelegationStep] = [root_step, eph_step]
    if tool_name is not None:
        chain.append(
            DelegationStep(
                step_kind="tool_call",
                credential_id=execution_id,
                token_fingerprint_12=token_fingerprint,
                principal_id=invoking_principal_id,
                agent_principal_id=agent_principal_id,
                workspace_allowlist=frozenset({workspace_id}),
                project_allowlist=frozenset({project_id}),
                capability_mask=int(Capability.VIEW),
                allowed_tools=frozenset({tool_name}),
                remaining_calls=remaining,
                expires_at_mono_ns=exp_ns,
                depth=eph_step.depth + 1,
                max_depth=root_step.max_depth,
                active=active and execution_active,
                surface=surface,
            )
        )
    verify_attenuation_chain(chain, now_mono_ns=now_ns, workspace_id=workspace_id)


def _enforce_ephemeral_attenuation_or_raise(  # noqa: PLR0913
    *,
    token: str,
    workspace_id: uuid.UUID,
    execution_id: uuid.UUID,
    invoking_principal_id: uuid.UUID,
    agent_principal_id: uuid.UUID,
    project_id: uuid.UUID,
    allowed_tools: list[str],
    max_calls: int,
    expires_at: datetime,
    parent_step: DelegationStep | None,
    now_utc: datetime,
    calls_used: int = 0,
    execution_deadline: datetime | None = None,
    issued_at_utc: datetime | None = None,
) -> None:
    """Validate mint/renew AMEP I1..I6 chain and translate failures to RFC 7807 exceptions."""
    try:
        verify_ephemeral_delegation_chain(
            token_fingerprint=fingerprint_token_12(token),
            workspace_id=workspace_id,
            execution_id=execution_id,
            invoking_principal_id=invoking_principal_id,
            agent_principal_id=agent_principal_id,
            project_id=project_id,
            allowed_tools=allowed_tools,
            max_calls=max_calls,
            calls_used=calls_used,
            expires_at=expires_at,
            parent_step=parent_step,
            execution_deadline=execution_deadline,
            issued_at_utc=issued_at_utc,
            now_utc=now_utc,
        )
    except DelegationRevokedError as exc:
        raise ProblemException(
            code="DELEGATION_CHAIN_REVOKED",
            status=401,
            title="Delegation Chain Revoked",
            detail="One or more links in the delegated credential chain are no longer active.",
        ) from exc
    except DelegationAttenuationError as exc:
        raise ProblemException(
            code="DELEGATION_ATTENUATION_VIOLATION",
            status=403,
            title="Delegation Attenuation Violation",
            detail=(
                "Delegated credential exceeds parent capability, workspace/project boundary, "
                "delegation depth, or expiration ceiling."
            ),
        ) from exc


async def mint_ephemeral_token(  # noqa: C901, PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    execution_id: uuid.UUID,
    invoking_principal_id: uuid.UUID,
    agent_principal_id: uuid.UUID,
    project_id: uuid.UUID,
    allowed_tools: list[str] | None = None,
    ttl_seconds: int = 120,
    max_calls: int = 25,
    parent_step: DelegationStep | None = None,
) -> tuple[McpEphemeralToken, str]:
    """Mint a short-lived ephemeral read-only MCP token bound to execution and triple intersection.

    Enforces TTL <= 3600s capped by execution_deadline and parent credential,
    max_calls <= 25, 4-tool read-only subset, and active principals.
    """
    raw_ttl: object = ttl_seconds
    if (
        isinstance(raw_ttl, bool)
        or not isinstance(raw_ttl, int)
        or raw_ttl <= 0
        or raw_ttl > MAX_EPHEMERAL_TTL_SECONDS
    ):
        raise ProblemException(
            code="INVALID_EXPIRATION",
            status=422,
            title="Invalid Expiration",
            detail=f"Ephemeral TTL must be between 1 and {MAX_EPHEMERAL_TTL_SECONDS} seconds.",
        )

    raw_max_calls: object = max_calls
    if (
        isinstance(raw_max_calls, bool)
        or not isinstance(raw_max_calls, int)
        or raw_max_calls < 1
        or raw_max_calls > MAX_EPHEMERAL_CALLS
    ):
        raise ProblemException(
            code="INVALID_CALL_BUDGET",
            status=422,
            title="Invalid Call Budget",
            detail=f"max_calls must be between 1 and {MAX_EPHEMERAL_CALLS}.",
        )

    effective_tools = (
        allowed_tools
        if allowed_tools is not None
        else ["read_doc", "read_ticket", "search_knowledge", "search_tickets"]
    )
    if not effective_tools or not (1 <= len(effective_tools) <= MAX_ALLOWED_EPHEMERAL_TOOLS):
        raise ProblemException(
            code="INVALID_TOOLS",
            status=422,
            title="Invalid Allowed Tools",
            detail=f"allowed_tools must contain between 1 and {MAX_ALLOWED_EPHEMERAL_TOOLS} tools.",
        )

    disallowed_tools = [t for t in effective_tools if t not in ALLOWED_EPHEMERAL_TOOLS]
    if disallowed_tools:
        raise ProblemException(
            code="INVALID_TOOLS",
            status=422,
            title="Invalid Allowed Tools",
            detail=(
                f"Tools {disallowed_tools} not allowed. Ephemeral tokens allow only: "
                f"{sorted(ALLOWED_EPHEMERAL_TOOLS)}."
            ),
        )

    # Normalize tools for database check constraint compatibility
    # (map 'search' -> 'search_knowledge')
    db_tools = list(
        dict.fromkeys("search_knowledge" if t == "search" else t for t in effective_tools)
    )

    # Ensure transaction RLS context is bound when running under non-bypass kanban_app role
    curr_ws = (
        await session.execute(text("SELECT NULLIF(current_setting('app.workspace_id', true), '')"))
    ).scalar_one_or_none()
    if not curr_ws:
        await session.execute(
            text(
                "SELECT set_config('app.workspace_id', :ws, true), "
                "set_config('app.principal_id', :pid, true)"
            ),
            {"ws": str(workspace_id), "pid": str(invoking_principal_id)},
        )

    # Validate agent principal
    agent_principal = await session.get(Principal, agent_principal_id, populate_existing=True)
    if (
        agent_principal is None
        or agent_principal.workspace_id != workspace_id
        or agent_principal.status != "ACTIVE"
        or agent_principal.principal_type != "AGENT"
    ):
        raise ProblemException(
            code="INVALID_PRINCIPAL",
            status=422,
            title="Invalid Agent Principal",
            detail="agent_principal_id must refer to an active AGENT principal in the workspace.",
        )

    # Validate invoking principal
    invoking_principal = await session.get(Principal, invoking_principal_id, populate_existing=True)
    if (
        invoking_principal is None
        or invoking_principal.workspace_id != workspace_id
        or invoking_principal.status != "ACTIVE"
    ):
        raise ProblemException(
            code="INVALID_PRINCIPAL",
            status=422,
            title="Invalid Invoking Principal",
            detail="invoking_principal_id must refer to an active principal in the workspace.",
        )

    # Validate project
    project = await session.get(Project, project_id)
    if project is None or project.workspace_id != workspace_id:
        raise ProblemException(
            code="INVALID_PROJECT",
            status=422,
            title="Invalid Project",
            detail="project_id must refer to a project in the target workspace.",
        )

    # Validate active workflow transition execution and hook-to-agent binding (KAN-63 / Action 3)
    execution_deadline = await _verify_active_execution_binding(
        session,
        workspace_id=workspace_id,
        execution_id=execution_id,
        invoking_principal_id=invoking_principal_id,
        agent_principal_id=agent_principal_id,
        project_id=project_id,
    )

    token, token_sha256 = generate_ephemeral_mcp_token()
    now = datetime.now(UTC)
    max_ttl_deadline = now + timedelta(seconds=MAX_EPHEMERAL_TTL_SECONDS)
    expires_at = min(now + timedelta(seconds=ttl_seconds), max_ttl_deadline)
    if execution_deadline is not None:
        if execution_deadline <= now:
            raise ProblemException(
                code="INVALID_EXPIRATION",
                status=422,
                title="Invalid Expiration",
                detail="Bound execution deadline has already expired.",
            )
        expires_at = min(expires_at, execution_deadline)

    _enforce_ephemeral_attenuation_or_raise(
        token=token,
        workspace_id=workspace_id,
        execution_id=execution_id,
        invoking_principal_id=invoking_principal_id,
        agent_principal_id=agent_principal_id,
        project_id=project_id,
        allowed_tools=db_tools,
        max_calls=max_calls,
        expires_at=expires_at,
        parent_step=parent_step,
        execution_deadline=execution_deadline,
        issued_at_utc=now,
        now_utc=now,
    )

    record = McpEphemeralToken(
        workspace_id=workspace_id,
        execution_id=execution_id,
        invoking_principal_id=invoking_principal_id,
        agent_principal_id=agent_principal_id,
        project_id=project_id,
        token_sha256=token_sha256,
        allowed_tools=db_tools,
        max_calls=max_calls,
        calls_used=0,
        created_at=now,
        expires_at=expires_at,
    )
    session.add(record)
    await session.flush()
    await session.refresh(record)

    return record, token


async def _bind_ephemeral_principal_workspace(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> None:
    """Bind transaction-local workspace/principal GUCs when session is unbound."""
    cur_ws = (
        await session.execute(text("SELECT NULLIF(current_setting('app.workspace_id', true), '')"))
    ).scalar_one_or_none()
    if not cur_ws:
        await session.execute(
            text(
                "SELECT set_config('app.workspace_id', :ws, true), "
                "set_config('app.principal_id', :pid, true)"
            ),
            {"ws": str(workspace_id), "pid": str(principal_id)},
        )


async def _is_execution_active(
    session: AsyncSession,
    execution_id: uuid.UUID | None,
) -> bool:
    """Verify bound workflow_transition_executions row exists and is active."""
    if execution_id is None:
        return True
    exec_status = (
        await session.execute(
            select(WorkflowTransitionExecution.status).where(
                WorkflowTransitionExecution.id == execution_id
            )
        )
    ).scalar_one_or_none()
    return exec_status in ACTIVE_EXECUTION_STATUSES


def _compute_surface_tools(surface_key: str, allowed_tools: list[str]) -> list[str]:
    """Filter allowed_tools to the requested MCP surface and expose docs search alias."""
    allowed_set = SURFACE_ALLOWED_EPHEMERAL_TOOLS.get(surface_key, frozenset())
    surface_tools = sorted(t for t in allowed_tools if t in allowed_set)
    if (
        surface_key == "docs"
        and ("search_knowledge" in allowed_tools or "search" in allowed_tools)
        and "search" not in surface_tools
    ):
        surface_tools = sorted([*surface_tools, "search"])
    return surface_tools


async def _are_principals_active(
    session: AsyncSession,
    *,
    invoking_principal_id: uuid.UUID,
    agent_principal_id: uuid.UUID,
) -> bool:
    """Return True iff both invoking and agent principals exist and have ACTIVE status."""
    invoker_status = (
        await session.execute(select(Principal.status).where(Principal.id == invoking_principal_id))
    ).scalar_one_or_none()
    agent_status = (
        await session.execute(select(Principal.status).where(Principal.id == agent_principal_id))
    ).scalar_one_or_none()
    return invoker_status == "ACTIVE" and agent_status == "ACTIVE"


async def renew_ephemeral_token(
    session: AsyncSession,
    *,
    token: str,
    ttl_seconds: int = 120,
    parent_step: DelegationStep | None = None,
) -> McpEphemeralToken:
    """Renew an active ephemeral MCP token without resetting calls_used.

    Re-verifies active execution status ('running_sync'/'pending_async'), active invoking
    and agent principals (AMEP_I6), non-revoked/non-expired token row, and caps
    expires_at <= min(execution_deadline, created_at + 3600s).
    """
    raw_ttl: object = ttl_seconds
    if (
        isinstance(raw_ttl, bool)
        or not isinstance(raw_ttl, int)
        or raw_ttl <= 0
        or raw_ttl > MAX_EPHEMERAL_TTL_SECONDS
    ):
        raise ProblemException(
            code="INVALID_EXPIRATION",
            status=422,
            title="Invalid Expiration",
            detail=f"Ephemeral TTL must be between 1 and {MAX_EPHEMERAL_TTL_SECONDS} seconds.",
        )

    raw_token: object = token
    if not isinstance(raw_token, str) or not raw_token:
        raise ProblemException(
            code="TOKEN_EXPIRED_OR_REVOKED",
            status=401,
            title="Token Expired or Revoked",
            detail="Ephemeral token must be a non-empty string.",
        )

    digest = hash_mcp_api_key(token)
    now = datetime.now(UTC)

    stmt = text(
        "SELECT id, workspace_id, execution_id, invoking_principal_id, "
        "agent_principal_id, project_id, allowed_tools, max_calls, calls_used, "
        "expires_at, revoked_at "
        "FROM introspect_ephemeral_mcp_token(:digest)"
    )
    row = (await session.execute(stmt, {"digest": digest})).first()
    if row is None:
        raise ProblemException(
            code="TOKEN_EXPIRED_OR_REVOKED",
            status=401,
            title="Token Expired or Revoked",
            detail="Ephemeral token was not found.",
        )

    (
        token_id,
        workspace_id,
        execution_id,
        invoking_principal_id,
        agent_principal_id,
        project_id,
        _allowed_tools,
        _max_calls,
        _calls_used,
        cur_expires_at,
        revoked_at,
    ) = row
    cur_exp_utc = (
        cur_expires_at if cur_expires_at.tzinfo is not None else cur_expires_at.replace(tzinfo=UTC)
    )
    if revoked_at is not None or cur_exp_utc <= now:
        raise ProblemException(
            code="TOKEN_EXPIRED_OR_REVOKED",
            status=401,
            title="Token Expired or Revoked",
            detail="Ephemeral token is revoked or already expired.",
        )

    await _bind_ephemeral_principal_workspace(session, workspace_id, invoking_principal_id)

    agent_principal = await session.get(Principal, agent_principal_id, populate_existing=True)
    invoking_principal = await session.get(Principal, invoking_principal_id, populate_existing=True)
    if (
        agent_principal is None
        or agent_principal.workspace_id != workspace_id
        or agent_principal.status != "ACTIVE"
        or agent_principal.principal_type != "AGENT"
        or invoking_principal is None
        or invoking_principal.workspace_id != workspace_id
        or invoking_principal.status != "ACTIVE"
    ):
        raise ProblemException(
            code="DELEGATION_CHAIN_REVOKED",
            status=401,
            title="Delegation Chain Revoked",
            detail="Invoking or agent principal is no longer active.",
        )

    execution_deadline = await _verify_active_execution_binding(
        session,
        workspace_id=workspace_id,
        execution_id=execution_id,
        invoking_principal_id=invoking_principal_id,
        agent_principal_id=agent_principal_id,
        project_id=project_id,
    )
    if execution_deadline is not None and execution_deadline <= now:
        raise ProblemException(
            code="INVALID_EXPIRATION",
            status=422,
            title="Invalid Expiration",
            detail="Bound execution deadline has already expired.",
        )

    record = (
        await session.execute(
            select(McpEphemeralToken)
            .where(McpEphemeralToken.id == token_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if record is None or record.revoked_at is not None:
        raise ProblemException(
            code="TOKEN_EXPIRED_OR_REVOKED",
            status=401,
            title="Token Expired or Revoked",
            detail="Ephemeral token is revoked or unavailable.",
        )
    rec_exp_utc = (
        record.expires_at
        if record.expires_at.tzinfo is not None
        else record.expires_at.replace(tzinfo=UTC)
    )
    if rec_exp_utc <= now:
        raise ProblemException(
            code="TOKEN_EXPIRED_OR_REVOKED",
            status=401,
            title="Token Expired or Revoked",
            detail="Ephemeral token has already expired.",
        )

    created_at_utc = (
        record.created_at
        if record.created_at.tzinfo is not None
        else record.created_at.replace(tzinfo=UTC)
    )
    ceiling = created_at_utc + timedelta(seconds=MAX_EPHEMERAL_TTL_SECONDS)
    if execution_deadline is not None:
        ceiling = min(ceiling, execution_deadline)

    requested_expiry = now + timedelta(seconds=ttl_seconds)
    new_expires_at = min(max(rec_exp_utc, requested_expiry), ceiling)

    _enforce_ephemeral_attenuation_or_raise(
        token=token,
        workspace_id=workspace_id,
        execution_id=execution_id,
        invoking_principal_id=invoking_principal_id,
        agent_principal_id=agent_principal_id,
        project_id=project_id,
        allowed_tools=list(record.allowed_tools),
        max_calls=record.max_calls,
        calls_used=record.calls_used,
        expires_at=new_expires_at,
        parent_step=parent_step,
        execution_deadline=execution_deadline,
        issued_at_utc=created_at_utc,
        now_utc=now,
    )

    record.expires_at = new_expires_at
    await session.flush()
    await session.refresh(record)
    return record


async def revoke_ephemeral_tokens_by_execution(
    session: AsyncSession,
    *,
    execution_id: uuid.UUID,
) -> int:
    """Revoke all active ephemeral MCP tokens bound to execution_id."""
    stmt = text("SELECT revoke_ephemeral_mcp_tokens_by_execution(:exec_id)")
    result = await session.execute(stmt, {"exec_id": execution_id})
    return int(result.scalar_one() or 0)


async def introspect_and_consume_ephemeral_token(  # noqa: C901, PLR0911, PLR0912, PLR0915
    session: AsyncSession,
    *,
    token: str,
    surface: str | None = None,
    consume_call: bool = False,
    tool_name: str | None = None,
) -> McpIntrospectionResult:
    """Introspect and conditionally consume an ephemeral MCP token.

    Enforces:
    - Surface: valid only on 'agent' and 'docs'; 'admin' returns SURFACE_KEY_MISMATCH.
    - Zero-cache atomic budget decrement on consume_call=True.
    - Read-only tool allowlist check.
    """
    if surface not in ("agent", "docs"):
        return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")

    digest = hash_mcp_api_key(token)
    now = datetime.now(UTC)

    if not consume_call:
        # Non-consuming check (e.g. initialize, tools/list)
        stmt = text(
            "SELECT id, workspace_id, execution_id, invoking_principal_id, "
            "agent_principal_id, project_id, allowed_tools, max_calls, calls_used, "
            "expires_at, revoked_at "
            "FROM introspect_ephemeral_mcp_token(:digest)"
        )
        row = (await session.execute(stmt, {"digest": digest})).first()
        if row is None:
            return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")

        (
            _id,
            workspace_id,
            execution_id,
            invoking_principal_id,
            agent_principal_id,
            project_id,
            allowed_tools,
            max_calls,
            calls_used,
            expires_at,
            revoked_at,
        ) = row

        if revoked_at is not None or expires_at <= now:
            return McpIntrospectionResult(active=False, reason="TOKEN_EXPIRED_OR_REVOKED")

        # Bind workspace/principal GUCs before querying RLS-enforced tables
        await _bind_ephemeral_principal_workspace(session, workspace_id, invoking_principal_id)
        exec_active = await _is_execution_active(session, execution_id)
        principals_active = (
            await _are_principals_active(
                session,
                invoking_principal_id=invoking_principal_id,
                agent_principal_id=agent_principal_id,
            )
            if exec_active
            else False
        )
        if exec_active and principals_active and calls_used >= max_calls:
            return McpIntrospectionResult(
                active=False,
                reason="EPHEMERAL_CALL_BUDGET_EXCEEDED",
                calls_used=calls_used,
                max_calls=max_calls,
                workspace_id=workspace_id,
                project_id=project_id,
                execution_id=execution_id,
            )
        # Note: mcp_ephemeral_tokens has no parent_key_id column in KAN-856 (0 migrations);
        # parent McpApiKey liveness is enforced at mint time via parent_step (401
        # DELEGATION_CHAIN_REVOKED) and via parent_active on verify_ephemeral_delegation_chain.
        # Legacy MCP middleware expects reason="TOKEN_EXPIRED_OR_REVOKED" on introspection.
        surface_key = surface
        surface_tools = _compute_surface_tools(surface_key, allowed_tools)
        try:
            verify_ephemeral_delegation_chain(
                token_fingerprint=fingerprint_token_12(token),
                workspace_id=workspace_id,
                execution_id=execution_id,
                invoking_principal_id=invoking_principal_id,
                agent_principal_id=agent_principal_id,
                project_id=project_id,
                allowed_tools=allowed_tools,
                max_calls=max_calls,
                calls_used=calls_used,
                expires_at=expires_at,
                surface=surface_key,
                parent_active=principals_active,
                execution_active=exec_active,
                now_utc=now,
            )
        except (DelegationRevokedError, DelegationAttenuationError):
            return McpIntrospectionResult(active=False, reason="TOKEN_EXPIRED_OR_REVOKED")

        return McpIntrospectionResult(
            active=True,
            principal_id=invoking_principal_id,
            agent_principal_id=agent_principal_id,
            workspace_id=workspace_id,
            project_id=project_id,
            execution_id=execution_id,
            surface=surface_key,
            scopes=list(SURFACE_EPHEMERAL_SCOPES[surface_key]),
            token_kind="ephemeral",  # noqa: S106
            allowed_tools=surface_tools,
            calls_used=calls_used,
            max_calls=max_calls,
            expires_at=expires_at,
        )

    # Consuming call (tools/call)
    if tool_name is None:
        return McpIntrospectionResult(active=False, reason="EPHEMERAL_TOOL_FORBIDDEN")

    surface_key = surface
    surface_allowed_set = SURFACE_ALLOWED_EPHEMERAL_TOOLS.get(surface_key, frozenset())
    if tool_name not in ALLOWED_EPHEMERAL_TOOLS or tool_name not in surface_allowed_set:
        return McpIntrospectionResult(active=False, reason="EPHEMERAL_TOOL_FORBIDDEN")

    # Fail closed before incrementing calls_used if token is revoked/expired,
    # disallowed (guarding against legacy SQL read_doc -> search alias),
    # execution inactive, or invoking/agent principal disabled.
    pre_stmt = text(
        "SELECT workspace_id, execution_id, invoking_principal_id, agent_principal_id, "
        "expires_at, revoked_at, allowed_tools "
        "FROM introspect_ephemeral_mcp_token(:digest)"
    )
    pre_row = (await session.execute(pre_stmt, {"digest": digest})).first()
    if pre_row is None:
        return McpIntrospectionResult(active=False, reason="NOT_FOUND")
    (
        pre_ws_id,
        pre_exec_id,
        pre_inv_pid,
        pre_agent_pid,
        pre_expires_at,
        pre_revoked_at,
        pre_allowed_tools,
    ) = pre_row
    pre_tools = list(pre_allowed_tools or ())
    pre_tool_allowed = tool_name in pre_tools or (
        tool_name == "search" and "search_knowledge" in pre_tools
    )
    if not pre_tool_allowed:
        return McpIntrospectionResult(active=False, reason="EPHEMERAL_TOOL_FORBIDDEN")
    if pre_revoked_at is not None or pre_expires_at <= now:
        return McpIntrospectionResult(active=False, reason="TOKEN_EXPIRED_OR_REVOKED")
    await _bind_ephemeral_principal_workspace(session, pre_ws_id, pre_inv_pid)
    if not await _is_execution_active(session, pre_exec_id):
        return McpIntrospectionResult(active=False, reason="TOKEN_EXPIRED_OR_REVOKED")
    if not await _are_principals_active(
        session,
        invoking_principal_id=pre_inv_pid,
        agent_principal_id=pre_agent_pid,
    ):
        return McpIntrospectionResult(active=False, reason="TOKEN_EXPIRED_OR_REVOKED")

    # Atomic call budget decrement via narrowly keyed SECURITY DEFINER RPC
    update_stmt = text(
        "SELECT id, workspace_id, execution_id, invoking_principal_id, "
        "agent_principal_id, project_id, allowed_tools, max_calls, calls_used, expires_at "
        "FROM consume_ephemeral_mcp_token(:digest, :tool_name)"
    )
    updated_row = (
        await session.execute(update_stmt, {"digest": digest, "tool_name": tool_name})
    ).first()

    if updated_row is not None:
        (
            _id,
            workspace_id,
            execution_id,
            invoking_principal_id,
            agent_principal_id,
            project_id,
            allowed_tools,
            max_calls,
            calls_used,
            expires_at,
        ) = updated_row

        # Verify active execution & principals (bind workspace/principal GUCs when unbound)
        await _bind_ephemeral_principal_workspace(session, workspace_id, invoking_principal_id)
        exec_active = await _is_execution_active(session, execution_id)
        principals_active = (
            await _are_principals_active(
                session,
                invoking_principal_id=invoking_principal_id,
                agent_principal_id=agent_principal_id,
            )
            if exec_active
            else False
        )
        surface_tools = _compute_surface_tools(surface_key, allowed_tools)
        try:
            verify_ephemeral_delegation_chain(
                token_fingerprint=fingerprint_token_12(token),
                workspace_id=workspace_id,
                execution_id=execution_id,
                invoking_principal_id=invoking_principal_id,
                agent_principal_id=agent_principal_id,
                project_id=project_id,
                allowed_tools=surface_tools,
                max_calls=max_calls,
                calls_used=calls_used,
                expires_at=expires_at,
                surface=surface_key,
                tool_name=tool_name,
                parent_active=principals_active,
                execution_active=exec_active,
                now_utc=now,
            )
        except (DelegationRevokedError, DelegationAttenuationError):
            return McpIntrospectionResult(active=False, reason="TOKEN_EXPIRED_OR_REVOKED")
        return McpIntrospectionResult(
            active=True,
            principal_id=invoking_principal_id,
            agent_principal_id=agent_principal_id,
            workspace_id=workspace_id,
            project_id=project_id,
            execution_id=execution_id,
            surface=surface_key,
            scopes=list(SURFACE_EPHEMERAL_SCOPES[surface_key]),
            token_kind="ephemeral",  # noqa: S106
            allowed_tools=surface_tools,
            calls_used=calls_used,
            max_calls=max_calls,
            expires_at=expires_at,
        )

    # 0 rows updated: determine exact failure reason
    inspect_stmt = text(
        "SELECT calls_used, max_calls, expires_at, revoked_at, allowed_tools, "
        "workspace_id, project_id, execution_id "
        "FROM introspect_ephemeral_mcp_token(:digest)"
    )
    rec = (await session.execute(inspect_stmt, {"digest": digest})).first()
    if rec is None:
        return McpIntrospectionResult(active=False, reason="NOT_FOUND")

    (
        rec_calls_used,
        rec_max_calls,
        rec_expires,
        rec_revoked,
        rec_tools,
        rec_ws_id,
        rec_proj_id,
        rec_exec_id,
    ) = rec
    tool_allowed = tool_name in rec_tools or (
        tool_name == "search" and "search_knowledge" in rec_tools
    )
    if not tool_allowed:
        return McpIntrospectionResult(active=False, reason="EPHEMERAL_TOOL_FORBIDDEN")
    if rec_revoked is not None or rec_expires <= now:
        return McpIntrospectionResult(active=False, reason="TOKEN_EXPIRED_OR_REVOKED")
    if not await _is_execution_active(session, rec_exec_id):
        return McpIntrospectionResult(active=False, reason="TOKEN_EXPIRED_OR_REVOKED")
    if rec_calls_used >= rec_max_calls:
        return McpIntrospectionResult(
            active=False,
            reason="EPHEMERAL_CALL_BUDGET_EXCEEDED",
            calls_used=rec_calls_used,
            max_calls=rec_max_calls,
            workspace_id=rec_ws_id,
            project_id=rec_proj_id,
            execution_id=rec_exec_id,
        )

    return McpIntrospectionResult(active=False, reason="TOKEN_EXPIRED_OR_REVOKED")
