# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""User personal settings studio API endpoints (KB-USER-SETTINGS / KANBA-187)."""

from __future__ import annotations

import email
import email.message
import hashlib
import json
import logging
import re
import uuid
import zoneinfo
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal, cast

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: TC002  # Required at runtime by FastAPI
from starlette.requests import Request  # noqa: TC002  # Required at runtime by FastAPI
from starlette.responses import JSONResponse

from database.models.mcp_api_key import McpApiKey
from database.session import RLSContext
from kanban.achievements.evaluator import evaluate_profile_completion
from kanban.api.deps import PrincipalContext, get_principal, get_rls_session
from kanban.api.problems import ProblemException
from kanban.api.timing import timing_floor
from kanban.api.v1.schemas.projects import IDENTIFIER_PATTERN
from kanban.attachments.raster import sanitize_and_reencode_avatar
from kanban.attachments.sniff import sniff_media_type
from kanban.attachments.storage import (
    LocalFilesystemBlobStore,
    acquire_cas_storage_key_lock,
    compute_storage_key,
)
from kanban.auth.local.hashing import get_auth_pepper, hash_password, verify_password
from kanban.auth.mfa.policy import ADMIN_AAL2_MAX_AGE_SECONDS, require_aal2_freshness
from kanban.content.unicode_guard import strip_invisible_and_control_chars
from kanban.ops.llms_txt import (
    ExecutionTopology,
    OnboardingCastConfig,
    OnboardingLevel,
    PersistenceScope,
    PlanningSubagentsMode,
)
from kanban.security.granular_permissions import (
    ALL_PERMISSIONS,
    DEFAULT_BUILTIN_ROLE_PERMISSIONS,
    GranularPermission,
    evaluate_granular_permissions,
)
from kanban.security.mcp_keys import revoke_mcp_api_key
from kanban.security.ratelimit.base import RateLimitPolicy, make_key
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.services.activity import ActivityEventType, record_activity
from kanban.storage_contracts import resolve_attachments_dir

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

    from sqlalchemy.engine import RowMapping

    from database.session import RLSSessionFactory
    from kanban.security.ratelimit.base import RateLimiter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["user-settings"])

MAX_AVATAR_BYTES: Final[int] = 2 * 1024 * 1024  # 2 MiB exact
MAX_DISPLAY_NAME_LENGTH: Final[int] = 120
MAX_PROJECT_ORDER_KEYS: Final[int] = 500
MAX_PROJECT_ORDER_INPUT_KEYS: Final[int] = 2000
_PROJECT_KEY_RE: Final[re.Pattern[str]] = re.compile(IDENTIFIER_PATTERN)
AAL2_REQUIRED_LEVEL: Final[int] = 2
ADMIN_MIN_PASSWORD_LENGTH: Final[int] = 14
USER_MIN_PASSWORD_LENGTH: Final[int] = 12
_MIN_AUTO_USERNAME_LENGTH: Final[int] = 3
PASSWORD_CHANGE_VERIFY: Final[RateLimitPolicy] = RateLimitPolicy(
    name="auth_password_change_verify",
    limit=5,
    window_seconds=900,
    fail_mode="closed",
)
ALLOWED_AVATAR_TYPES: Final[frozenset[str]] = frozenset({"image/png", "image/jpeg", "image/webp"})
_NON_HUMAN_PRINCIPAL_TYPES: Final[frozenset[str]] = frozenset(
    {"AGENT", "SERVICE_PRINCIPAL", "SCRIPT_EPHEMERAL"}
)


def _build_rls_context_from_principal(principal: PrincipalContext) -> RLSContext:
    """Build an RLSContext preserving read-only, OBO, ephemeral, and boundary confinement."""
    ephemeral_project_id = getattr(principal, "ephemeral_project_id", None)
    read_only = bool(getattr(principal, "read_only", False)) or (ephemeral_project_id is not None)
    return RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
        agent_principal_id=getattr(principal, "agent_principal_id", None),
        ephemeral_project_id=ephemeral_project_id,
        read_only=read_only,
        user_access_hash=getattr(principal, "user_access_hash", None),
        credential_boundary=getattr(principal, "credential_boundary", None),
    )


def _require_unconfined_human_session(principal: PrincipalContext) -> None:
    """Reject read-only, ephemeral, OBO agent, and non-session API credentials."""
    if getattr(principal, "read_only", False):
        raise ProblemException(
            code="READ_ONLY_CREDENTIAL",
            status=403,
            title="Read-Only Credential",
            detail="Read-only credentials cannot modify account settings.",
        )
    if getattr(principal, "ephemeral_project_id", None) is not None:
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Forbidden",
            detail="Ephemeral project script tokens cannot modify account settings.",
        )
    if getattr(principal, "agent_principal_id", None) is not None:
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Forbidden",
            detail="Delegated OBO agent tokens cannot modify account settings.",
        )
    if (
        getattr(principal, "is_mcp_credential", False)
        or getattr(principal, "credential_boundary", None) is not None
    ):
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Forbidden",
            detail="Non-session API credentials cannot modify account settings.",
        )
    principal_type = (getattr(principal, "principal_type", None) or "").upper()
    if principal_type in _NON_HUMAN_PRINCIPAL_TYPES:
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Forbidden",
            detail="Non-human principals cannot modify account settings.",
        )
    has_interactive_scope = "session" in principal.token_scopes or (
        principal.session_id is not None and "user" in principal.token_scopes
    )
    if not has_interactive_scope:
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Forbidden",
            detail="Interactive browser session scope is required to modify account settings.",
        )


@asynccontextmanager
async def _resolve_account_rls_session(
    request: Request,
    principal: PrincipalContext,
    injected_session: AsyncSession | None,
) -> AsyncIterator[AsyncSession]:
    """Yield an RLS-bound session via Depends(get_rls_session) or confined fallback."""
    if injected_session is not None:
        _require_unconfined_human_session(principal)
        yield injected_session
        await injected_session.commit()
        return

    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    _require_unconfined_human_session(principal)
    rls_ctx = _build_rls_context_from_principal(principal)
    async with session_factory.session(rls_ctx) as fallback_session:
        yield fallback_session


class UserProfileResponse(BaseModel):
    """Canonical user profile and workspace RBAC summary returned by `/api/v1/auth/me`."""

    model_config = ConfigDict(extra="forbid")

    id: str
    principal_id: str
    workspace_id: str
    handle: str
    username: str
    display_name: str
    email: str | None = None
    is_server_admin: bool
    is_workspace_admin: bool
    is_project_admin: bool
    workspace_role: Literal[
        "SERVER_ADMIN", "WORKSPACE_ADMIN", "WORKSPACE_MEMBER", "WORKSPACE_GUEST"
    ]
    workspace_capabilities: list[str]
    workspace_permissions: list[str] = Field(default_factory=list)
    timezone: str
    avatar_url: str | None = None
    has_local_password: bool
    aal_level: int
    mfa_pending: bool
    aal2_active: bool
    aal2_expires_at: str | None = None


class UpdateProfileRequest(BaseModel):
    """Payload for updating personal profile display name and timezone."""

    display_name: str = Field(
        min_length=1, max_length=120, description="Display name (1..120 characters)"
    )
    timezone: str = Field(default="UTC", description="Valid IANA timezone identifier")


class ChangePasswordRequest(BaseModel):
    """Payload for updating personal local login password."""

    current_password: str | None = Field(
        default=None, description="Current local password (if one exists)"
    )
    new_password: str = Field(
        min_length=1, description="New local password (>=14 for admins, >=12 for standard)"
    )


def _get_blob_store(request: Request) -> LocalFilesystemBlobStore:
    """Resolve or construct LocalFilesystemBlobStore from application state."""
    blob_store: LocalFilesystemBlobStore | None = getattr(
        request.app.state, "attachment_blob_store", None
    )
    if blob_store is None:
        # CASCADING CONTRACT [STOR-02]: User avatars share canonical content-addressed blob root.
        root_dir = resolve_attachments_dir(settings=getattr(request.app.state, "settings", None))
        blob_store = LocalFilesystemBlobStore(root_dir)
        request.app.state.attachment_blob_store = blob_store
    return blob_store


