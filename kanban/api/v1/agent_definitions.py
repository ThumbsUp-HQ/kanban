"""REST API router for agent definitions registry (KB-P5-16, S14.2)."""

from __future__ import annotations

import hashlib
import importlib
import inspect
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Annotated, Any, Literal, cast

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from database.models.agent_definition import AgentDefinition
    from database.session import RLSSessionFactory

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from database.session import RLSContext
from kanban.agents.schemas import (
    AgentDefinitionCreate,
    AgentDefinitionPatch,
    AgentDefinitionResponse,
)
from kanban.agents.service import AgentDefinitionService
from kanban.api.deps import PrincipalContext, get_rls_session
from kanban.api.problems import ProblemException, not_found
from kanban.api.timing import timing_floor
from kanban.auth.mfa.policy import AAL2_LEVEL, require_admin_aal2

router = APIRouter(
    tags=["agent-definitions"],
    dependencies=[Depends(require_admin_aal2)],
)

Caller = Annotated[PrincipalContext, Depends(require_admin_aal2)]
Session = Annotated[AsyncSession, Depends(get_rls_session)]


class AgentValidationResponse(BaseModel):
    """Validation report response for an autonomous agent definition."""

    valid: bool
    exit_code: int
    status: str
    command: str
    latency_ms: float
    tokens_in: int
    tokens_out: int
    rendered_context: str
    tool_trace: str
    report_text: str
    tool_calls_count: int = 0
    canary_verified: bool = False
    session_killed_cleanly: bool = False
    error_code: str | None = None
    remediation_hint: str | None = None


def _build_rls_context(principal: PrincipalContext, target_ws_id: uuid.UUID) -> RLSContext:
    user_access_hash = principal.user_access_hash
    if user_access_hash is None:
        scopes_str = ",".join(sorted(principal.token_scopes))
        raw = f"{principal.workspace_id}:{principal.principal_id}:{scopes_str}".encode()
        user_access_hash = hashlib.sha256(raw).digest()

    return RLSContext(
        principal_id=principal.principal_id,
        workspace_id=target_ws_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
        agent_principal_id=principal.agent_principal_id,
        ephemeral_project_id=principal.ephemeral_project_id,
        read_only=principal.read_only or (principal.ephemeral_project_id is not None),
        user_access_hash=user_access_hash,
        credential_boundary=getattr(principal, "credential_boundary", None),
    )


async def _resolve_overridden_session(
    override: Any,  # noqa: ANN401
    request: Request,
    principal: PrincipalContext,
) -> tuple[str, Any, AsyncSession]:
    sig = inspect.signature(override)
    kwargs: dict[str, Any] = {}
    for param_name in sig.parameters:
        if param_name == "request":
            kwargs["request"] = request
        elif param_name in ("principal", "caller"):
            kwargs[param_name] = principal
    raw = override(**kwargs)
    if inspect.isasyncgen(raw):
        sess = await anext(raw)
        return "agen", raw, cast("AsyncSession", sess)
    if hasattr(raw, "__aenter__"):
        sess = await raw.__aenter__()
        return "acm", raw, cast("AsyncSession", sess)
    if inspect.isawaitable(raw):
        sess = await raw
        return "plain", None, cast("AsyncSession", sess)
    return "plain", None, cast("AsyncSession", raw)


@asynccontextmanager
async def _open_overridden_session(
    override: Any,  # noqa: ANN401
    request: Request,
    principal: PrincipalContext,
) -> AsyncIterator[AsyncSession]:
    kind, handle, sess = await _resolve_overridden_session(override, request, principal)
    if kind == "plain":
        yield sess
        return
    try:
        yield sess
    except BaseException as exc:
        if kind == "agen":
            try:
                await handle.athrow(exc)
            except StopAsyncIteration:
                return
        elif kind == "acm":
            await handle.__aexit__(type(exc), exc, exc.__traceback__)
        raise
    else:
        if kind == "agen":
            await anext(handle, None)
        elif kind == "acm":
            await handle.__aexit__(None, None, None)


async def _resolve_target_workspace_id(
    request: Request,
    principal: PrincipalContext,
    session_factory: RLSSessionFactory,
) -> uuid.UUID:
    target_ws_id = principal.workspace_id
    scope_ws = request.headers.get("x-kb-scope-workspace")
    if not scope_ws:
        return target_ws_id

    scope_ws_clean = scope_ws.strip()
    try:
        return uuid.UUID(scope_ws_clean)
    except ValueError:
        lookup_ctx = RLSContext(
            principal_id=principal.principal_id,
            workspace_id=uuid.UUID(int=0),
            token_scopes=("auth",),
            aal_level=1,
        )
        async with session_factory.session(lookup_ctx) as lookup_session:
            res_ws = (
                await lookup_session.execute(
                    text("SELECT resolve_workspace_by_slug_or_id(:ident)"),
                    {"ident": scope_ws_clean},
                )
            ).scalar_one_or_none()
            return res_ws or target_ws_id


