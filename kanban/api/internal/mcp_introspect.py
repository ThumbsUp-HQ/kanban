# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Internal MCP token introspection endpoint (KB-P4-02a, KAN-63, S11.1)."""

from __future__ import annotations

import uuid  # noqa: TC003  # Runtime import required for Pydantic type annotations
from typing import TYPE_CHECKING, Any, Final

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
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


_MAX_INTROSPECT_TOKEN_LEN: Final[int] = 8192
_MAX_INTROSPECT_SURFACE_LEN: Final[int] = 32
_MAX_INTROSPECT_TOOL_NAME_LEN: Final[int] = 128
_MAX_INTROSPECT_TOOL_ARGS_KEYS: Final[int] = 64
_MAX_CAPABILITY_MASK: Final[int] = 255
_ALLOWED_INTERNAL_INTROSPECT_PRINCIPALS: Final[tuple[str, ...]] = ("mcp-gateway",)


def _clamp_capability_mask(raw_mask: object) -> int | None:
    """Clamp capability_mask strictly into 0..255, failing closed to 0 on invalid values."""
    if raw_mask is None:
        return None
    if isinstance(raw_mask, bool) or not isinstance(raw_mask, int):
        return 0
    return max(0, min(raw_mask, _MAX_CAPABILITY_MASK))


class McpIntrospectRequest(BaseModel):
    """Payload for introspecting an MCP bearer token."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(..., min_length=1, max_length=_MAX_INTROSPECT_TOKEN_LEN)
    surface: str | None = Field(default=None, max_length=_MAX_INTROSPECT_SURFACE_LEN)
    consume_call: bool = False
    tool_name: str | None = Field(default=None, max_length=_MAX_INTROSPECT_TOOL_NAME_LEN)
    tool_arguments: dict[str, Any] | None = None
    capability_mask: int | None = None

    @field_validator("capability_mask", mode="before")
    @classmethod
    def _validate_and_clamp_capability_mask(cls, value: object) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            msg = "capability_mask must be an integer"
            raise ValueError(msg)  # noqa: TRY004
        return max(0, min(value, _MAX_CAPABILITY_MASK))

    @field_validator("tool_arguments")
    @classmethod
    def _validate_tool_arguments_bounds(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is not None and len(value) > _MAX_INTROSPECT_TOOL_ARGS_KEYS:
            msg = f"tool_arguments exceeds {_MAX_INTROSPECT_TOOL_ARGS_KEYS} keys"
            raise ValueError(msg)
        return value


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
    capability_mask: int | None = Field(default=None, ge=0, le=_MAX_CAPABILITY_MASK)
    allowed_cidrs: list[str] | None = None
    aal_level: int = Field(default=1, ge=1, le=3)
    minted_aal_level: int | None = Field(default=None, ge=1, le=3)


_MIN_AAL_LEVEL = 1
_AAL2_LEVEL = 2
_MAX_AAL_LEVEL = 3


async def verify_internal_auth(request: Request) -> None:
    """Enforce role-bound internal HMAC signature or verified mTLS client certificate."""
    body_bytes = await request.body()
    verify_internal_service_auth(
        request,
        allowed_principals=_ALLOWED_INTERNAL_INTROSPECT_PRINCIPALS,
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


def _resolve_active_introspect_aal(result: object) -> tuple[int, int | None]:
    """Resolve effective AAL level and verified minted_aal_level for an active token."""
    if not getattr(result, "active", False):
        return _MIN_AAL_LEVEL, None
    minted_aal: int | None = None
    raw_minted = getattr(result, "minted_aal_level", None)
    if (
        isinstance(raw_minted, int)
        and not isinstance(raw_minted, bool)
        and _MIN_AAL_LEVEL <= raw_minted <= _MAX_AAL_LEVEL
    ):
        minted_aal = raw_minted
    raw_aal = getattr(result, "aal_level", None)
    if (
        isinstance(raw_aal, int)
        and not isinstance(raw_aal, bool)
        and _MIN_AAL_LEVEL <= raw_aal <= _MAX_AAL_LEVEL
    ):
        return raw_aal, minted_aal
    if minted_aal is not None:
        eff = minted_aal if getattr(result, "surface", None) == "admin" else _MIN_AAL_LEVEL
        return eff, minted_aal
    boundary = getattr(result, "credential_boundary", None)
    if bool(getattr(boundary, "has_aal2_provenance", False)):
        return _AAL2_LEVEL, minted_aal
    return _MIN_AAL_LEVEL, minted_aal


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
    resolved_aal, minted_aal = _resolve_active_introspect_aal(result)

    eff_cap_mask = _clamp_capability_mask(result.capability_mask)
    if eff_cap_mask is not None and body.capability_mask is not None:
        eff_cap_mask = eff_cap_mask & body.capability_mask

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
        capability_mask=eff_cap_mask,
        allowed_cidrs=result.allowed_cidrs,
        aal_level=resolved_aal,
        minted_aal_level=minted_aal,
    )