def _resolve_auth_pepper(request: Request) -> bytes:
    """Resolve auth pepper from app key material or runtime environment."""
    km = getattr(request.app.state, "key_material", None)
    if km is not None and getattr(km, "auth_pepper", None):
        auth_pepper: bytes = km.auth_pepper
        return auth_pepper
    return get_auth_pepper()


async def build_me_response(  # noqa: C901, PLR0912, PLR0915
    request: Request,
    principal: PrincipalContext,
) -> JSONResponse:
    """Return canonical 16-field UserProfileResponse for the current principal."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    display_name: str | None = None
    username: str | None = None
    email: str | None = None
    is_server_admin = False
    is_workspace_admin = False
    is_project_admin = False
    workspace_role: Literal[
        "SERVER_ADMIN", "WORKSPACE_ADMIN", "WORKSPACE_MEMBER", "WORKSPACE_GUEST"
    ] = "WORKSPACE_MEMBER"
    workspace_capabilities: list[str] = ["CREATE_PROJECT"]
    workspace_permissions: list[str] = []
    timezone = "UTC"
    avatar_url: str | None = None
    has_local_password = False

    if session_factory is not None:
        rls_ctx = _build_rls_context_from_principal(principal)
        async with session_factory.session(rls_ctx) as async_session:
            p_res = await async_session.execute(
                text("SELECT display_name FROM principals WHERE id = :p_id"),
                {"p_id": principal.principal_id},
            )
            display_name = p_res.scalar_one_or_none()

            try:
                async with async_session.begin_nested():
                    u_res = await async_session.execute(
                        text(
                            "SELECT username FROM local_admin_credentials "
                            "WHERE principal_id = :p_id"
                        ),
                        {"p_id": principal.principal_id},
                    )
                    username = u_res.scalar_one_or_none()
            except Exception:  # noqa: BLE001
                username = None

            has_local_password = username is not None

            e_res = await async_session.execute(
                text("SELECT email FROM users WHERE id = :p_id"),
                {"p_id": principal.principal_id},
            )
            email = e_res.scalar_one_or_none()

            admin_res = await async_session.execute(
                text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            )
            is_server_admin = bool(admin_res.scalar_one())

            ws_admin_res = await async_session.execute(
                text(
                    "SELECT app_principal_has_role("
                    "  NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']"
                    ")"
                )
            )
            is_workspace_admin = bool(ws_admin_res.scalar_one())

            if is_server_admin:
                workspace_role = "SERVER_ADMIN"
                workspace_capabilities = [
                    "CREATE_PROJECT",
                    "MANAGE_WORKSPACE_SETTINGS",
                    "MANAGE_WORKSPACE_MCP_KEYS",
                    "MANAGE_SERVER_ADMIN",
                    "ADMIN_AUTH_STUDIO",
                    "ADMIN_MCP_KEYS",
                    "SYSTEM_STORAGE",
                ]
            else:
                try:
                    async with async_session.begin_nested():
                        role_res = await async_session.execute(
                            text(
                                "SELECT role::text FROM role_bindings "
                                "WHERE principal_id = :p_id AND workspace_id = :ws_id "
                                "AND scope_type IN ('server', 'workspace') "
                                "ORDER BY CASE role "
                                "  WHEN 'SERVER_ADMIN' THEN 1 "
                                "  WHEN 'WORKSPACE_ADMIN' THEN 2 "
                                "  WHEN 'WORKSPACE_MEMBER' THEN 3 "
                                "  WHEN 'WORKSPACE_GUEST' THEN 4 "
                                "  ELSE 5 END ASC LIMIT 1"
                            ),
                            {"p_id": principal.principal_id, "ws_id": principal.workspace_id},
                        )
                        found_role = role_res.scalar_one_or_none()
                except Exception:  # noqa: BLE001
                    found_role = None

                if is_workspace_admin or found_role == "WORKSPACE_ADMIN":
                    workspace_role = "WORKSPACE_ADMIN"
                    workspace_capabilities = [
                        "CREATE_PROJECT",
                        "MANAGE_WORKSPACE_SETTINGS",
                        "MANAGE_WORKSPACE_MCP_KEYS",
                    ]
                elif found_role == "WORKSPACE_GUEST":
                    workspace_role = "WORKSPACE_GUEST"
                    workspace_capabilities = []
                else:
                    workspace_role = "WORKSPACE_MEMBER"
                    workspace_capabilities = ["CREATE_PROJECT"]

            # KAN-576: CREATE_WORKSPACE mirrors the backend ``workspace:create`` gate exactly
            # (custom RBAC roles, OBO intersection, token scopes, credential boundary).
            try:
                async with async_session.begin_nested():
                    evaluated = await evaluate_granular_permissions(
                        async_session, principal, principal.workspace_id
                    )
            except Exception:  # noqa: BLE001  # fail closed
                evaluated = set()
            workspace_permissions = sorted(evaluated)
            if GranularPermission.WORKSPACE_CREATE.value in evaluated:
                workspace_capabilities = [*workspace_capabilities, "CREATE_WORKSPACE"]

            is_project_admin = is_workspace_admin
            if not is_project_admin:
                try:
                    async with async_session.begin_nested():
                        pa_res = await async_session.execute(
                            text(
                                "SELECT 1 FROM role_bindings "
                                "WHERE principal_id = :p_id "
                                "  AND role IN "
                                "  ('PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN') "
                                "LIMIT 1"
                            ),
                            {"p_id": principal.principal_id},
                        )
                        is_project_admin = pa_res.scalar_one_or_none() is not None
                except Exception:  # noqa: BLE001
                    is_project_admin = False

            try:
                async with async_session.begin_nested():
                    pref_res = await async_session.execute(
                        text(
                            "SELECT timezone, avatar_storage_key, avatar_sha256 "
                            "FROM user_preferences WHERE principal_id = :p_id"
                        ),
                        {"p_id": principal.principal_id},
                    )
                    pref_row = pref_res.mappings().first()
                    if pref_row:
                        if pref_row["timezone"]:
                            timezone = pref_row["timezone"]
                        storage_key = pref_row["avatar_storage_key"]
                        if storage_key:
                            blob_store = _get_blob_store(request)
                            if blob_store.exists(storage_key):
                                # CASCADING CONTRACT [URI-03]: Canonical user avatar ?v= route.
                                p_id = principal.principal_id
                                sha_val = pref_row.get("avatar_sha256")
                                if sha_val is not None:
                                    sha_hex = (
                                        sha_val.hex()
                                        if isinstance(sha_val, (bytes, bytearray, memoryview))
                                        else str(sha_val)
                                    )
                                    avatar_url = f"/api/v1/users/{p_id}/avatar?v={sha_hex[:12]}"
                                else:
                                    try:
                                        bdata = blob_store.read(storage_key)
                                        c_sha = hashlib.sha256(bdata).hexdigest()
                                        avatar_url = f"/api/v1/users/{p_id}/avatar?v={c_sha[:12]}"
                                    except Exception:  # noqa: BLE001
                                        avatar_url = None
                            else:
                                avatar_url = None
            except Exception:  # noqa: BLE001, S110
                pass
    else:
        is_server_admin = getattr(principal, "is_server_admin", False)
        is_workspace_admin = getattr(principal, "is_workspace_admin", is_server_admin)
        is_project_admin = getattr(principal, "is_project_admin", is_workspace_admin)
        if is_server_admin:
            workspace_role = "SERVER_ADMIN"
            workspace_capabilities = [
                "CREATE_PROJECT",
                "MANAGE_WORKSPACE_SETTINGS",
                "MANAGE_WORKSPACE_MCP_KEYS",
                "MANAGE_SERVER_ADMIN",
                "ADMIN_AUTH_STUDIO",
                "ADMIN_MCP_KEYS",
                "SYSTEM_STORAGE",
                "CREATE_WORKSPACE",
            ]
            workspace_permissions = sorted(ALL_PERMISSIONS)
        elif is_workspace_admin:
            workspace_role = "WORKSPACE_ADMIN"
            workspace_capabilities = [
                "CREATE_PROJECT",
                "MANAGE_WORKSPACE_SETTINGS",
                "MANAGE_WORKSPACE_MCP_KEYS",
            ]
            workspace_permissions = sorted(DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_ADMIN"])
        else:
            workspace_role = getattr(principal, "workspace_role", "WORKSPACE_MEMBER")
            workspace_capabilities = (
                ["CREATE_PROJECT"] if workspace_role != "WORKSPACE_GUEST" else []
            )
            workspace_permissions = sorted(
                DEFAULT_BUILTIN_ROLE_PERMISSIONS.get(workspace_role, frozenset())
            )

    handle = username or display_name or str(principal.principal_id)
    aal2_active = False
    aal2_expires_at_iso: str | None = None
    if principal.aal_level == 2:  # noqa: PLR2004
        exp = principal.aal2_expires_at
        if exp is not None:
            now = datetime.now(UTC)
            exp_tz = exp if exp.tzinfo else exp.replace(tzinfo=UTC)
            if now < exp_tz:
                aal2_active = True
                aal2_expires_at_iso = exp_tz.isoformat()
        elif principal.aal2_verified_at is not None:
            now = datetime.now(UTC)
            v_at = (
                principal.aal2_verified_at
                if principal.aal2_verified_at.tzinfo
                else principal.aal2_verified_at.replace(tzinfo=UTC)
            )
            l_at = (
                principal.aal2_last_active_at
                if (principal.aal2_last_active_at and principal.aal2_last_active_at.tzinfo)
                else (
                    principal.aal2_last_active_at.replace(tzinfo=UTC)
                    if principal.aal2_last_active_at
                    else v_at
                )
            )
            cand = min(l_at + timedelta(seconds=900), v_at + timedelta(seconds=14400))
            if now < cand:
                aal2_active = True
                aal2_expires_at_iso = cand.isoformat()

    return JSONResponse(
        content={
            "id": str(principal.principal_id),
            "principal_id": str(principal.principal_id),
            "workspace_id": str(principal.workspace_id),
            "handle": handle,
            "username": handle,
            "display_name": display_name or handle,
            "email": email,
            "is_server_admin": is_server_admin,
            "is_workspace_admin": is_workspace_admin,
            "is_project_admin": is_project_admin,
            "workspace_role": workspace_role,
            "workspace_capabilities": workspace_capabilities,
            "workspace_permissions": workspace_permissions,
            "timezone": timezone,
            "avatar_url": avatar_url,
            "has_local_password": has_local_password,
            "aal_level": principal.aal_level,
            "mfa_pending": getattr(principal, "mfa_pending", False),
            "aal2_active": aal2_active,
            "aal2_expires_at": aal2_expires_at_iso,
        }
    )


@router.patch("/auth/me", response_model=UserProfileResponse)
async def update_profile(
    body: UpdateProfileRequest,
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession | None, Depends(get_rls_session)] = None,
) -> JSONResponse:
    """Update own profile display name and timezone."""
    if session is not None:
        _require_unconfined_human_session(principal)

    cleaned_name = body.display_name.strip()
    if not (1 <= len(cleaned_name) <= MAX_DISPLAY_NAME_LENGTH):
        raise ProblemException(
            code="INVALID_DISPLAY_NAME",
            status=422,
            title="Invalid Display Name",
            detail=f"Display name must be between 1 and {MAX_DISPLAY_NAME_LENGTH} characters.",
        )

    cleaned_tz = body.timezone.strip()
    if cleaned_tz not in zoneinfo.available_timezones():
        raise ProblemException(
            code="INVALID_TIMEZONE",
            status=422,
            title="Invalid Timezone",
            detail=f"Timezone '{cleaned_tz}' is not a valid IANA timezone identifier.",
        )

    async with _resolve_account_rls_session(request, principal, session) as db_session:
        await db_session.execute(
            text("SELECT kb_auth.user_update_own_profile(:p_id, :name, :tz)"),
            {
                "p_id": principal.principal_id,
                "name": cleaned_name,
                "tz": cleaned_tz,
            },
        )
        try:
            async with db_session.begin_nested():
                await evaluate_profile_completion(
                    db_session,
                    workspace_id=principal.workspace_id,
                    principal_id=principal.principal_id,
                    actor_channel=principal.actor_channel,
                )
        except SQLAlchemyError:
            logger.debug("Skipping profile completion evaluation", exc_info=True)

    return await build_me_response(request, principal)


def _parse_avatar_upload(request: Request, body_bytes: bytes) -> tuple[str, str | None, bytes]:
    """Parse multipart form-data or raw binary payload."""
    content_type_header = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type_header.lower():
        msg_bytes = (
            b"Content-Type: " + content_type_header.encode("latin-1") + b"\r\n\r\n" + body_bytes
        )
        parsed_msg = email.message_from_bytes(msg_bytes)
        if parsed_msg.is_multipart():
            parts = parsed_msg.get_payload()
            if isinstance(parts, list):
                for part in parts:
                    if not isinstance(part, email.message.Message):
                        continue
                    payload_raw = part.get_payload(decode=True)
                    if isinstance(payload_raw, bytes):
                        part_fn = part.get_filename() or "avatar.png"
                        part_ct = part.get_content_type()
                        return part_fn, part_ct, payload_raw

    fn = request.headers.get("x-filename") or "avatar.png"
    ct: str | None = content_type_header.split(";")[0].strip() or None
    return fn, ct, body_bytes


@router.put("/auth/me/avatar", response_model=UserProfileResponse)
async def upload_avatar(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession | None, Depends(get_rls_session)] = None,
) -> JSONResponse:
    """Upload, sanitize, re-encode and set a personal avatar."""
    if session is not None:
        _require_unconfined_human_session(principal)

    chunks: list[bytes] = []
    total_bytes = 0
    async for chunk in request.stream():
        total_bytes += len(chunk)
        if total_bytes > MAX_AVATAR_BYTES + 65536:
            raise ProblemException(
                code="PAYLOAD_TOO_LARGE",
                status=413,
                title="Payload Too Large",
                detail="Avatar image exceeds maximum 2 MiB limit.",
            )
        chunks.append(chunk)

    body_bytes = b"".join(chunks)
    if not body_bytes:
        raise ProblemException(
            code="EMPTY_PAYLOAD",
            status=400,
            title="Empty Payload",
            detail="Uploaded avatar image file is empty.",
        )

    filename, declared_ct, raw_bytes = _parse_avatar_upload(request, body_bytes)
    return await _process_and_store_avatar(
        request=request,
        principal=principal,
        filename=filename,
        declared_ct=declared_ct,
        raw_bytes=raw_bytes,
        session=session,
    )


async def _process_and_store_avatar(  # noqa: PLR0913
    request: Request,
    principal: PrincipalContext,
    filename: str,
    declared_ct: str | None,
    raw_bytes: bytes,
    *,
    session: AsyncSession | None = None,
) -> JSONResponse:
    if len(raw_bytes) > MAX_AVATAR_BYTES:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=413,
            title="Payload Too Large",
            detail="Avatar image exceeds maximum 2 MiB limit.",
        )
    if not raw_bytes:
        raise ProblemException(
            code="EMPTY_PAYLOAD",
            status=400,
            title="Empty Payload",
            detail="Uploaded avatar image file is empty.",
        )

    try:
        detected = sniff_media_type(raw_bytes[:1024], declared_ct, filename)
    except ProblemException:
        raise
    except Exception as exc:
        raise ProblemException(
            code="UNSUPPORTED_MEDIA_TYPE",
            status=415,
            title="Unsupported Media Type",
            detail=f"Failed to identify image format: {exc}",
        ) from exc

    if detected == "image/svg+xml":
        raise ProblemException(
            code="UNSUPPORTED_MEDIA_TYPE",
            status=415,
            title="Unsupported Media Type",
            detail="SVG avatars are not allowed. Please upload PNG, JPEG, or WebP.",
        )

    if detected not in ALLOWED_AVATAR_TYPES:
        raise ProblemException(
            code="UNSUPPORTED_MEDIA_TYPE",
            status=415,
            title="Unsupported Media Type",
            detail="Only PNG, JPEG, and WebP raster avatars are supported.",
        )

    processed = await sanitize_and_reencode_avatar(raw_bytes, detected)

    async with _resolve_account_rls_session(request, principal, session) as db_session:
        blob_store = _get_blob_store(request)
        storage_key, _ = compute_storage_key(processed.clean_bytes)
        await acquire_cas_storage_key_lock(db_session, storage_key)
        storage_key, raw_sha = blob_store.store(processed.clean_bytes)
        await db_session.execute(
            text(
                "INSERT INTO public.user_preferences "
                "(principal_id, workspace_id, avatar_storage_key, avatar_content_type, "
                "avatar_sha256, updated_at) "
                "VALUES (:p_id, :w_id, :s_key, :c_type, :sha, clock_timestamp()) "
                "ON CONFLICT (principal_id) DO UPDATE "
                "SET avatar_storage_key = EXCLUDED.avatar_storage_key, "
                "    avatar_content_type = EXCLUDED.avatar_content_type, "
                "    avatar_sha256 = EXCLUDED.avatar_sha256, "
                "    updated_at = clock_timestamp()"
            ),
            {
                "p_id": principal.principal_id,
                "w_id": principal.workspace_id,
                "s_key": storage_key,
                "c_type": processed.content_type,
                "sha": raw_sha,
            },
        )
        try:
            async with db_session.begin_nested():
                await evaluate_profile_completion(
                    db_session,
                    workspace_id=principal.workspace_id,
                    principal_id=principal.principal_id,
                    actor_channel=principal.actor_channel,
                )
        except SQLAlchemyError:
            logger.debug("Skipping profile completion evaluation", exc_info=True)

    return await build_me_response(request, principal)


@router.delete("/auth/me/avatar", response_model=UserProfileResponse)
async def delete_avatar(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession | None, Depends(get_rls_session)] = None,
) -> JSONResponse:
    """Remove personal avatar."""
    async with _resolve_account_rls_session(request, principal, session) as db_session:
        await db_session.execute(
            text(
                "UPDATE public.user_preferences "
                "SET avatar_storage_key = NULL, avatar_content_type = NULL, "
                "    avatar_sha256 = NULL, updated_at = clock_timestamp() "
                "WHERE principal_id = :p_id"
            ),
            {"p_id": principal.principal_id},
        )

    return await build_me_response(request, principal)


@asynccontextmanager
async def _resolve_read_rls_session(
    request: Request,
    principal: PrincipalContext,
    injected_session: AsyncSession | None,
) -> AsyncIterator[AsyncSession]:
    """Yield an RLS-bound read session via Depends(get_rls_session) or confined fallback."""
    if injected_session is not None:
        yield injected_session
        return

    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    rls_ctx = _build_rls_context_from_principal(principal)
    async with session_factory.session(rls_ctx) as fallback_session:
        yield fallback_session


@router.get("/users/{principal_id}/avatar")
async def get_user_avatar(
    principal_id: uuid.UUID,
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession | None, Depends(get_rls_session)] = None,
    v: str | None = None,  # noqa: ARG001
) -> Response:
    """Retrieve and serve workspace-scoped user avatar bytes under RLS and timing floor."""
    async with timing_floor():
        storage_key: str | None = None
        content_type: str = "image/png"

        async with _resolve_read_rls_session(request, principal, session) as db_session:
            res = await db_session.execute(
                text(
                    "SELECT up.avatar_storage_key, up.avatar_content_type "
                    "FROM public.principals AS p "
                    "JOIN public.user_preferences AS up "
                    "  ON up.principal_id = p.id "
                    " AND up.workspace_id = p.workspace_id "
                    "WHERE p.id = :p_id "
                    "  AND p.workspace_id = app_current_workspace_id() "
                    "  AND p.status = 'ACTIVE'"
                ),
                {"p_id": principal_id},
            )
            row = res.mappings().first()
            if row and row["avatar_storage_key"]:
                storage_key = row["avatar_storage_key"]
                if row["avatar_content_type"]:
                    content_type = row["avatar_content_type"]

        if not storage_key:
            raise ProblemException(
                code="AVATAR_NOT_FOUND",
                status=404,
                title="Avatar Not Found",
                detail="User does not have an avatar set.",
            )

        blob_store = _get_blob_store(request)
        try:
            data = blob_store.read(storage_key)
        except Exception as exc:
            raise ProblemException(
                code="AVATAR_NOT_FOUND",
                status=404,
                title="Avatar Not Found",
                detail="Avatar storage file could not be read.",
            ) from exc

        etag = f'"{hashlib.sha256(data).hexdigest()}"'
        headers = {
            "Cache-Control": "private, max-age=3600",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-Content-Type-Options": "nosniff",
            "Cross-Origin-Resource-Policy": "same-origin",
            "ETag": etag,
        }

        if_none_match = request.headers.get("if-none-match")
        if if_none_match:
            candidates = {etag, etag.strip('"'), f"W/{etag}"}
            client_tags = [t.strip() for t in if_none_match.split(",")]
            if any(c in candidates for c in client_tags) or "*" in client_tags:
                return Response(status_code=304, headers=headers)

        return Response(
            content=data,
            media_type=content_type,
            headers=headers,
        )


async def _revoke_bootstrap_keys_for_principal(
    db_session: AsyncSession,
    principal_id: uuid.UUID,
) -> None:
    """Revoke all active 'first-boot-agent-bootstrap' MCP API keys for principal_id."""
    bootstrap_key_ids = (
        (
            await db_session.execute(
                select(McpApiKey.id).where(
                    McpApiKey.principal_id == principal_id,
                    McpApiKey.label == "first-boot-agent-bootstrap",
                    McpApiKey.revoked_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for bootstrap_key_id in bootstrap_key_ids:
        await revoke_mcp_api_key(
            db_session,
            key_id=bootstrap_key_id,
            caller_principal_id=principal_id,
        )


def _get_password_change_rate_limiter(request: Request) -> RateLimiter:
    """Resolve or build the rate limiter instance used for password verification throttling."""
    limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
    if limiter is not None:
        return limiter
    engine = getattr(request.app.state, "engine", None)
    if engine is None and hasattr(request.app.state, "session_factory"):
        engine = request.app.state.session_factory.engine
    built = build_rate_limiter(engine=engine)
    request.app.state.rate_limiter = built
    return built


def _get_password_change_hmac_key(request: Request, pepper: bytes) -> bytes:
    """Resolve HMAC key for password-change rate limiting using session key or CRYP-02 pepper."""
    session_service = getattr(request.app.state, "session_service", None)
    svc_key = getattr(session_service, "session_hmac_key", None)
    if isinstance(svc_key, bytes) and len(svc_key) >= 16:  # noqa: PLR2004
        return svc_key
    km = getattr(request.app.state, "key_material", None)
    km_key = getattr(km, "session_hmac_key", None)
    if isinstance(km_key, bytes) and len(km_key) >= 16:  # noqa: PLR2004
        return km_key
    # Domain-separated derivation from configured CRYP-02 auth pepper (zero hardcoded secret).
    return hashlib.sha256(b"kb:pw_change_ratelimit:" + pepper).digest()


async def _enforce_password_change_rate_limit(
    request: Request,
    principal: PrincipalContext,
    pepper: bytes,
) -> tuple[RateLimiter, bytes]:
    """Throttle current_password verification attempts to prevent brute-force guessing."""
    limiter = _get_password_change_rate_limiter(request)
    limit_key = make_key(
        PASSWORD_CHANGE_VERIFY,
        str(principal.principal_id),
        session_hmac_key=_get_password_change_hmac_key(request, pepper),
    )
    decision = await limiter.hit(PASSWORD_CHANGE_VERIFY, limit_key)
    if not decision.allowed:
        raise ProblemException(
            code="RATE_LIMITED",
            status=429,
            title="Rate Limit Exceeded",
            detail="Rate limit exceeded for password verification attempts.",
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )
    return limiter, limit_key


async def _create_local_credential_no_overwrite(
    db_session: AsyncSession,
    principal: PrincipalContext,
    new_hash: str,
) -> None:
    """Create initial local credential safely under advisory locks, returning 409 on conflict."""
    p_res = await db_session.execute(
        text("SELECT display_name FROM principals WHERE id = :p_id"),
        {"p_id": principal.principal_id},
    )
    dname = p_res.scalar_one_or_none() or f"user-{principal.principal_id.hex[:8]}"
    clean_username = re.sub(r"[^a-z0-9._-]", "_", dname.lower())[:32]
    if len(clean_username) < _MIN_AUTO_USERNAME_LENGTH:
        clean_username = f"user-{principal.principal_id.hex[:8]}"

    await db_session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"local_cred_create:{principal.principal_id}"},
    )
    await db_session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"local_cred_username:{clean_username}"},
    )

    existing_principal_cred = await db_session.execute(
        text("SELECT 1 FROM kb_auth.local_get_credential_by_principal(:p_id)"),
        {"p_id": principal.principal_id},
    )
    if existing_principal_cred.scalar_one_or_none() is not None:
        raise ProblemException(
            code="CREDENTIAL_ALREADY_EXISTS",
            status=409,
            title="Credential Already Exists",
            detail="A local password credential already exists for this account.",
        )

    existing_username_cred = await db_session.execute(
        text("SELECT principal_id FROM kb_auth.local_get_credential(:username)"),
        {"username": clean_username},
    )
    if existing_username_cred.scalar_one_or_none() is not None:
        raise ProblemException(
            code="USERNAME_CONFLICT",
            status=409,
            title="Username Conflict",
            detail="A local credential with this username already exists.",
        )

    try:
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT kb_auth.local_admin_create(:p_id, :username, :hash)"),
                {
                    "p_id": principal.principal_id,
                    "username": clean_username,
                    "hash": new_hash,
                },
            )
    except IntegrityError as exc:
        raise ProblemException(
            code="CREDENTIAL_ALREADY_EXISTS",
            status=409,
            title="Credential Already Exists",
            detail="A concurrent request already created a local credential for this account.",
        ) from exc


async def _enforce_password_change_aal2_policy(
    db_session: AsyncSession,
    principal: PrincipalContext,
    *,
    is_admin: bool,
    has_mfa: bool,
    has_existing_cred: bool,
) -> None:
    """Enforce fresh AAL2 for admin/MFA accounts and re-auth for passwordless SSO accounts."""
    if is_admin or has_mfa:
        if principal.aal_level < AAL2_REQUIRED_LEVEL:
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=403,
                title="AAL2 Authentication Required",
                detail="Second-factor authentication is required to change password.",
            )
        await require_aal2_freshness(
            db_session,
            principal,
            max_age_seconds=ADMIN_AAL2_MAX_AGE_SECONDS,
            aal2_required_detail="Second-factor authentication is required to change password.",
        )
        return

    if not has_existing_cred:
        # Prevent stale AAL1 SSO sessions from planting a persistent local password
        if principal.aal_level < AAL2_REQUIRED_LEVEL:
            raise ProblemException(
                code="REAUTH_REQUIRED",
                status=403,
                title="Recent Re-Authentication Required",
                detail=(
                    "Setting a local password on an account without an existing password "
                    "requires recent re-authentication or an active WebSudo (AAL2) session."
                ),
            )
        await require_aal2_freshness(
            db_session,
            principal,
            max_age_seconds=ADMIN_AAL2_MAX_AGE_SECONDS,
            aal2_required_detail=(
                "Setting a local password requires an active WebSudo (AAL2) session."
            ),
        )


@router.post("/auth/me/password")
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession | None, Depends(get_rls_session)] = None,
) -> JSONResponse:
    """Change own local password with fresh AAL2, re-auth, rate limits, and session revocation."""
    if getattr(principal, "mfa_pending", False):
        raise ProblemException(
            code="MFA_REQUIRED",
            status=401,
            title="Multi-Factor Authentication Required",
            detail="Session requires second-factor verification before changing password.",
        )

    async with _resolve_account_rls_session(request, principal, session) as db_session:
        admin_res = await db_session.execute(
            text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
        )
        is_server_admin = bool(admin_res.scalar_one())

        proj_admin_res = await db_session.execute(
            text(
                "SELECT EXISTS ("
                "  SELECT 1 FROM role_bindings "
                "  WHERE principal_id = ANY (app_effective_principal_set()) "
                "    AND role::text IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN')"
                ")"
            )
        )
        is_admin = is_server_admin or bool(proj_admin_res.scalar_one())

        min_len = ADMIN_MIN_PASSWORD_LENGTH if is_admin else USER_MIN_PASSWORD_LENGTH
        if len(body.new_password) < min_len:
            raise ProblemException(
                code="PASSWORD_TOO_SHORT",
                status=422,
                title="Password Too Short",
                detail=f"Password must be at least {min_len} characters.",
            )

        if body.current_password is not None and body.new_password == body.current_password:
            raise ProblemException(
                code="PASSWORD_UNCHANGED",
                status=422,
                title="Password Unchanged",
                detail="New password cannot be identical to current password.",
            )

        cred_res = await db_session.execute(
            text("SELECT * FROM kb_auth.local_get_credential_by_principal(:p_id)"),
            {"p_id": principal.principal_id},
        )
        cred = cred_res.mappings().first()

        status_res = await db_session.execute(
            text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
            {"p_id": principal.principal_id},
        )
        mfa_row = status_res.mappings().first()
        has_active_totp = bool(mfa_row and mfa_row["has_active_totp"])
        webauthn_count = int(mfa_row["webauthn_credential_count"]) if mfa_row else 0
        has_mfa = has_active_totp or (webauthn_count > 0)

        # Enforce fresh AAL2 (session_touch_aal2(..., FALSE), <= 900s) before password oracle checks
        await _enforce_password_change_aal2_policy(
            db_session,
            principal,
            is_admin=is_admin,
            has_mfa=has_mfa,
            has_existing_cred=cred is not None,
        )

        # CASCADING CONTRACT [CRYP-02]: KB_AUTH_PEPPER backs Argon2id password verification/hashing.
        pepper = _resolve_auth_pepper(request)

        if cred is not None and cred["password_hash"]:
            if not body.current_password:
                raise ProblemException(
                    code="CURRENT_PASSWORD_REQUIRED",
                    status=422,
                    title="Current Password Required",
                    detail="Current password is required to change password.",
                )
            limiter, limit_key = await _enforce_password_change_rate_limit(
                request, principal, pepper
            )
            is_valid = await verify_password(
                cred["password_hash"], body.current_password, pepper=pepper
            )
            if not is_valid:
                raise ProblemException(
                    code="INVALID_CREDENTIALS",
                    status=401,
                    title="Invalid Current Password",
                    detail="Current password is incorrect.",
                )
            await limiter.reset(PASSWORD_CHANGE_VERIFY, limit_key)

        new_hash = await hash_password(body.new_password, pepper=pepper)

        if cred is not None:
            await db_session.execute(
                text("SELECT kb_auth.local_set_password_hash(:p_id, :hash, :expected_hash)"),
                {
                    "p_id": principal.principal_id,
                    "hash": new_hash,
                    "expected_hash": cred["password_hash"],
                },
            )
        else:
            await _create_local_credential_no_overwrite(db_session, principal, new_hash)

        await db_session.execute(
            text("SELECT kb_auth.session_revoke_all_except(:p_id, :s_id)"),
            {
                "p_id": principal.principal_id,
                "s_id": principal.session_id,
            },
        )
        await _revoke_bootstrap_keys_for_principal(db_session, principal.principal_id)

        try:
            await record_activity(
                db_session,
                workspace_id=principal.workspace_id,
                actor_principal_id=principal.principal_id,
                event_type=ActivityEventType.USER_PASSWORD_CHANGED,
                payload={"principal_id": str(principal.principal_id)},
            )
        except Exception:
            logger.debug("Failed to record USER_PASSWORD_CHANGED activity", exc_info=True)

    return JSONResponse(
        content={
            "success": True,
            "message": "Password changed successfully.",
        }
    )


SURROGATE_MIN = 0xD800
SURROGATE_MAX = 0xDFFF
MAX_CUSTOM_NOTES_BYTES = 4096


def _validate_custom_notes(notes: str) -> str:
    """Validate UTF-16 surrogates, check byte bound, and strip invisible control characters."""
    for char in notes:
        cp = ord(char)
        if SURROGATE_MIN <= cp <= SURROGATE_MAX:
            raise ProblemException(
                code="INVALID_UTF8_SURROGATE",
                status=422,
                title="Invalid UTF-8 Surrogate",
                detail="custom_notes contains invalid UTF-16 surrogate characters.",
            )
    encoded_len = len(notes.encode("utf-8"))
    if encoded_len > MAX_CUSTOM_NOTES_BYTES:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=422,
            title="Payload Too Large",
            detail=(
                f"custom_notes UTF-8 byte length {encoded_len} exceeds maximum "
                f"{MAX_CUSTOM_NOTES_BYTES} bytes."
            ),
        )
    sanitized, _, _ = strip_invisible_and_control_chars(
        notes, max_input_bytes=MAX_CUSTOM_NOTES_BYTES
    )
    return sanitized


class AgentOnboardingPrefs(BaseModel):
    """Per-user onboarding preferences for AI coding agents."""

    model_config = ConfigDict(extra="forbid")

    scope: Literal["local_only", "global_allowed"] = Field(
        default="local_only",
        description="Persistence scope boundary (defaults strictly to local project folder)",
    )
    execution_mode: Literal["single_thread", "teamwork", "swarm"] = Field(
        default="swarm",
        description="Preferred execution topology",
    )
    model_strategy: Literal["quota_sipping_flash", "hybrid", "unconstrained_max"] = Field(
        default="quota_sipping_flash",
        description="Model tier and token allocation strategy",
    )
    qa_rigor: Literal["standard", "strict_forensic"] = Field(
        default="strict_forensic",
        description="QA verification and coverage gate rigor",
    )
    custom_notes: str = Field(
        default="",
        max_length=4096,
        description="Custom onboarding instructions or constraints (max 4096 bytes)",
    )
    level: OnboardingLevel | None = Field(
        default=None,
        description="Optional 4-level onboarding automation tier (level_1_manual..level_4_factory)",
    )
    install_ticket_skill: bool | None = Field(
        default=None,
        description="Optional override for installing the kanban-ticket skill",
    )
    install_manager_skill: bool | None = Field(
        default=None,
        description="Optional override for installing the kanban-agent-manager skill",
    )
    planning_subagents: PlanningSubagentsMode | None = Field(
        default=None,
        description="Optional override for planning sub-agent consultation (none|single|multi)",
    )
    enable_closing_gates: bool | None = Field(
        default=None,
        description="Optional override for reality-checker closing gates",
    )
    execution_topology: ExecutionTopology | None = Field(
        default=None,
        description="Optional override for execution topology (single_thread|teamwork|swarm)",
    )
    persistence_scope: PersistenceScope | None = Field(
        default=None,
        description="Optional override for skill persistence scope (local_only|global_allowed)",
    )

    def to_cast_config(self) -> OnboardingCastConfig:
        """Deterministically hydrate OnboardingCastConfig from modern or legacy prefs."""
        if self.level is not None:
            level: OnboardingLevel = self.level
            kwargs: dict[str, Any] = {"level": level}
        else:
            if self.qa_rigor == "strict_forensic" or self.execution_mode == "swarm":
                level = "level_4_factory"
            elif self.execution_mode == "teamwork":
                level = "level_3_plan_exec"
            else:
                level = "level_2_exec"
            kwargs = {
                "level": level,
                "execution_topology": self.execution_topology or self.execution_mode,
                "persistence_scope": self.persistence_scope or self.scope,
                "enable_closing_gates": (
                    self.enable_closing_gates
                    if self.enable_closing_gates is not None
                    else (self.qa_rigor == "strict_forensic")
                ),
            }

        for field_name in (
            "install_ticket_skill",
            "install_manager_skill",
            "planning_subagents",
            "enable_closing_gates",
            "execution_topology",
            "persistence_scope",
        ):
            val = getattr(self, field_name)
            if val is not None:
                kwargs[field_name] = val
        return OnboardingCastConfig(**kwargs)


class AgentOnboardingPrefsPatch(BaseModel):
    """Partial update payload for per-user agent onboarding preferences."""

    model_config = ConfigDict(extra="forbid")

    scope: Literal["local_only", "global_allowed"] | None = Field(
        default=None,
        description="Persistence scope boundary (defaults strictly to local project folder)",
    )
    execution_mode: Literal["single_thread", "teamwork", "swarm"] | None = Field(
        default=None,
        description="Preferred execution topology",
    )
    model_strategy: Literal["quota_sipping_flash", "hybrid", "unconstrained_max"] | None = Field(
        default=None,
        description="Model tier and token allocation strategy",
    )
    qa_rigor: Literal["standard", "strict_forensic"] | None = Field(
        default=None,
        description="QA verification and coverage gate rigor",
    )
    custom_notes: str | None = Field(
        default=None,
        max_length=4096,
        description="Custom onboarding instructions or constraints (max 4096 bytes)",
    )
    level: OnboardingLevel | None = Field(
        default=None,
        description="Optional 4-level onboarding automation tier (level_1_manual..level_4_factory)",
    )
    install_ticket_skill: bool | None = Field(
        default=None,
        description="Optional override for installing the kanban-ticket skill",
    )
    install_manager_skill: bool | None = Field(
        default=None,
        description="Optional override for installing the kanban-agent-manager skill",
    )
    planning_subagents: PlanningSubagentsMode | None = Field(
        default=None,
        description="Optional override for planning sub-agent consultation (none|single|multi)",
    )
    enable_closing_gates: bool | None = Field(
        default=None,
        description="Optional override for reality-checker closing gates",
    )
    execution_topology: ExecutionTopology | None = Field(
        default=None,
        description="Optional override for execution topology (single_thread|teamwork|swarm)",
    )
    persistence_scope: PersistenceScope | None = Field(
        default=None,
        description="Optional override for skill persistence scope (local_only|global_allowed)",
    )


AchievementToastMode = Literal["all", "rare_plus", "silent"]
MAX_PINNED_ACHIEVEMENTS: Final[int] = 3
_VALID_TOAST_MODES: Final[frozenset[str]] = frozenset({"all", "rare_plus", "silent"})


def _normalize_toast_mode(raw: object) -> AchievementToastMode:
    val = str(raw).lower() if raw is not None else "all"
    if val in _VALID_TOAST_MODES:
        return cast("AchievementToastMode", val)
    return "all"


def _parse_stored_pinned_ids(raw: object) -> list[str]:
    items: list[object]
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if not isinstance(decoded, list):
            return []
        items = decoded
    else:
        return []

    out: list[str] = []
    for item in items:
        try:
            parsed = uuid.UUID(str(item))
        except ValueError:
            continue
        out.append(str(parsed))
        if len(out) >= MAX_PINNED_ACHIEVEMENTS:
            break
    return out


def _validate_pinned_achievement_uuids(raw_ids: list[str]) -> list[uuid.UUID]:
    """Validate max count (<=3), UUID syntax, and uniqueness of pinned achievement IDs."""
    if len(raw_ids) > MAX_PINNED_ACHIEVEMENTS:
        raise ProblemException(
            code="PINNED_LIMIT_EXCEEDED",
            status=422,
            title="Pinned Achievement Limit Exceeded",
            detail=f"At most {MAX_PINNED_ACHIEVEMENTS} achievements may be pinned.",
        )

    parsed_uuids: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for raw_id in raw_ids:
        try:
            parsed = uuid.UUID(str(raw_id))
        except ValueError as exc:
            raise ProblemException(
                code="INVALID_ACHIEVEMENT_ID",
                status=422,
                title="Invalid Achievement ID",
                detail=f"Achievement ID '{raw_id}' is not a valid UUID.",
            ) from exc
        if parsed in seen:
            raise ProblemException(
                code="DUPLICATE_PINNED_ACHIEVEMENT",
                status=422,
                title="Duplicate Pinned Achievement",
                detail="Pinned achievement IDs must be unique.",
            )
        seen.add(parsed)
        parsed_uuids.append(parsed)
    return parsed_uuids


def _parse_focus_mute_until(raw: object, *, now_utc: datetime | None = None) -> datetime | None:
    """Normalize stored achievement_focus_mute_until; drop already-expired mutes."""
    if not isinstance(raw, datetime):
        return None
    dt = raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
    ref = now_utc or datetime.now(UTC)
    if dt <= ref:
        return None
    return dt


def _format_focus_mute_until(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


class UserPreferencesResponse(BaseModel):
    """Response containing user preferences."""

    model_config = ConfigDict(extra="forbid")

    principal_id: str
    workspace_id: str
    agent_onboarding_prefs: AgentOnboardingPrefs
    achievement_toast_mode: AchievementToastMode = "all"
    pinned_achievement_ids: list[str] = Field(default_factory=list)
    focus_mute_until: str | None = None


class UpdateUserPreferencesRequest(BaseModel):
    """Payload for updating user preferences."""

    model_config = ConfigDict(extra="forbid")

    agent_onboarding_prefs: AgentOnboardingPrefsPatch | None = None
    scope: Literal["local_only", "global_allowed"] | None = None
    execution_mode: Literal["single_thread", "teamwork", "swarm"] | None = None
    model_strategy: Literal["quota_sipping_flash", "hybrid", "unconstrained_max"] | None = None
    qa_rigor: Literal["standard", "strict_forensic"] | None = None
    custom_notes: str | None = None
    level: OnboardingLevel | None = None
    install_ticket_skill: bool | None = None
    install_manager_skill: bool | None = None
    planning_subagents: PlanningSubagentsMode | None = None
    enable_closing_gates: bool | None = None
    execution_topology: ExecutionTopology | None = None
    persistence_scope: PersistenceScope | None = None
    achievement_toast_mode: AchievementToastMode | None = None
    pinned_achievement_ids: list[str] | None = None
    focus_mute_minutes: int | None = Field(default=None, ge=0, le=1440)


@router.get(
    "/users/me/preferences",
    response_model=UserPreferencesResponse,
    summary="Get Current User Preferences",
    description=(
        "Retrieve per-user preferences including agent onboarding and Meatloaf achievement "
        "settings under FORCE RLS."
    ),
)
async def get_user_preferences(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession | None, Depends(get_rls_session)] = None,
) -> UserPreferencesResponse:
    """Retrieve personal preferences for the authenticated principal."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    prefs_dict: dict[str, Any] = {}
    toast_mode: AchievementToastMode = "all"
    pinned_ids: list[str] = []
    focus_mute_dt: datetime | None = None

    if session is not None:
        prefs_dict, toast_mode, pinned_ids, focus_mute_dt = await _load_user_preferences_state(
            session, principal, None
        )
    elif session_factory is not None:
        rls_ctx = _build_rls_context_from_principal(principal)
        async with session_factory.session(rls_ctx) as db_session:
            prefs_dict, toast_mode, pinned_ids, focus_mute_dt = await _load_user_preferences_state(
                db_session, principal, None
            )

    active_prefs = AgentOnboardingPrefs(**prefs_dict) if prefs_dict else AgentOnboardingPrefs()
    return UserPreferencesResponse(
        principal_id=str(principal.principal_id),
        workspace_id=str(principal.workspace_id),
        agent_onboarding_prefs=active_prefs,
        achievement_toast_mode=toast_mode,
        pinned_achievement_ids=pinned_ids,
        focus_mute_until=_format_focus_mute_until(focus_mute_dt),
    )


