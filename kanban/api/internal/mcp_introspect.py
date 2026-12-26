# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Internal MCP token introspection endpoint (KB-P4-02a, KAN-63, S11.1)."""

from __future__ import annotations

import uuid  # noqa: TC003  # Runtime import required for Pydantic type annotations
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
)

from kanban.security.mcp_keys import introspect_subject_token
from kanban.security.service_auth import verify_internal_service_auth
from kanban.security.validation_mcp_tokens import VALIDATION_TOKEN_PREFIX

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

router = APIRouter(tags=["internal-mcp"])


class McpIntrospectRequest(BaseModel):
    """Payload for introspecting an MCP bearer token."""

    model_config = ConfigDict(extra="ignore")

    token: str
    surface: str | None = None
    consume_call: bool = False
    tool_name: str | None = None
    tool_arguments: dict[str, Any] | None = None


class McpIntrospectResponse(BaseModel):
    """Introspection result payload conforming to S11.1 and S14.3."""

    model_config = ConfigDict(extra="ignore")

    active: bool
    key_id: uuid.UUID | None = None
    principal_id: uuid.UUID | None = None
    agent_principal_id: uuid.UUID | None = None
    workspace_id: uuid.UUID | None = None
    workspace_slug: str | None = None
    project_id: uuid.UUID | None = None
    execution_id: uuid.UUID | None = None
    surface: str | None = None
    scopes: list[str] | None = None
    token_kind: str | None = None
    reason: str | None = None
    allowed_projects: list[uuid.UUID] | None = None
    allowed_project_keys: list[str] | None = None
    allowed_tools: list[str] | None = None
    disabled_tools: list[str] | None = None
    calls_used: int | None = None
    max_calls: int | None = None
    expires_at: str | None = None
    owner_kind: str | None = None
    scope_tier: str | None = None
    allowed_workspace_ids: list[uuid.UUID] | None = None
    allowed_project_ids: list[uuid.UUID] | None = None
    capability_mask: int | None = None
    allowed_cidrs: list[str] | None = None
    aal_level: int = Field(default=1, ge=1, le=3)


_MIN_AAL_LEVEL = 1
_AAL2_LEVEL = 2
_MAX_AAL_LEVEL = 3


async def verify_internal_auth(request: Request) -> None:
    """Enforce role-bound internal HMAC signature or verified mTLS client certificate."""
    body_bytes = await request.body()
    verify_internal_service_auth(
        request,
        allowed_principals=("mcp-gateway", "agent-runtime", "kanban-api"),
        body_bytes=body_bytes,
    )


async def get_internal_session(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """Yield database session for internal introspection."""
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory not configured on app.state"
        raise RuntimeError(msg)

    async with session_factory.sessionmaker() as session:
        session.info["rls_bound"] = True
        yield session


@router.post(
    "/internal/v1/mcp/introspect",
    response_model=McpIntrospectResponse,
    summary="Introspect MCP bearer token",
    dependencies=[Depends(verify_internal_auth)],
)
@router.post(
    "/internal/mcp/introspect",
    response_model=McpIntrospectResponse,
    include_in_schema=False,
    dependencies=[Depends(verify_internal_auth)],
)
async def introspect_token(
    request: Request,
    body: McpIntrospectRequest,
) -> McpIntrospectResponse:
    """Introspect bearer token digest against database or validation store."""
    return await _introspect_token_impl(request, body)


# Multi-container (internal_hmac) surface: mcp-server reaches kanban-api over app_net at
# POST /api/v1/internal/mcp/introspect. Hidden from OpenAPI (include_in_schema=False) so the
# public schema path/operation/schema counts stay frozen; blocked externally by Caddy.
mcp_introspect_router = APIRouter(
    prefix="/internal/mcp",
    tags=["internal-mcp"],
    include_in_schema=False,
)


@mcp_introspect_router.post(
    "/introspect",
    response_model=McpIntrospectResponse,
    include_in_schema=False,
    dependencies=[Depends(verify_internal_auth)],
)
async def introspect_token_v1_mounted(
    request: Request,
    body: McpIntrospectRequest,
) -> McpIntrospectResponse:
    """Introspect bearer token via the /api/v1/internal/mcp/introspect mount."""
    return await _introspect_token_impl(request, body)


async def _introspect_token_impl(
    request: Request,
    body: McpIntrospectRequest,
) -> McpIntrospectResponse:
    """Shared introspection implementation for both internal route mounts."""
    if body.token.startswith(VALIDATION_TOKEN_PREFIX):
        result = await introspect_subject_token(
            None,
            token=body.token,
            surface=body.surface,
            consume_call=body.consume_call,
            tool_name=body.tool_name,
            tool_arguments=body.tool_arguments,
        )
    else:
        session_gen = get_internal_session(request)
        session: AsyncSession = await anext(session_gen)
        try:
            result = await introspect_subject_token(
                session,
                token=body.token,
                surface=body.surface,
                consume_call=body.consume_call,
                tool_name=body.tool_name,
                tool_arguments=body.tool_arguments,
            )
            if body.consume_call:
                sf = getattr(request.app.state, "session_factory", None)
                engine = getattr(sf, "_engine", None) if sf is not None else None
                if isinstance(engine, AsyncEngine):
                    await session.commit()
        finally:
            await session_gen.aclose()

    expires_str = None
    if result.expires_at is not None:
        expires_str = (
            result.expires_at.isoformat()
            if hasattr(result.expires_at, "isoformat")
            else str(result.expires_at)
        )
    resolved_aal = _MIN_AAL_LEVEL
    if result.active:
        raw_aal = getattr(result, "aal_level", None)
        if (
            isinstance(raw_aal, int)
            and not isinstance(raw_aal, bool)
            and _MIN_AAL_LEVEL <= raw_aal <= _MAX_AAL_LEVEL
        ):
            resolved_aal = raw_aal
        else:
            boundary = getattr(result, "credential_boundary", None)
            has_aal2 = bool(getattr(boundary, "has_aal2_provenance", False))
            if has_aal2 or (
                result.surface == "admin" and result.token_kind == "api_key"  # noqa: S105
            ):
                resolved_aal = _AAL2_LEVEL
    return McpIntrospectResponse(
        active=result.active,
        key_id=result.key_id,
        principal_id=result.principal_id,
        agent_principal_id=result.agent_principal_id,
        workspace_id=result.workspace_id,
        workspace_slug=result.workspace_slug,
        project_id=result.project_id,
        execution_id=result.execution_id,
        surface=result.surface,
        scopes=result.scopes,
        token_kind=result.token_kind,
        reason=result.reason,
        allowed_projects=result.allowed_projects,
        allowed_project_keys=result.allowed_project_keys,
        allowed_tools=result.allowed_tools,
        disabled_tools=result.disabled_tools,
        calls_used=result.calls_used,
        max_calls=result.max_calls,
        expires_at=expires_str,
        owner_kind=result.owner_kind,
        scope_tier=result.scope_tier,
        allowed_workspace_ids=result.allowed_workspace_ids,
        allowed_project_ids=result.allowed_project_ids,
        capability_mask=result.capability_mask,
        allowed_cidrs=result.allowed_cidrs,
        aal_level=resolved_aal,
    )
