# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Workspaces listing, creation, and switching API endpoints (KB-UX-05, S1.1, S3.3)."""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import TYPE_CHECKING, Annotated, Literal, Protocol, Self

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: TC002  # FastAPI dependency
from starlette.responses import JSONResponse

from database.models.spine import Workspace
from database.models.workspace_settings import WorkspaceSettings
from database.session import RLSContext
from kanban.admin import principal_service
from kanban.api.deps import PrincipalContext, get_principal, get_rls_session
from kanban.api.problems import FieldError, ProblemException, not_found
from kanban.api.timing import timing_floor
from kanban.api.v1.admin.workspace_settings import (
    WorkspaceSettingsResponse,
    WorkspaceSettingsUpdate,
    _get_or_create_settings,
    build_workspace_settings_response,
    resolve_effective_workspace_name,
)
from kanban.api.v1.schemas.features import WorkspaceFeatures
from kanban.attachments.storage import BlobStorageError
from kanban.auth.mfa.policy import (
    ADMIN_AAL2_MAX_AGE_SECONDS,
    require_aal2,
    require_admin_aal2,
)
from kanban.auth.sessions.cookies import (
    FALLBACK_SESSION_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    allow_insecure_http_cookies,
    attach_session_and_csrf_cookies,
    build_clear_fallback_cookie_header,
    extract_session_cookie,
)
from kanban.auth.sessions.csrf import (
    FALLBACK_CSRF_COOKIE_NAME,
    build_clear_fallback_csrf_cookie_header,
)
from kanban.security.granular_permissions import (
    GranularPermission,
    evaluate_granular_permissions,
    require_permissions,
)
from kanban.security.ratelimit import ATTACHMENT_UPLOAD_PRINCIPAL, WORKSPACE_CREATE_PRINCIPAL
from kanban.security.ratelimit.decorator import rate_limited
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.entity_icons import (
    build_entity_icon_url,
    build_icon_response,
    coerce_icon_type,
    get_blob_store,
    parse_icon_upload,
    process_and_store_icon,
    read_icon_stream,
    resolve_icon_fields,
)
from kanban.services.features import (
    apply_workspace_features_patch,
    parse_workspace_features,
    workspace_features_to_json,
)
from kanban.services.query_filter import build_ilike_substring_pattern

if TYPE_CHECKING:
    from kanban.auth.sessions.service import SessionService

logger = logging.getLogger(__name__)

SLUG_REGEX = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
MAX_WORKSPACE_NAME_LEN = 200

# Lower rank wins when one workspace is reachable through several role bindings.
_ROLE_PRECEDENCE: dict[str, int] = {
    "SERVER_ADMIN": 0,
    "WORKSPACE_ADMIN": 1,
    "PROJECT_ADMIN": 2,
    "WORKSPACE_MEMBER": 3,
    "MEMBER": 3,
    "VIEWER": 4,
    "WORKSPACE_GUEST": 5,
}
_UNKNOWN_ROLE_RANK = 6

if TYPE_CHECKING:
    from collections.abc import Mapping

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


class WorkspaceResponse(BaseModel):
    """Workspace metadata descriptor."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    slug: str
    is_current: bool = False
    role: str | None = None
    icon_type: Literal["letters", "emoji", "image"] = "letters"
    icon_emoji: str | None = None
    icon_url: str | None = None
    features: WorkspaceFeatures = Field(default_factory=WorkspaceFeatures)


class CreateWorkspaceRequest(BaseModel):
    """Payload for creating a new tenant workspace."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        ...,
        min_length=1,
        max_length=MAX_WORKSPACE_NAME_LEN,
        description="Workspace display name",
    )
    slug: str = Field(
        ...,
        min_length=2,
        max_length=63,
        description="Lowercase URL-safe slug (^[a-z0-9][a-z0-9-]{1,62}$)",
    )
    icon_type: Literal["letters", "emoji"] | None = Field(
        default=None,
        description="Optional icon mode ('letters' or 'emoji')",
    )
    icon_emoji: str | None = Field(
        default=None,
        description="Single grapheme emoji when icon_type is 'emoji'",
    )

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        """Validate trimmed name length."""
        trimmed = v.strip()
        if not (1 <= len(trimmed) <= MAX_WORKSPACE_NAME_LEN):
            msg = f"name must be between 1 and {MAX_WORKSPACE_NAME_LEN} characters"
            raise ValueError(msg)
        return trimmed

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, v: str) -> str:
        """Validate lowercase URL-safe slug matching regex."""
        cleaned = v.strip().lower()
        if not SLUG_REGEX.match(cleaned):
            msg = "slug must match ^[a-z0-9][a-z0-9-]{1,62}$"
            raise ValueError(msg)
        return cleaned