async def _load_user_preferences_state(
    db_session: AsyncSession,
    principal: PrincipalContext,
    requested_pinned_uuids: list[uuid.UUID] | None,
) -> tuple[dict[str, Any], AchievementToastMode, list[str], datetime | None]:
    """Load current user preferences and validate requested pinned achievements under RLS."""
    prefs_dict: dict[str, Any] = {}
    toast_mode: AchievementToastMode = "all"
    pinned_ids: list[str] = []
    focus_mute_dt: datetime | None = None

    res = await db_session.execute(
        text(
            "SELECT agent_onboarding_prefs_json FROM public.user_preferences "
            "WHERE principal_id = :p_id AND workspace_id = :ws_id"
        ),
        {"p_id": principal.principal_id, "ws_id": principal.workspace_id},
    )
    raw_prefs = res.scalar_one_or_none()
    if isinstance(raw_prefs, dict):
        prefs_dict = raw_prefs

    try:
        async with db_session.begin_nested():
            ach_res = await db_session.execute(
                text(
                    "SELECT achievement_toast_mode, pinned_achievement_ids, "
                    "       achievement_focus_mute_until "
                    "FROM public.user_preferences "
                    "WHERE principal_id = :p_id AND workspace_id = :ws_id"
                ),
                {"p_id": principal.principal_id, "ws_id": principal.workspace_id},
            )
            ach_row = ach_res.mappings().first()
            toast_mode, pinned_ids, focus_mute_dt = _parse_achievement_pref_row(ach_row)
    except SQLAlchemyError:
        toast_mode, pinned_ids, focus_mute_dt = ("all", [], None)

    if requested_pinned_uuids:
        owned_res = await db_session.execute(
            text(
                "SELECT achievement_id "
                "FROM public.user_achievements "
                "WHERE principal_id = :p_id "
                "  AND workspace_id = :ws_id "
                "  AND achievement_id = ANY(CAST(:ach_ids AS uuid[]))"
            ),
            {
                "p_id": principal.principal_id,
                "ws_id": principal.workspace_id,
                "ach_ids": requested_pinned_uuids,
            },
        )
        owned_ids = {row[0] for row in owned_res.fetchall()}
        missing = [str(uid) for uid in requested_pinned_uuids if uid not in owned_ids]
        if missing:
            raise ProblemException(
                code="ACHIEVEMENT_NOT_UNLOCKED",
                status=422,
                title="Achievement Not Unlocked",
                detail="Only achievements you have unlocked may be pinned.",
            )

    return prefs_dict, toast_mode, pinned_ids, focus_mute_dt