@asynccontextmanager
async def _open_rls_session(
    request: Request,
    principal: PrincipalContext,
) -> AsyncIterator[AsyncSession]:
    """Open a short-lived RLS session honoring test Depends(get_rls_session) overrides."""
    override = request.app.dependency_overrides.get(get_rls_session)
    if override is not None:
        async with _open_overridden_session(override, request, principal) as session:
            yield session
        return

    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "RLS session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    target_ws_id = await _resolve_target_workspace_id(request, principal, session_factory)
    if (
        principal.credential_boundary is not None
        and not principal.credential_boundary.allows_workspace(target_ws_id)
    ):
        raise ProblemException(
            code="CREDENTIAL_SCOPE_VIOLATION",
            status=403,
            title="Credential Scope Violation",
            detail=f"Workspace '{target_ws_id}' is outside allowed workspaces.",
        )

    rls_ctx = _build_rls_context(principal, target_ws_id)
    async with session_factory.session(rls_ctx) as session:
        yield session


async def _authorize_validation_caller(
    session: AsyncSession,
    caller: PrincipalContext,
    agent_def: AgentDefinition,
) -> None:
    """Enforce read-only, workspace, credential boundary, and admin role checks."""
    if caller.read_only:
        raise ProblemException(
            code="READ_ONLY_CREDENTIAL",
            status=403,
            title="Read-Only Credential",
            detail="Read-only credentials cannot execute agent validation probes.",
        )
    if agent_def.workspace_id != caller.workspace_id:
        not_found()
    if caller.credential_boundary is not None and not caller.credential_boundary.allows_project(
        agent_def.project_id
    ):
        raise ProblemException(
            code="CREDENTIAL_SCOPE_VIOLATION",
            status=403,
            title="Credential Scope Violation",
            detail=f"Project '{agent_def.project_id}' is outside allowed credential scope.",
        )
    if caller.aal_level < AAL2_LEVEL:
        raise ProblemException(
            code="AAL2_REQUIRED",
            status=403,
            title="AAL2 Authentication Required",
            detail="Administrative routes require multi-factor authentication (AAL2).",
        )
    await AgentDefinitionService.require_admin_role(session, agent_def.project_id)


def _resolve_validation_service(request: Request) -> Any:  # noqa: ANN401
    """Resolve AgentValidationService dynamically without violating module layers."""
    custom = getattr(request.app.state, "agent_validation_service", None)
    if custom is not None:
        return custom
    mod = importlib.import_module("agent.validation.service")
    return mod.AgentValidationService()


async def _run_agent_validation(
    agent: str,
    request: Request,
    caller: PrincipalContext,
) -> AgentValidationResponse:
    """Run 3-phase DB-lock-free canary tool-call validation for an agent definition."""
    service = _resolve_validation_service(request)

    async with _open_rls_session(request, caller) as phase1_session:
        agent_def = await AgentDefinitionService.get_by_ref(phase1_session, caller, agent)
        await _authorize_validation_caller(phase1_session, caller, agent_def)

        if hasattr(service, "prepare") and hasattr(service, "execute_prepared"):
            prepared = await service.prepare(
                agent_def,
                session=phase1_session,
                app_state=request.app.state,
            )
        else:
            outcome = await service.validate(
                agent_def,
                session_opener=lambda: _open_rls_session(request, caller),
                initial_session=phase1_session,
                app_state=request.app.state,
            )
            return AgentValidationResponse.model_validate(outcome, from_attributes=True)

    outcome = await service.execute_prepared(
        prepared,
        session_opener=lambda: _open_rls_session(request, caller),
    )
    return AgentValidationResponse.model_validate(outcome, from_attributes=True)


@router.post(
    "/workspaces/{workspace}/agent-definitions",
    status_code=status.HTTP_201_CREATED,
    response_model=AgentDefinitionResponse,
    summary="Register a new agent definition",
)
async def create_agent_definition(
    workspace: str,
    body: AgentDefinitionCreate,
    caller: Caller,
    session: Session,
    response: Response,
) -> AgentDefinitionResponse:
    """Register a new agent definition and AGENT principal."""
    result = await AgentDefinitionService.create(session, caller, workspace, body)
    await session.commit()
    response.headers["Location"] = f"/api/v1/agent-definitions/{result.id}"
    return result