class SwitchWorkspaceResponse(BaseModel):
    """Result of switching active workspace session."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: uuid.UUID
    status: str = "switched"
    csrf_token: str | None = None


class _WorkspaceRow(Protocol):
    """Minimal workspace row shape returned by SQL queries."""

    id: uuid.UUID
    name: str
    slug: str


def _role_rank(role: str | None) -> int:
    """Return role precedence rank (lower is stronger); unknown or missing roles rank last."""
    return _ROLE_PRECEDENCE.get(role or "", _UNKNOWN_ROLE_RANK)


def _dedupe_workspace_responses(items: list[WorkspaceResponse]) -> list[WorkspaceResponse]:
    """Collapse duplicate workspace ids, keeping the highest-precedence role.

    Output is ordered by ``name ASC, slug ASC, id ASC`` so ``[:limit]`` is deterministic.
    """
    best: dict[uuid.UUID, WorkspaceResponse] = {}
    for item in items:
        current = best.get(item.id)
        if current is None or _role_rank(item.role) < _role_rank(current.role):
            best[item.id] = item
    return sorted(best.values(), key=lambda w: (w.name, w.slug, str(w.id)))


def _coerce_workspace_features(raw: object) -> WorkspaceFeatures:
    """Coerce SQL JSONB dict or JSON string into ``WorkspaceFeatures``."""
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        return parse_workspace_features(parsed if isinstance(parsed, dict) else None)
    if isinstance(raw, dict):
        return parse_workspace_features(raw)
    return WorkspaceFeatures()


def _row_to_workspace_response(
    row: _WorkspaceRow,
    *,
    is_current: bool,
    role: str | None = None,
) -> WorkspaceResponse:
    """Build a ``WorkspaceResponse`` from a workspace DB row."""
    ws_id = row.id
    icon_type = coerce_icon_type(getattr(row, "icon_type", "letters"))
    return WorkspaceResponse(
        id=ws_id,
        name=row.name,
        slug=row.slug,
        is_current=is_current,
        role=role,
        icon_type=icon_type,
        icon_emoji=getattr(row, "icon_emoji", None),
        icon_url=build_entity_icon_url(
            "workspaces",
            ws_id,
            icon_type,
            getattr(row, "icon_sha256", None),
        ),
        features=_coerce_workspace_features(getattr(row, "features_json", None)),
    )


async def _fetch_current_workspace_row(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    pattern: str | None,
) -> _WorkspaceRow | None:
    """Fetch current workspace row when present and matching optional ``pattern``."""
    sql = (
        "SELECT w.id, w.name, w.slug, w.icon_type, w.icon_emoji, w.icon_sha256, ws.features_json "
        "FROM workspaces w "
        "LEFT JOIN workspace_settings ws ON ws.workspace_id = w.id "
        "WHERE w.id = :ws_id"
    )
    params: dict[str, object] = {"ws_id": workspace_id}
    if pattern is not None:
        sql += " AND (w.name ILIKE :pat ESCAPE '\\' OR w.slug ILIKE :pat ESCAPE '\\')"
        params["pat"] = pattern
    return (await session.execute(text(sql), params)).first()


async def _principal_icon_rate_key(request: Request) -> list[str]:
    """Extract authenticated principal ID for icon upload/delete rate limiting."""
    caller = await get_principal(request)
    return [str(caller.principal_id)]


@router.get(
    "",
    response_model=list[WorkspaceResponse],
    summary="List available workspaces for caller",
)
async def list_workspaces_endpoint(
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
    request: Request,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[WorkspaceResponse]:
    """List all workspaces accessible to the authenticated principal."""
    pattern = build_ilike_substring_pattern(q)
    boundary = caller.credential_boundary
    current_allowed = boundary is None or boundary.allows_workspace(caller.workspace_id)
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        if not current_allowed or limit <= 0:
            return []
        row = await _fetch_current_workspace_row(session, caller.workspace_id, pattern)
        return [_row_to_workspace_response(row, is_current=True)] if row else []

    list_sql = (
        "SELECT id, name, slug, role, icon_type, icon_emoji, icon_sha256, features_json "
        "FROM kb_auth_list_user_workspaces(:p_id)"
    )
    list_params: dict[str, object] = {"p_id": caller.principal_id}
    if pattern is not None:
        list_sql += " WHERE (name ILIKE :pat ESCAPE '\\' OR slug ILIKE :pat ESCAPE '\\')"
        list_params["pat"] = pattern
    list_sql += " ORDER BY name ASC, slug ASC, id ASC"

    res = await session.execute(text(list_sql), list_params)
    workspaces: list[WorkspaceResponse] = [
        _row_to_workspace_response(
            row,
            is_current=(row.id == caller.workspace_id),
            role=row.role,
        )
        for row in res.fetchall()
        if boundary is None or boundary.allows_workspace(row.id)
    ]

    found_ids = {w.id for w in workspaces}
    if caller.workspace_id not in found_ids and current_allowed:
        curr_row = await _fetch_current_workspace_row(session, caller.workspace_id, pattern)
        if curr_row:
            workspaces.append(_row_to_workspace_response(curr_row, is_current=True, role=None))

    return _dedupe_workspace_responses(workspaces)[:limit]


async def _require_workspace_create_aal2(
    request: Request,
    caller: PrincipalContext,
    session: AsyncSession,
) -> None:
    """Enforce AAL2 for workspace creation across admin and custom RBAC principals."""
    admin_check = await session.execute(
        text(
            "SELECT app_principal_has_role("
            "  NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']"
            ")"
        )
    )
    if bool(admin_check.scalar_one()):
        await require_admin_aal2(request, caller)
        return
    if caller.is_mcp_credential or caller.credential_boundary is not None:
        boundary = caller.credential_boundary
        if (
            boundary is None
            or boundary.surface != "admin"
            or not getattr(boundary, "has_aal2_provenance", False)
        ):
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=status.HTTP_403_FORBIDDEN,
                title="AAL2 Authentication Required",
                detail=(
                    "Administrative routes require multi-factor authentication (AAL2) "
                    "or an admin API key with verified provenance."
                ),
            )
    await require_aal2(max_age_seconds=900)(request, caller)


@router.post(
    "",
    response_model=WorkspaceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new workspace and bind creator as WORKSPACE_ADMIN",
    dependencies=[
        Depends(rate_limited(WORKSPACE_CREATE_PRINCIPAL, key_func=_principal_icon_rate_key))
    ],
)
async def create_workspace_endpoint(
    body: CreateWorkspaceRequest,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
    request: Request,
) -> WorkspaceResponse:
    """Create a new workspace, auto-initialize settings, and assign WORKSPACE_ADMIN."""
    await require_permissions(
        session, caller, caller.workspace_id, {GranularPermission.WORKSPACE_CREATE.value}
    )
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        raise ProblemException(
            code="INTERNAL_ERROR",
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            title="Internal Server Error",
            detail="Session factory is not available.",
        )
    await _require_workspace_create_aal2(request, caller, session)
    icon_type, icon_emoji, _ = resolve_icon_fields(
        body.icon_type,
        body.icon_emoji,
        fields_set=body.model_fields_set,
    )
    try:
        res = (
            await session.execute(
                text(
                    "SELECT workspace_id, principal_id "
                    "FROM kb_auth_create_workspace(:name, :slug, :p_id, :icon_type, :icon_emoji)"
                ),
                {
                    "name": body.name,
                    "slug": body.slug,
                    "p_id": caller.principal_id,
                    "icon_type": icon_type,
                    "icon_emoji": icon_emoji,
                },
            )
        ).first()
        await session.commit()
    except Exception as exc:
        err_msg = str(exc)
        if "WORKSPACE_SLUG_CONFLICT" in err_msg or "23505" in err_msg:
            raise ProblemException(
                code="WORKSPACE_SLUG_CONFLICT",
                status=status.HTTP_409_CONFLICT,
                title="Workspace Slug Conflict",
                detail=f"Workspace slug '{body.slug}' is already taken.",
            ) from exc
        raise

    new_ws_id = res.workspace_id if res else uuid.uuid4()
    return WorkspaceResponse(
        id=new_ws_id,
        name=body.name,
        slug=body.slug,
        is_current=False,
        role="WORKSPACE_ADMIN",
        icon_type=icon_type,  # type: ignore[arg-type]
        icon_emoji=icon_emoji,
        icon_url=None,
    )


async def _execute_workspace_switch_proc(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> uuid.UUID:
    """Execute kb_auth_switch_workspace procedure and handle error codes."""
    try:
        res = (
            await session.execute(
                text(
                    "SELECT workspace_id, principal_id FROM kb_auth_switch_workspace(:ws_id, :p_id)"
                ),
                {"ws_id": workspace_id, "p_id": principal_id},
            )
        ).first()
    except Exception as exc:
        err_msg = str(exc)
        if (
            "WORKSPACE_NOT_FOUND" in err_msg
            or "P0002" in err_msg
            or "FORBIDDEN" in err_msg
            or "42501" in err_msg
        ):
            raise ProblemException(
                code="WORKSPACE_NOT_FOUND",
                status=status.HTTP_404_NOT_FOUND,
                title="Workspace Not Found",
                detail="Workspace not found.",
            ) from exc
        raise

    if not res:
        raise ProblemException(
            code="WORKSPACE_NOT_FOUND",
            status=status.HTTP_404_NOT_FOUND,
            title="Workspace Not Found",
            detail="Workspace not found.",
        )
    val = res.principal_id
    if isinstance(val, uuid.UUID):
        return val
    return uuid.UUID(str(val))


@router.post(
    "/{workspace_id}/switch",
    response_model=SwitchWorkspaceResponse,
    summary="Switch active workspace session",
)
async def switch_workspace_endpoint(
    workspace_id: uuid.UUID,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
    request: Request,
) -> Response:
    """Switch caller's active session to the target workspace."""
    async with timing_floor(floor_ms=25.0):
        if caller.session_id is None:
            raise ProblemException(
                code="SESSION_REQUIRED",
                status=status.HTTP_401_UNAUTHORIZED,
                title="Session Required",
                detail="Workspace switching requires an active browser session.",
            )

        session_factory = getattr(request.app.state, "session_factory", None)
        if session_factory is None:
            raise ProblemException(
                code="INTERNAL_ERROR",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                title="Internal Server Error",
                detail="Session factory is not available.",
            )

        target_principal_id = await _execute_workspace_switch_proc(
            session, workspace_id, caller.principal_id
        )

        session_service: SessionService | None = getattr(request.app.state, "session_service", None)
        if session_service is not None:
            cookie_hdr = request.headers.get("cookie")
            existing_sess = (
                extract_session_cookie(cookie_hdr, request=request)
                or request.cookies.get(SESSION_COOKIE_NAME)
                or (
                    request.cookies.get(FALLBACK_SESSION_COOKIE_NAME)
                    if allow_insecure_http_cookies(request)
                    else None
                )
            )
            orig_session = getattr(request.state, "user_session", None)
            try:
                issued = await session_service.rotate_for_workspace_switch(
                    session,
                    target_principal_id=target_principal_id,
                    target_workspace_id=workspace_id,
                    old_session_id=caller.session_id,
                    existing_cookie=existing_sess,
                    originating_session=orig_session,
                )
            except ValueError as exc:
                raise ProblemException(
                    code="SESSION_EXPIRED",
                    status=status.HTTP_401_UNAUTHORIZED,
                    title="Session Expired",
                    detail=str(exc),
                ) from exc

            await session.commit()

            response = JSONResponse(
                content={
                    "workspace_id": str(workspace_id),
                    "status": "switched",
                    "csrf_token": issued.csrf_token,
                }
            )
            attach_session_and_csrf_cookies(
                response,
                request,
                issued,
                issued.csrf_token,
                persistent=issued.is_persistent,
            )
            if not allow_insecure_http_cookies(request):
                if FALLBACK_SESSION_COOKIE_NAME in request.cookies:
                    response.raw_headers.append(
                        (b"set-cookie", build_clear_fallback_cookie_header().encode("latin-1"))
                    )
                if FALLBACK_CSRF_COOKIE_NAME in request.cookies:
                    response.raw_headers.append(
                        (b"set-cookie", build_clear_fallback_csrf_cookie_header().encode("latin-1"))
                    )
            return response

        return JSONResponse(
            content={
                "workspace_id": str(workspace_id),
                "status": "switched",
            }
        )