async def _persist_user_preferences_state(
    db_session: AsyncSession,
    principal: PrincipalContext,
    prefs_response: UserPreferencesResponse,
    *,
    focus_mute_dt: datetime | None,
    has_achievement_patch: bool,
) -> None:
    """Persist updated user preferences and achievement display settings under FORCE RLS."""
    await db_session.execute(
        text(
            "INSERT INTO public.user_preferences ("
            "  principal_id, workspace_id, agent_onboarding_prefs_json, updated_at"
            ") VALUES ("
            "  :p_id, :ws_id, CAST(:prefs_json AS jsonb), clock_timestamp()"
            ") ON CONFLICT (principal_id) DO UPDATE SET "
            "  agent_onboarding_prefs_json = EXCLUDED.agent_onboarding_prefs_json, "
            "  updated_at = clock_timestamp()"
        ),
        {
            "p_id": principal.principal_id,
            "ws_id": principal.workspace_id,
            "prefs_json": json.dumps(prefs_response.agent_onboarding_prefs.model_dump()),
        },
    )
    try:
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "UPDATE public.user_preferences "
                    "SET achievement_toast_mode = :toast_mode, "
                    "    pinned_achievement_ids = CAST(:pinned_json AS jsonb), "
                    "    achievement_focus_mute_until = :focus_mute_until, "
                    "    updated_at = clock_timestamp() "
                    "WHERE principal_id = :p_id AND workspace_id = :ws_id"
                ),
                {
                    "p_id": principal.principal_id,
                    "ws_id": principal.workspace_id,
                    "toast_mode": prefs_response.achievement_toast_mode,
                    "pinned_json": json.dumps(prefs_response.pinned_achievement_ids),
                    "focus_mute_until": focus_mute_dt,
                },
            )
    except SQLAlchemyError:
        if has_achievement_patch:
            raise


