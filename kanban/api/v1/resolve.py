# Copyright 2026 Kanban Platform Contributors
"""Entity resolution endpoint for human-readable references and UUIDs (S11.1)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from types import SimpleNamespace
from typing import Annotated, Final, cast

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: TC002

from kanban.api.deps import (
    PrincipalContext,
    get_principal,
    get_rls_session,
    resolve_scoped_workspace_id,
)
from kanban.api.problems import ProblemException
from kanban.api.timing import timing_floor
from kanban.resolve.service import ResolutionService, ResolvedRef

__all__ = [
    "ResolvedRefResponse",
    "resolve_router",
    "router",
]

router: Final[APIRouter] = APIRouter(tags=["resolve"])
resolve_router: Final[APIRouter] = router
_SERVICE: Final[ResolutionService] = ResolutionService()


class ResolvedRefResponse(BaseModel):
    """Canonical JSON response representing a resolved entity reference."""

    id: uuid.UUID = Field(description="Unique entity identifier (UUIDv7)")
    kind: str = Field(description="Entity kind discriminator")
    key: str = Field(description="Primary human-readable key or handle")
    title: str = Field(description="Display title or name")
    workspace: str | None = Field(
        default=None, description="Workspace slug when resolved across or within workspace"
    )
    canonical_key: str | None = Field(
        default=None, description="Canonical issue key when resolved via legacy alias"
    )


async def _resolve_effective_workspace(
    request: Request,
    session: AsyncSession,
    principal: PrincipalContext,
    workspace: str | None,
) -> tuple[uuid.UUID | None, str | None]:
    """Validate ?workspace= / X-KB-Scope-Workspace without clearing caller_workspace_id."""
    session_factory = getattr(request.app.state, "session_factory", None)
    header_ws = request.headers.get("x-kb-scope-workspace")
    session_info = getattr(session, "info", None)
    header_scoped_id = (
        session_info.get("scoped_workspace_id") if isinstance(session_info, dict) else None
    )

    if workspace is not None and workspace != "":
        ws_req = cast(
            "Request",
            SimpleNamespace(scope={"headers": []}, headers={"x-kb-scope-workspace": workspace}),
        )
        if session_factory is not None:
            query_ws_id = await resolve_scoped_workspace_id(ws_req, principal, session_factory)
        else:
            query_ws_id = principal.workspace_id
        ws_clean = workspace.strip()
        if ws_clean:
            if (
                header_ws
                and isinstance(header_scoped_id, uuid.UUID)
                and query_ws_id != header_scoped_id
            ):
                raise ProblemException(
                    code="WORKSPACE_SCOPE_MISMATCH",
                    status=403,
                    title="Workspace Scope Mismatch",
                    detail="Query workspace parameter does not match X-KB-Scope-Workspace header.",
                )
            return query_ws_id, ws_clean

    if header_ws and header_ws.strip():
        if isinstance(header_scoped_id, uuid.UUID):
            caller_ws_id = header_scoped_id
        elif session_factory is not None:
            caller_ws_id = await resolve_scoped_workspace_id(request, principal, session_factory)
        else:
            caller_ws_id = principal.workspace_id
        return caller_ws_id, header_ws.strip()

    caller_ws_id_opt = None if principal.scope_tier == "global" else principal.workspace_id
    return caller_ws_id_opt, None


@router.get(
    "/resolve",
    response_model=ResolvedRefResponse,
    response_model_exclude_none=True,
    summary="Resolve human-readable reference or UUID to canonical entity identity",
)
async def resolve_entity(  # noqa: PLR0913, PLR0917
    kind: Annotated[
        str,
        Query(description="Entity kind: project, issue, state, user, cycle, module, label, hook"),
    ],
    ref: Annotated[str, Query(description="Human key, handle, or UUID reference")],
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_rls_session)],
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    project: Annotated[
        str | None,
        Query(description="Project key context required for project-scoped kinds"),
    ] = None,
    workspace: Annotated[
        str | None,
        Query(description="Workspace slug or UUID filter to constrain resolution scope"),
    ] = None,
) -> ResolvedRefResponse:
    """Resolve an entity key to UUID and metadata with timing equalization anti-enumeration."""
    service: ResolutionService = getattr(request.app.state, "resolution_service", _SERVICE)
    session_factory = getattr(request.app.state, "session_factory", None)
    session_info = getattr(session, "info", None)
    active_ws_id = (
        session_info.get("scoped_workspace_id") if isinstance(session_info, dict) else None
    )
    rls_ctx = session_info.get("rls_context") if isinstance(session_info, dict) else None

    async with timing_floor(floor_ms=25.0):
        caller_ws_id, ws_ref = await _resolve_effective_workspace(
            request, session, principal, workspace
        )
        if (
            session_factory is not None
            and rls_ctx is not None
            and caller_ws_id is not None
            and isinstance(active_ws_id, uuid.UUID)
            and caller_ws_id != active_ws_id
        ):
            async with session_factory.session(
                replace(rls_ctx, workspace_id=caller_ws_id)
            ) as scoped_session:
                resolved: ResolvedRef = await service.resolve(
                    session=scoped_session,
                    kind=kind,
                    ref=ref,
                    project_ref=project,
                    caller_principal_id=principal.principal_id,
                    caller_workspace_id=caller_ws_id,
                    workspace_ref=ws_ref,
                    credential_boundary=principal.credential_boundary,
                )
        else:
            resolved = await service.resolve(
                session=session,
                kind=kind,
                ref=ref,
                project_ref=project,
                caller_principal_id=principal.principal_id,
                caller_workspace_id=caller_ws_id,
                workspace_ref=ws_ref,
                credential_boundary=principal.credential_boundary,
            )
        if resolved.is_alias or resolved.canonical_key:
            canonical = resolved.canonical_key or resolved.key
            response.headers["X-Kanban-Canonical-Key"] = canonical

        return ResolvedRefResponse(
            id=resolved.id,
            kind=resolved.kind,
            key=resolved.key,
            title=resolved.title,
            workspace=resolved.workspace,
            canonical_key=resolved.canonical_key if resolved.is_alias else None,
        )