async def _require_custom_rbac_aal2(
    request: Request,
    caller: PrincipalContext,
    session: AsyncSession,
) -> None:
    """Enforce AAL2 + MFA enrollment parity for custom-RBAC workspace admin permissions."""
    if caller.is_mcp_credential or caller.credential_boundary is not None:
        boundary = caller.credential_boundary
        if (
            boundary is None
            or boundary.surface != "admin"
            or not getattr(boundary, "has_aal2_provenance", False)
        ):
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=403,
                title="AAL2 Authentication Required",
                detail=(
                    "Administrative routes require multi-factor authentication (AAL2) "
                    "or an admin API key with verified provenance."
                ),
            )
    else:
        status_row = (
            (
                await session.execute(
                    text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
                    {"p_id": caller.principal_id},
                )
            )
            .mappings()
            .first()
        )
        has_active_totp = bool(status_row["has_active_totp"]) if status_row else False
        unused_codes = int(status_row["unused_recovery_codes"]) if status_row else 0
        has_webauthn = (
            int(status_row["webauthn_credential_count"]) > 0
            if status_row and "webauthn_credential_count" in status_row
            else False
        )
        if not has_active_totp and unused_codes == 0 and not has_webauthn:
            raise ProblemException(
                code="MFA_ENROLLMENT_REQUIRED",
                status=403,
                title="MFA Enrollment Required",
                detail="Administrators must enroll and confirm a second authentication factor.",
            )

    await require_aal2(max_age_seconds=ADMIN_AAL2_MAX_AGE_SECONDS)(request, caller)