def _resolve_optional_patch_field(
    active: AgentOnboardingPrefs,
    body: UpdateUserPreferencesRequest,
    nested: AgentOnboardingPrefsPatch | None,
    field_name: str,
) -> Any:  # noqa: ANN401
    """Resolve an optional preference override preserving explicit null resets."""
    if field_name in body.model_fields_set:
        return getattr(body, field_name)
    if nested is not None and field_name in nested.model_fields_set:
        return getattr(nested, field_name)
    return getattr(active, field_name)


def _merge_agent_onboarding_prefs(
    active: AgentOnboardingPrefs,
    body: UpdateUserPreferencesRequest,
) -> AgentOnboardingPrefs:
    """Merge active preferences with partial nested and top-level patch fields."""
    nested = body.agent_onboarding_prefs
    scope = (
        body.scope
        if body.scope is not None
        else (nested.scope if nested and nested.scope is not None else active.scope)
    )
    mode = (
        body.execution_mode
        if body.execution_mode is not None
        else (
            nested.execution_mode
            if nested and nested.execution_mode is not None
            else active.execution_mode
        )
    )
    strat = (
        body.model_strategy
        if body.model_strategy is not None
        else (
            nested.model_strategy
            if nested and nested.model_strategy is not None
            else active.model_strategy
        )
    )
    rigor = (
        body.qa_rigor
        if body.qa_rigor is not None
        else (nested.qa_rigor if nested and nested.qa_rigor is not None else active.qa_rigor)
    )
    notes_raw = (
        body.custom_notes
        if body.custom_notes is not None
        else (
            nested.custom_notes
            if nested and nested.custom_notes is not None
            else active.custom_notes
        )
    )
    sanitized_notes = _validate_custom_notes(notes_raw)
    return AgentOnboardingPrefs(
        scope=scope,
        execution_mode=mode,
        model_strategy=strat,
        qa_rigor=rigor,
        custom_notes=sanitized_notes,
        level=_resolve_optional_patch_field(active, body, nested, "level"),
        install_ticket_skill=_resolve_optional_patch_field(
            active, body, nested, "install_ticket_skill"
        ),
        install_manager_skill=_resolve_optional_patch_field(
            active, body, nested, "install_manager_skill"
        ),
        planning_subagents=_resolve_optional_patch_field(
            active, body, nested, "planning_subagents"
        ),
        enable_closing_gates=_resolve_optional_patch_field(
            active, body, nested, "enable_closing_gates"
        ),
        execution_topology=_resolve_optional_patch_field(
            active, body, nested, "execution_topology"
        ),
        persistence_scope=_resolve_optional_patch_field(active, body, nested, "persistence_scope"),
    )