@router.get(
    "/workspaces/{workspace}/agent-definitions",
    response_model=list[AgentDefinitionResponse],
    summary="List agent definitions in workspace",
)
async def list_agent_definitions(
    workspace: str,
    caller: Caller,
    session: Session,
    project_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[AgentDefinitionResponse]:
    """List all agent definitions in the workspace visible to caller."""
    return await AgentDefinitionService.list_definitions(
        session, caller, workspace, project_id=project_id
    )


@router.get(
    "/agent-definitions/{agent}",
    response_model=AgentDefinitionResponse,
    summary="Get an agent definition",
)
async def get_agent_definition(
    agent: str,
    caller: Caller,
    session: Session,
) -> AgentDefinitionResponse:
    """Retrieve an agent definition by UUID or slug with timing-equalized 404."""
    async with timing_floor(floor_ms=25.0):
        return await AgentDefinitionService.get(session, caller, agent)


@router.patch(
    "/agent-definitions/{agent}",
    response_model=AgentDefinitionResponse,
    summary="Update an agent definition",
)
async def patch_agent_definition(
    agent: str,
    body: AgentDefinitionPatch,
    caller: Caller,
    session: Session,
) -> AgentDefinitionResponse:
    """Update mutable configuration of an existing agent definition."""
    async with timing_floor(floor_ms=25.0):
        result = await AgentDefinitionService.patch(session, caller, agent, body)
        await session.commit()
        return result


@router.delete(
    "/agent-definitions/{agent}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an agent definition",
)
async def delete_agent_definition(
    agent: str,
    caller: Caller,
    session: Session,
) -> Response:
    """Delete an agent definition, returning 409 if referenced by transition hooks."""
    async with timing_floor(floor_ms=25.0):
        await AgentDefinitionService.delete(session, caller, agent)
        await session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/agent-definitions/{agent}:validate",
    response_model=AgentValidationResponse,
    operation_id="validate_agent_definition_colon",
)
@router.post(
    "/agent-definitions/{agent}/validate",
    response_model=AgentValidationResponse,
    operation_id="validate_agent_definition_slash",
)
async def validate_agent_definition(
    agent: str, request: Request, caller: Caller
) -> AgentValidationResponse:
    """Run live canary tool-call validation on an existing agent definition."""
    async with timing_floor(floor_ms=25.0):
        return await _run_agent_validation(agent, request, caller)


admin_router = APIRouter(
    prefix="/admin/agent-definitions",
    tags=["admin-agent-definitions"],
    dependencies=[Depends(require_admin_aal2)],
)
AdminCaller = Annotated[PrincipalContext, Depends(require_admin_aal2)]


@admin_router.get("", response_model=list[AgentDefinitionResponse])
async def admin_list_agent_definitions(
    caller: AdminCaller, session: Session
) -> list[AgentDefinitionResponse]:
    """List agent definitions in caller's workspace under admin authority."""
    return await AgentDefinitionService.list_definitions(session, caller, str(caller.workspace_id))


@admin_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=AgentDefinitionResponse,
)
async def admin_create_agent_definition(
    body: AgentDefinitionCreate,
    caller: AdminCaller,
    session: Session,
    response: Response,
) -> AgentDefinitionResponse:
    """Create a new agent definition in caller's workspace under admin authority."""
    result = await AgentDefinitionService.create(session, caller, str(caller.workspace_id), body)
    await session.commit()
    response.headers["Location"] = f"/api/v1/agent-definitions/{result.id}"
    return result


@admin_router.get("/{agent}", response_model=AgentDefinitionResponse)
async def admin_get_agent_definition(
    agent: str, caller: AdminCaller, session: Session
) -> AgentDefinitionResponse:
    """Retrieve an agent definition under admin authority."""
    return await AgentDefinitionService.get(session, caller, agent)


@admin_router.patch("/{agent}", response_model=AgentDefinitionResponse)
async def admin_patch_agent_definition(
    agent: str,
    body: AgentDefinitionPatch,
    caller: AdminCaller,
    session: Session,
) -> AgentDefinitionResponse:
    """Update an existing agent definition under admin authority."""
    result = await AgentDefinitionService.patch(session, caller, agent, body)
    await session.commit()
    return result


@admin_router.delete("/{agent}", status_code=status.HTTP_204_NO_CONTENT)
async def admin_delete_agent_definition(
    agent: str, caller: AdminCaller, session: Session
) -> Response:
    """Delete an agent definition under admin authority."""
    await AgentDefinitionService.delete(session, caller, agent)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.post(
    "/{agent}:validate",
    response_model=AgentValidationResponse,
    operation_id="admin_validate_agent_definition_colon",
)
@admin_router.post(
    "/{agent}/validate",
    response_model=AgentValidationResponse,
    operation_id="admin_validate_agent_definition_slash",
)
async def admin_validate_agent_definition(
    agent: str, request: Request, caller: AdminCaller
) -> AgentValidationResponse:
    """Run live canary tool-call validation under admin authority."""
    async with timing_floor(floor_ms=25.0):
        return await _run_agent_validation(agent, request, caller)


router.include_router(admin_router)