async def _require_workspace_admin_aal2(
    workspace_id: uuid.UUID,
    request: Request,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> None:
    """Enforce AAL2 for built-in admins or custom-RBAC workspace admin permissions."""
    target_id = (
        caller.workspace_id if str(workspace_id) == str(caller.workspace_id) else workspace_id
    )
    is_server_admin = bool(
        (
            await session.execute(
                text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            )
        ).scalar_one()
    )
    is_active_ws_admin = bool(
        target_id == caller.workspace_id
        and (
            await session.execute(
                text(
                    "SELECT app_principal_has_role("
                    "  NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']"
                    ")"
                )
            )
        ).scalar_one()
    )
    if is_server_admin or is_active_ws_admin:
        await require_admin_aal2(request, caller)
        return

    perms = await evaluate_granular_permissions(session, caller, target_id)
    if perms & {
        GranularPermission.WORKSPACE_EDIT_SETTINGS.value,
        GranularPermission.WORKSPACE_MANAGE_MEMBERS.value,
    }:
        await _require_custom_rbac_aal2(request, caller, session)


class UpdateWorkspaceRequest(BaseModel):
    """Payload for updating workspace name, slug, or icon."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_WORKSPACE_NAME_LEN,
        description="Updated workspace display name",
    )
    slug: str | None = Field(
        default=None,
        min_length=2,
        max_length=63,
        description="Updated lowercase URL-safe slug",
    )
    icon_type: Literal["letters", "emoji"] | None = Field(
        default=None,
        description="Updated icon mode ('letters' or 'emoji')",
    )
    icon_emoji: str | None = Field(
        default=None,
        description="Updated single grapheme emoji when icon_type is 'emoji'",
    )


@router.patch(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    summary="Update workspace name or slug",
    dependencies=[Depends(_require_workspace_admin_aal2)],
)
async def update_workspace_endpoint(
    workspace_id: uuid.UUID,
    body: UpdateWorkspaceRequest,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> WorkspaceResponse:
    """Update workspace name or slug. Requires WORKSPACE_ADMIN or SERVER_ADMIN."""
    target_id = (
        caller.workspace_id if str(workspace_id) == str(caller.workspace_id) else workspace_id
    )
    await require_permissions(
        session,
        caller,
        target_id,
        {GranularPermission.WORKSPACE_EDIT_SETTINGS.value},
        error_code="INSUFFICIENT_CAPABILITY",
    )
    ws_stmt = select(Workspace).where(Workspace.id == target_id)
    ws = (await session.execute(ws_stmt)).scalar_one_or_none()
    if ws is None:
        raise ProblemException(
            code="NOT_FOUND",
            status=status.HTTP_404_NOT_FOUND,
            title="Not Found",
            detail="Workspace not found.",
        )

    if body.name is not None:
        cleaned_name = body.name.strip()
        if not (1 <= len(cleaned_name) <= MAX_WORKSPACE_NAME_LEN):
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Validation Failed",
                detail=f"name must be between 1 and {MAX_WORKSPACE_NAME_LEN} characters.",
            )
        ws.name = cleaned_name

    if body.slug is not None:
        cleaned_slug = body.slug.strip().lower()
        if not SLUG_REGEX.match(cleaned_slug):
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Validation Failed",
                detail="slug must match ^[a-z0-9][a-z0-9-]{1,62}$",
            )
        if cleaned_slug != ws.slug:
            existing_ws_id = (
                await session.execute(
                    text("SELECT resolve_workspace_by_slug_or_id(:ident)"),
                    {"ident": cleaned_slug},
                )
            ).scalar_one_or_none()
            if existing_ws_id is not None and str(existing_ws_id) != str(target_id):
                raise ProblemException(
                    code="WORKSPACE_SLUG_CONFLICT",
                    status=status.HTTP_409_CONFLICT,
                    title="Workspace Slug Conflict",
                    detail=f"Workspace slug '{cleaned_slug}' is already taken.",
                )
            ws.slug = cleaned_slug

    new_icon_type, new_icon_emoji, icon_changed = resolve_icon_fields(
        body.icon_type,
        body.icon_emoji,
        current_icon_type=ws.icon_type,
        current_icon_emoji=ws.icon_emoji,
        fields_set=body.model_fields_set,
    )
    if icon_changed:
        ws.icon_type = new_icon_type
        ws.icon_emoji = new_icon_emoji
        ws.icon_storage_key = None
        ws.icon_content_type = None
        ws.icon_sha256 = None

    await session.flush()
    if icon_changed:
        icon_event = (
            ActivityEventType.WORKSPACE_ICON_REMOVED
            if ws.icon_type == "letters"
            else ActivityEventType.WORKSPACE_ICON_UPDATED
        )
        await record_activity(
            session,
            workspace_id=ws.id,
            actor_principal_id=caller.principal_id,
            event_type=icon_event,
            payload={"icon_type": ws.icon_type, "icon_emoji": ws.icon_emoji},
        )
    ws_features_raw = (
        await session.execute(
            select(WorkspaceSettings.features_json).where(WorkspaceSettings.workspace_id == ws.id)
        )
    ).scalar_one_or_none()
    await session.commit()
    return WorkspaceResponse(
        id=ws.id,
        name=ws.name,
        slug=ws.slug,
        is_current=(ws.id == caller.workspace_id),
        role="WORKSPACE_ADMIN",
        icon_type=ws.icon_type,  # type: ignore[arg-type]
        icon_emoji=ws.icon_emoji,
        icon_url=build_entity_icon_url("workspaces", ws.id, ws.icon_type, ws.icon_sha256),
        features=parse_workspace_features(ws_features_raw),
    )


class WorkspaceRoleBindingRequest(BaseModel):
    """Schema for workspace-scoped role binding accepting both role and role_name."""

    model_config = ConfigDict(extra="ignore")

    principal_id: uuid.UUID = Field(
        description="Target principal UUID receiving the role assignment"
    )
    role: str | None = Field(default=None)
    role_name: str | None = Field(default=None)
    scope_type: Literal["server", "workspace", "project"] = "workspace"
    scope_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def resolve_role_field(self) -> Self:
        """Resolve role from role or role_name."""
        resolved = self.role or self.role_name
        if not resolved:
            msg = "role or role_name is required"
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Validation Failed",
                detail=msg,
                errors=[FieldError(path="role", message=msg)],
            )
        self.role = resolved
        self.role_name = resolved
        return self


@router.post(
    "/{workspace_id}/role-bindings",
    summary="Bind RBAC role to principal in workspace",
    dependencies=[Depends(_require_workspace_admin_aal2)],
)
async def bind_workspace_role_endpoint(
    workspace_id: uuid.UUID,
    body: WorkspaceRoleBindingRequest,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> dict[str, object]:
    """Bind role to principal at workspace scope."""
    await require_permissions(
        session,
        caller,
        workspace_id,
        {GranularPermission.WORKSPACE_MANAGE_MEMBERS.value},
        error_code="INSUFFICIENT_CAPABILITY",
    )
    res = await principal_service.bind_role(
        session,
        workspace_id,
        caller.principal_id,
        principal_id=body.principal_id,
        role_name=body.role,  # type: ignore[arg-type]
        scope_type=body.scope_type,
        project_id=body.scope_id,
    )
    await session.commit()
    return res


@router.delete(
    "/{workspace_id}/role-bindings",
    summary="Unbind RBAC role from principal in workspace",
    dependencies=[Depends(_require_workspace_admin_aal2)],
)
async def unbind_workspace_role_endpoint(
    workspace_id: uuid.UUID,
    body: WorkspaceRoleBindingRequest,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> dict[str, object]:
    """Unbind role from principal at workspace scope."""
    await require_permissions(
        session,
        caller,
        workspace_id,
        {GranularPermission.WORKSPACE_MANAGE_MEMBERS.value},
        error_code="INSUFFICIENT_CAPABILITY",
    )
    res = await principal_service.unbind_role(
        session,
        workspace_id,
        caller.principal_id,
        principal_id=body.principal_id,
        role_name=body.role,  # type: ignore[arg-type]
        scope_type=body.scope_type,
        project_id=body.scope_id,
    )
    await session.commit()
    return res


async def _resolve_authorized_settings_ws_id(
    workspace_ref: str,
    caller: PrincipalContext,
    session: AsyncSession,
) -> uuid.UUID:
    """Resolve workspace_ref in caller scope with timing_floor and uniform 404."""
    async with timing_floor(floor_ms=25.0):
        if workspace_ref.strip().lower() == "current":
            ws_id: uuid.UUID | None = caller.workspace_id
        else:
            ws_res = await session.execute(
                text("SELECT resolve_workspace_by_slug_or_id(:ident)"),
                {"ident": workspace_ref},
            )
            raw_ws_id = ws_res.scalar_one_or_none()
            ws_id = (
                raw_ws_id
                if isinstance(raw_ws_id, uuid.UUID) or raw_ws_id is None
                else uuid.UUID(str(raw_ws_id))
            )

        is_server_admin = bool(
            (
                await session.execute(
                    text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
                )
            ).scalar_one()
        )
        if not ws_id or (not is_server_admin and ws_id != caller.workspace_id):
            raise ProblemException(
                code="WORKSPACE_NOT_FOUND",
                status=status.HTTP_404_NOT_FOUND,
                title="Workspace Not Found",
                detail=f"Workspace '{workspace_ref}' not found.",
            )

        admin_check = await session.execute(
            text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])")
        )
        if not bool(admin_check.scalar_one()):
            raise ProblemException(
                code="INSUFFICIENT_CAPABILITY",
                status=status.HTTP_403_FORBIDDEN,
                title="Insufficient Capability",
                detail="Operation requires SERVER_ADMIN or WORKSPACE_ADMIN role.",
            )
        return ws_id


@router.get(
    "/{workspace_ref}/settings",
    response_model=WorkspaceSettingsResponse,
    summary="Get workspace settings by workspace slug or ID",
)
async def get_workspace_settings_by_ref(
    workspace_ref: str,
    request: Request,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> WorkspaceSettingsResponse:
    """Retrieve workspace settings by slug or UUID. Requires WORKSPACE_ADMIN/SERVER_ADMIN AAL2."""
    ws_id = await _resolve_authorized_settings_ws_id(workspace_ref, caller, session)
    await require_admin_aal2(request, caller)

    settings = await _get_or_create_settings(session, ws_id)
    ws_stmt = select(Workspace).where(Workspace.id == ws_id)
    ws = (await session.execute(ws_stmt)).scalar_one_or_none()
    return build_workspace_settings_response(settings, ws)


@router.patch(
    "/{workspace_ref}/settings",
    response_model=WorkspaceSettingsResponse,
    summary="Update workspace settings by workspace slug or ID",
    dependencies=[Depends(require_admin_aal2)],
)
async def update_workspace_settings_by_ref(  # noqa: C901, PLR0912, PLR0915
    workspace_ref: str,
    body: WorkspaceSettingsUpdate,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> WorkspaceSettingsResponse:
    """Update workspace settings by slug or UUID. Requires WORKSPACE_ADMIN/SERVER_ADMIN AAL2."""
    ws_id = await _resolve_authorized_settings_ws_id(workspace_ref, caller, session)

    settings = await _get_or_create_settings(session, ws_id)
    ws_stmt = select(Workspace).where(Workspace.id == ws_id)
    ws = (await session.execute(ws_stmt)).scalar_one_or_none()

    icon_changed = False
    if ws is not None:
        new_icon_type, new_icon_emoji, icon_changed = resolve_icon_fields(
            body.icon_type,
            body.icon_emoji,
            current_icon_type=ws.icon_type,
            current_icon_emoji=ws.icon_emoji,
            fields_set=body.model_fields_set,
        )
        if icon_changed:
            ws.icon_type = new_icon_type
            ws.icon_emoji = new_icon_emoji
            ws.icon_storage_key = None
            ws.icon_content_type = None
            ws.icon_sha256 = None

    if body.issue_export_enabled is not None:
        settings.issue_export_enabled = body.issue_export_enabled
    if body.issue_import_enabled is not None:
        settings.issue_import_enabled = body.issue_import_enabled
    if body.issue_export_allowed_roles is not None:
        settings.issue_export_allowed_roles = body.issue_export_allowed_roles
    effective_name = resolve_effective_workspace_name(body)
    if effective_name is not None and ws is not None:
        cleaned_name = effective_name.strip()
        if not (1 <= len(cleaned_name) <= MAX_WORKSPACE_NAME_LEN):
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Validation Failed",
                detail=f"name must be between 1 and {MAX_WORKSPACE_NAME_LEN} characters.",
            )
        ws.name = cleaned_name
    if body.default_project_visibility is not None:
        settings.default_project_visibility = body.default_project_visibility
    if body.session_idle_timeout_min is not None:
        settings.session_idle_timeout_min = body.session_idle_timeout_min
    if body.session_absolute_timeout_min is not None:
        settings.session_absolute_timeout_min = body.session_absolute_timeout_min
    if body.trash_retention_days is not None:
        settings.trash_retention_days = body.trash_retention_days
    if body.mcp_key_max_ttl_days is not None:
        settings.mcp_key_max_ttl_days = body.mcp_key_max_ttl_days
    if body.air_gap_mode is not None:
        settings.air_gap_mode = body.air_gap_mode
    if body.default_skip_loaded_sequence_numbers is not None:
        settings.default_skip_loaded_sequence_numbers = body.default_skip_loaded_sequence_numbers
    if body.report_export_enabled is not None:
        settings.report_export_enabled = body.report_export_enabled
    if body.report_export_allowed_roles is not None:
        settings.report_export_allowed_roles = body.report_export_allowed_roles

    features_diff: dict[str, bool] = {}
    if body.features is not None:
        current_features = workspace_features_to_json(
            parse_workspace_features(settings.features_json)
        )
        next_features = apply_workspace_features_patch(current_features, body.features)
        if next_features != current_features:
            features_diff = {
                k: next_features[k]
                for k in next_features
                if next_features[k] != current_features.get(k)
            }
            settings.features_json = next_features

    await session.flush()
    await session.refresh(settings)

    if features_diff:
        await record_activity(
            session,
            workspace_id=ws_id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.WORKSPACE_SETTINGS_CHANGED,
            payload={"diff": {"features": features_diff}},
        )

    if icon_changed and ws is not None:
        icon_event = (
            ActivityEventType.WORKSPACE_ICON_REMOVED
            if ws.icon_type == "letters"
            else ActivityEventType.WORKSPACE_ICON_UPDATED
        )
        await record_activity(
            session,
            workspace_id=ws.id,
            actor_principal_id=caller.principal_id,
            event_type=icon_event,
            payload={"icon_type": ws.icon_type, "icon_emoji": ws.icon_emoji},
        )

    await session.commit()
    return build_workspace_settings_response(settings, ws)


async def _resolve_workspace_icon_target(
    session: AsyncSession,
    caller: PrincipalContext,
    workspace_ref: str,
) -> tuple[uuid.UUID, dict[str, object]]:
    """Resolve workspace ref and verify active caller membership; raise 404 otherwise."""
    ws_id = (
        await session.execute(
            text("SELECT resolve_workspace_by_slug_or_id(:ident)"),
            {"ident": workspace_ref},
        )
    ).scalar_one_or_none()
    if ws_id is None:
        not_found()

    target_ws_id = ws_id if isinstance(ws_id, uuid.UUID) else uuid.UUID(str(ws_id))
    row = (
        (
            await session.execute(
                text(
                    "SELECT workspace_id, icon_type, icon_emoji, icon_storage_key, "
                    "icon_content_type, icon_sha256 "
                    "FROM kb_auth.workspace_get_icon(:ws_id, :p_id)"
                ),
                {"ws_id": target_ws_id, "p_id": caller.principal_id},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        not_found()
    return target_ws_id, dict(row)


async def _authorize_workspace_icon_write(
    request: Request,
    session: AsyncSession,
    caller: PrincipalContext,
    ws_id: uuid.UUID,
) -> None:
    """Enforce admin AAL2 + edit settings permission BEFORE streaming body."""
    if ws_id == caller.workspace_id:
        admin_check = await session.execute(
            text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])")
        )
        if bool(admin_check.scalar_one()):
            await require_admin_aal2(request, caller)
        await require_permissions(
            session,
            caller,
            ws_id,
            {GranularPermission.WORKSPACE_EDIT_SETTINGS.value},
            error_code="INSUFFICIENT_CAPABILITY",
        )
        return

    is_admin = bool(
        (
            await session.execute(
                text("SELECT kb_auth.workspace_is_admin(:ws_id, :p_id)"),
                {"ws_id": ws_id, "p_id": caller.principal_id},
            )
        ).scalar_one()
    )
    if not is_admin:
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=status.HTTP_403_FORBIDDEN,
            title="Insufficient Capability",
            detail="Missing required permission(s): workspace:edit_settings",
        )
    await require_admin_aal2(request, caller)


async def _record_workspace_icon_activity(  # noqa: PLR0913
    request: Request,
    session: AsyncSession,
    caller: PrincipalContext,
    ws_id: uuid.UUID,
    *,
    event_type: ActivityEventType,
    payload: Mapping[str, str],
) -> None:
    """Record workspace icon activity under the authorized target workspace context."""
    if ws_id == caller.workspace_id:
        await record_activity(
            session,
            workspace_id=ws_id,
            actor_principal_id=caller.principal_id,
            event_type=event_type,
            payload=payload,
        )
        await session.commit()
        return

    await session.commit()
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        return
    aal2_level = 2
    aal_val: Literal[1, 2] = 2 if caller.aal_level >= aal2_level else 1
    target_ctx = RLSContext(
        principal_id=caller.principal_id,
        workspace_id=ws_id,
        token_scopes=caller.token_scopes,
        aal_level=aal_val,
        agent_principal_id=caller.agent_principal_id,
        ephemeral_project_id=caller.ephemeral_project_id,
        credential_boundary=caller.credential_boundary,
    )
    async with session_factory.session(target_ctx) as target_session:
        await record_activity(
            target_session,
            workspace_id=ws_id,
            actor_principal_id=caller.principal_id,
            event_type=event_type,
            payload=payload,
        )


@router.put(
    "/{workspace_ref}/icon",
    response_model=WorkspaceResponse,
    summary="Upload and set workspace icon image",
    dependencies=[
        Depends(rate_limited(ATTACHMENT_UPLOAD_PRINCIPAL, key_func=_principal_icon_rate_key))
    ],
)
async def put_workspace_icon(
    workspace_ref: str,
    request: Request,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> WorkspaceResponse:
    """Upload, sanitize/re-encode (PNG/JPEG/WebP <=512px or SVG), and set workspace icon."""
    async with timing_floor(floor_ms=25.0):
        ws_id, _ = await _resolve_workspace_icon_target(session, caller, workspace_ref)
        await _authorize_workspace_icon_write(request, session, caller, ws_id)

        body_bytes = await read_icon_stream(request)
        filename, declared_ct, raw_bytes = parse_icon_upload(request, body_bytes)
        storage_key, content_type, sha_bytes = await process_and_store_icon(
            request,
            filename=filename,
            declared_ct=declared_ct,
            raw_bytes=raw_bytes,
            session=session,
        )

        row = (
            (
                await session.execute(
                    text(
                        "SELECT workspace_id, name, slug, icon_type, icon_emoji, icon_sha256 "
                        "FROM kb_auth.workspace_set_icon("
                        "  :ws_id, :p_id, 'image', NULL, :s_key, :c_type, :sha"
                        ")"
                    ),
                    {
                        "ws_id": ws_id,
                        "p_id": caller.principal_id,
                        "s_key": storage_key,
                        "c_type": content_type,
                        "sha": sha_bytes,
                    },
                )
            )
            .mappings()
            .one()
        )
        await _record_workspace_icon_activity(
            request,
            session,
            caller,
            ws_id,
            event_type=ActivityEventType.WORKSPACE_ICON_UPDATED,
            payload={
                "icon_type": "image",
                "content_type": content_type,
                "sha256": sha_bytes.hex(),
            },
        )
        return WorkspaceResponse(
            id=row["workspace_id"],
            name=row["name"],
            slug=row["slug"],
            is_current=(row["workspace_id"] == caller.workspace_id),
            role="WORKSPACE_ADMIN",
            icon_type=row["icon_type"],
            icon_emoji=row["icon_emoji"],
            icon_url=build_entity_icon_url(
                "workspaces", row["workspace_id"], row["icon_type"], row["icon_sha256"]
            ),
        )


@router.delete(
    "/{workspace_ref}/icon",
    response_model=WorkspaceResponse,
    summary="Remove workspace icon and reset to letters",
    dependencies=[
        Depends(rate_limited(ATTACHMENT_UPLOAD_PRINCIPAL, key_func=_principal_icon_rate_key))
    ],
)
async def delete_workspace_icon(
    workspace_ref: str,
    request: Request,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> WorkspaceResponse:
    """Clear workspace icon and reset ``icon_type`` to ``'letters'``."""
    async with timing_floor(floor_ms=25.0):
        ws_id, _ = await _resolve_workspace_icon_target(session, caller, workspace_ref)
        await _authorize_workspace_icon_write(request, session, caller, ws_id)

        row = (
            (
                await session.execute(
                    text(
                        "SELECT workspace_id, name, slug, icon_type, icon_emoji, icon_sha256 "
                        "FROM kb_auth.workspace_set_icon("
                        "  :ws_id, :p_id, 'letters', NULL, NULL, NULL, NULL"
                        ")"
                    ),
                    {"ws_id": ws_id, "p_id": caller.principal_id},
                )
            )
            .mappings()
            .one()
        )
        await _record_workspace_icon_activity(
            request,
            session,
            caller,
            ws_id,
            event_type=ActivityEventType.WORKSPACE_ICON_REMOVED,
            payload={"icon_type": "letters"},
        )
        return WorkspaceResponse(
            id=row["workspace_id"],
            name=row["name"],
            slug=row["slug"],
            is_current=(row["workspace_id"] == caller.workspace_id),
            role="WORKSPACE_ADMIN",
            icon_type=row["icon_type"],
            icon_emoji=row["icon_emoji"],
            icon_url=None,
        )


@router.get(
    "/{workspace_ref}/icon",
    summary="Retrieve workspace icon image bytes",
)
async def get_workspace_icon(
    workspace_ref: str,
    request: Request,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
    v: str | None = None,  # noqa: ARG001
) -> Response:
    """Serve sanitized workspace icon bytes enforcing active workspace membership."""
    async with timing_floor(floor_ms=25.0):
        _, row = await _resolve_workspace_icon_target(session, caller, workspace_ref)
        storage_key = row.get("icon_storage_key")
        content_type = row.get("icon_content_type")
        if row.get("icon_type") != "image" or not isinstance(storage_key, str) or not storage_key:
            not_found()
        if not isinstance(content_type, str) or not content_type:
            content_type = "image/png"

        blob_store = get_blob_store(request)
        try:
            data = blob_store.read(storage_key)
        except BlobStorageError:
            not_found()

        sha_val = row.get("icon_sha256")
        sha_bytes = sha_val if isinstance(sha_val, (bytes, memoryview)) else None
        return build_icon_response(
            request,
            data=data,
            content_type=content_type,
            sha256_bytes=sha_bytes,
        )