def _parse_achievement_pref_row(
    ach_row: RowMapping | Mapping[str, object] | None,
) -> tuple[AchievementToastMode, list[str], datetime | None]:
    if not ach_row:
        return "all", [], None
    return (
        _normalize_toast_mode(ach_row.get("achievement_toast_mode")),
        _parse_stored_pinned_ids(ach_row.get("pinned_achievement_ids")),
        _parse_focus_mute_until(ach_row.get("achievement_focus_mute_until")),
    )


def _resolve_focus_mute_until(
    focus_mute_minutes: int | None,
    current_mute: datetime | None,
) -> datetime | None:
    if focus_mute_minutes is None:
        return current_mute
    if focus_mute_minutes == 0:
        return None
    return datetime.now(UTC) + timedelta(minutes=focus_mute_minutes)


@router.patch(
    "/users/me/preferences",
    response_model=UserPreferencesResponse,
    summary="Update Current User Preferences",
    description=(
        "Update per-user preferences including agent onboarding and Meatloaf achievement "
        "settings under FORCE RLS."
    ),
)
async def update_user_preferences(
    body: UpdateUserPreferencesRequest,
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession | None, Depends(get_rls_session)] = None,
) -> UserPreferencesResponse:
    """Update personal preferences for the authenticated principal."""
    _require_unconfined_human_session(principal)

    requested_pinned_uuids: list[uuid.UUID] | None = None
    if body.pinned_achievement_ids is not None:
        requested_pinned_uuids = _validate_pinned_achievement_uuids(body.pinned_achievement_ids)

    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if requested_pinned_uuids and session is None and session_factory is None:
        raise ProblemException(
            code="ACHIEVEMENT_NOT_UNLOCKED",
            status=422,
            title="Achievement Not Unlocked",
            detail="Only achievements you have unlocked may be pinned.",
        )

    current_prefs_dict: dict[str, Any] = {}
    current_toast_mode: AchievementToastMode = "all"
    current_pinned_ids: list[str] = []
    current_focus_mute_dt: datetime | None = None

    if session is not None:
        (
            current_prefs_dict,
            current_toast_mode,
            current_pinned_ids,
            current_focus_mute_dt,
        ) = await _load_user_preferences_state(session, principal, requested_pinned_uuids)
    elif session_factory is not None:
        rls_ctx = _build_rls_context_from_principal(principal)
        async with session_factory.session(rls_ctx) as db_session:
            (
                current_prefs_dict,
                current_toast_mode,
                current_pinned_ids,
                current_focus_mute_dt,
            ) = await _load_user_preferences_state(db_session, principal, requested_pinned_uuids)

    active_prefs = (
        AgentOnboardingPrefs(**current_prefs_dict) if current_prefs_dict else AgentOnboardingPrefs()
    )
    updated_prefs = _merge_agent_onboarding_prefs(active_prefs, body)
    updated_toast_mode = (
        body.achievement_toast_mode
        if body.achievement_toast_mode is not None
        else current_toast_mode
    )
    updated_pinned_ids = (
        [str(uid) for uid in requested_pinned_uuids]
        if requested_pinned_uuids is not None
        else current_pinned_ids
    )
    updated_focus_mute_dt = _resolve_focus_mute_until(
        body.focus_mute_minutes, current_focus_mute_dt
    )
    has_achievement_patch = (
        body.achievement_toast_mode is not None
        or body.pinned_achievement_ids is not None
        or body.focus_mute_minutes is not None
    )

    prefs_response = UserPreferencesResponse(
        principal_id=str(principal.principal_id),
        workspace_id=str(principal.workspace_id),
        agent_onboarding_prefs=updated_prefs,
        achievement_toast_mode=updated_toast_mode,
        pinned_achievement_ids=updated_pinned_ids,
        focus_mute_until=_format_focus_mute_until(updated_focus_mute_dt),
    )

    if session is not None:
        await _persist_user_preferences_state(
            session,
            principal,
            prefs_response,
            focus_mute_dt=updated_focus_mute_dt,
            has_achievement_patch=has_achievement_patch,
        )
        await session.commit()
    elif session_factory is not None:
        rls_ctx = _build_rls_context_from_principal(principal)
        async with session_factory.session(rls_ctx) as db_session:
            await _persist_user_preferences_state(
                db_session,
                principal,
                prefs_response,
                focus_mute_dt=updated_focus_mute_dt,
                has_achievement_patch=has_achievement_patch,
            )

    return prefs_response


class ProjectOrderPutRequest(BaseModel):
    """Payload for PUT /api/v1/users/me/project-order (KAN-623)."""

    model_config = ConfigDict(extra="forbid")

    project_keys: list[str] = Field(
        default_factory=list,
        max_length=MAX_PROJECT_ORDER_INPUT_KEYS,
        description=(
            "Ordered list of project identifier keys "
            "(validated against IDENTIFIER_PATTERN, deduplicated preserving order, capped at 500)"
        ),
    )

    @field_validator("project_keys")
    @classmethod
    def _validate_and_normalize_project_keys(cls, value: list[str]) -> list[str]:
        """Validate every key against IDENTIFIER_PATTERN, dedupe preserving order, cap at 500."""
        seen: set[str] = set()
        normalized: list[str] = []
        for raw_key in value:
            if not _PROJECT_KEY_RE.fullmatch(raw_key):
                msg = f"Invalid project identifier: {raw_key!r}"
                raise ValueError(msg)
            if raw_key not in seen:
                seen.add(raw_key)
                normalized.append(raw_key)
        return normalized[:MAX_PROJECT_ORDER_KEYS]


class ProjectOrderResponse(BaseModel):
    """Response for PUT /api/v1/users/me/project-order (KAN-623)."""

    model_config = ConfigDict(extra="forbid")

    project_keys: list[str] = Field(
        default_factory=list,
        description="Normalized ordered project identifier keys persisted for the caller",
    )


@router.put(
    "/users/me/project-order",
    response_model=ProjectOrderResponse,
    summary="Update Current User Project Order",
    description=(
        "Persist per-user project display order in user_preferences.project_order_json "
        "under FORCE RLS (available to any authenticated workspace user at standard AAL1)."
    ),
)
async def put_user_project_order(
    body: ProjectOrderPutRequest,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> ProjectOrderResponse:
    """Upsert (caller.principal_id, caller.workspace_id) project_order_json and return list."""
    _require_unconfined_human_session(principal)
    normalized_keys = body.project_keys
    await session.execute(
        text(
            "INSERT INTO public.user_preferences ("
            "  principal_id, workspace_id, project_order_json, updated_at"
            ") VALUES ("
            "  :p_id, :ws_id, CAST(:order_json AS jsonb), clock_timestamp()"
            ") ON CONFLICT (principal_id) DO UPDATE SET "
            "  project_order_json = EXCLUDED.project_order_json, "
            "  updated_at = clock_timestamp()"
        ),
        {
            "p_id": principal.principal_id,
            "ws_id": principal.workspace_id,
            "order_json": json.dumps(normalized_keys),
        },
    )
    await session.commit()
    return ProjectOrderResponse(project_keys=normalized_keys)
