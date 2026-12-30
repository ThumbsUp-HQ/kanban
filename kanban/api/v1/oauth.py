# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""OAuth 2.1 authorization server endpoints, token exchange & grant deauth (KB-P4-02b)."""

from __future__ import annotations

import base64
import contextlib
import logging
import os
import secrets
import time
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, delete, event, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

from database.models.oauth import (
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthDeviceCode,
    OAuthGrant,
    OAuthRefreshToken,
    OAuthRevokedJti,
)
from database.models.projects import Project
from kanban.api.deps import DenyAllResolver, PrincipalContext, get_principal, get_rls_session
from kanban.api.problems import ProblemException, not_found
from kanban.auth.mfa.policy import ADMIN_AAL2_MAX_AGE_SECONDS, require_admin_aal2
from kanban.auth.sessions.csrf import verify_same_origin_request
from kanban.logging import sanitize_log_arg
from kanban.oauth.device import (
    activate_device_code,
    create_device_authorization,
    enforce_device_rate_limit,
    get_device_code_info,
    lookup_device_code_for_activation,
    poll_device_code,
)
from kanban.oauth.jwt import (
    ACCESS_TOKEN_TTL_SECONDS,
    get_jwks,
    mint_access_token,
    verify_access_token,
)
from kanban.oauth.server import (
    CODE_TTL_SECONDS,
    REFRESH_TOKEN_TTL_DAYS,
    SURFACE_SCOPES,
    OAuth2Error,
    enforce_oauth_rate_limit,
    enforce_registration_rate_limit,
    generate_client_secret,
    generate_consent_csrf_token,
    hash_client_secret,
    hash_token,
    mask_client_secret_prefix,
    parse_consent_csrf_scopes,
    parse_resource_target,
    parse_surface_from_resource,
    render_consent_screen,
    resolve_public_base_url,
    resolve_registered_redirect_uri,
    revoke_grant_family,
    validate_registration_redirect_uris,
    verify_client_secret,
    verify_consent_csrf_token,
    verify_pkce_s256,
)
from kanban.security.client_ip import resolve_client_ip
from kanban.security.keys import KeyMaterialError, load_key_material
from kanban.security.ratelimit.base import (
    OAUTH_DEVICE_AUTHORIZE_IP,
    OAUTH_REVOKE_IP,
    OAUTH_TOKEN_IP,
    RateLimiter,
)
from kanban.services.activity import ActivityEventType, record_activity


def _parse_uuid_param(raw_value: str, *, param_name: str) -> uuid.UUID:
    """Parse a UUID parameter or fail closed with OAuth2Error(invalid_request)."""
    try:
        return uuid.UUID(raw_value)
    except ValueError as exc:
        err = "invalid_request"
        desc = f"Invalid {param_name} UUID"
        raise OAuth2Error(err, desc, 400) from exc


def _check_no_token_in_query(request: Request) -> None:
    """Verify that access_token is not present in URL query parameters."""
    if "access_token" in request.query_params:
        err = "invalid_request"
        desc = "access_token parameter in query string is strictly forbidden"
        raise OAuth2Error(err, desc, 400)


oauth_root_router = APIRouter(
    tags=["oauth-server"],
    dependencies=[Depends(_check_no_token_in_query)],
)
oauth_v1_router = APIRouter(
    tags=["oauth-grants"],
    dependencies=[Depends(_check_no_token_in_query)],
)

from kanban.api.v1.admin.workload_identities import (  # noqa: E402
    router as admin_workload_identities_router,
)

oauth_v1_router.include_router(admin_workload_identities_router)

__all__ = [
    "OAuth2Error",
    "oauth_root_router",
    "oauth_v1_router",
]

_REQUIRED_AAL_LEVEL: Final[int] = 2
MIN_CODE_CHALLENGE_LEN: Final[int] = 43
MAX_CODE_CHALLENGE_LEN: Final[int] = 128
MAX_STATE_LEN: Final[int] = 4096
_logger: Final[logging.Logger] = logging.getLogger(__name__)


async def _lookup_oauth_client_by_client_id_rpc(
    session: AsyncSession,
    client_id: str,
) -> OAuthClient | None:
    """Lookup OAuth client via SECURITY DEFINER helper on live PG sessions."""
    if not _is_real_pg_session(session):
        stmt_client = select(OAuthClient).where(OAuthClient.client_id == client_id)
        return (await session.execute(stmt_client)).scalar_one_or_none()

    row = (
        await session.execute(
            text(
                "SELECT id, workspace_id, client_id, client_name, client_type, "
                "redirect_uris, status, pkce_enforce "
                "FROM lookup_oauth_client_by_client_id(:cid)"
            ),
            {"cid": client_id},
        )
    ).first()
    if row is None:
        return None
    return OAuthClient(
        id=row[0],
        workspace_id=row[1],
        client_id=row[2],
        client_name=row[3],
        client_type=row[4],
        redirect_uris=list(row[5]),
        status=row[6],
        pkce_enforce=row[7],
    )


def _is_real_pg_session(session: AsyncSession) -> bool:
    """Return True when session is a live SQLAlchemy AsyncSession rather than a test mock."""
    session_obj: object = session
    return isinstance(session_obj, AsyncSession) and not hasattr(session_obj, "assert_called")


async def _persist_registered_oauth_client(
    session: AsyncSession,
    client_record: OAuthClient,
) -> None:
    """Persist dynamically registered OAuth client via RPC on live PG or ORM on mocks."""
    if _is_real_pg_session(session):
        await session.execute(
            text(
                "SELECT register_oauth_client_unauth("
                "  :cid, :cname, :ctype, :shash, :sprefix, :ruris, :status"
                ")"
            ),
            {
                "cid": client_record.client_id,
                "cname": client_record.client_name,
                "ctype": client_record.client_type,
                "shash": client_record.client_secret_hash,
                "sprefix": client_record.client_secret_prefix,
                "ruris": list(client_record.redirect_uris),
                "status": client_record.status,
            },
        )
    else:
        session.add(client_record)
    await session.commit()


Caller = Annotated[PrincipalContext, Depends(get_principal)]
Session = Annotated[AsyncSession, Depends(get_rls_session)]


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield database session for machine/unauthenticated OAuth endpoints."""
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)
    async with session_factory.sessionmaker() as session:
        session.info["rls_bound"] = True

        @event.listens_for(session.sync_session, "after_begin")
        def _keep_rls_bound(sess: Any, *args: Any) -> None:  # noqa: ANN401
            del args
            sess.info["rls_bound"] = True

        yield session


UnauthSession = Annotated[AsyncSession, Depends(get_db_session)]


async def _parse_request_payload(request: Request) -> dict[str, Any]:
    """Parse form data or JSON body without external multipart parser."""
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        with contextlib.suppress(Exception):
            body = await request.json()
            return dict(body) if isinstance(body, dict) else {}
        return {}

    body_bytes = await request.body()
    if not body_bytes:
        return {}

    body_str = body_bytes.decode("utf-8", errors="replace")
    parsed = urllib.parse.parse_qs(body_str, keep_blank_values=True)
    res: dict[str, Any] = {}
    for k, v in parsed.items():
        res[k] = v[0] if len(v) == 1 else v
    if "scopes" in parsed:
        res["scopes"] = parsed["scopes"]
    return res


async def _require_admin_aal2(caller: PrincipalContext, session: AsyncSession) -> None:
    """Enforce AAL2 authentication and workspace/server admin role."""
    if caller.aal_level < _REQUIRED_AAL_LEVEL:
        raise ProblemException(
            code="AAL2_REQUIRED",
            status=403,
            title="AAL2 Required",
            detail="Managing OAuth credentials requires AAL2 authentication.",
        )

    stmt = text("SELECT app_principal_has_role(NULL, CAST(:roles AS text[]))")
    roles = ["SERVER_ADMIN", "WORKSPACE_ADMIN"]
    is_admin = (await session.execute(stmt, {"roles": roles})).scalar_one()
    if not is_admin:
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Forbidden",
            detail="Caller lacks required workspace admin role.",
        )


def _oauth_admin_error_description(err_code: str) -> str:
    """Map internal admin OAuth denial code to canonical OAuth2 error_description."""
    if err_code == "AAL2_STALE":
        return "aal2_stale"
    if err_code == "AAL2_REQUIRED":
        return "aal2_required"
    return "admin_role_required"


async def _check_admin_oauth_access(
    session: AsyncSession,
    caller: PrincipalContext,
    *,
    project_id: uuid.UUID | None = None,
    check_role: bool = True,
) -> tuple[str, str] | None:
    """Enforce interactive AAL2 freshness and optional admin role for surface='admin'."""
    if caller.is_mcp_credential or caller.credential_boundary is not None:
        return (
            "FORBIDDEN",
            "Authorizing admin OAuth access requires an interactive browser session.",
        )

    if caller.aal_level < _REQUIRED_AAL_LEVEL:
        return (
            "AAL2_REQUIRED",
            "Admin OAuth authorization requires fresh AAL2 authentication.",
        )

    if caller.session_id is not None:
        touch_res = await session.execute(
            text("SELECT aal2_active FROM kb_auth.session_touch_aal2(:sid, :idle, 14400, FALSE)"),
            {"sid": caller.session_id, "idle": ADMIN_AAL2_MAX_AGE_SECONDS},
        )
        row = touch_res.mappings().first()
        if not (bool(row["aal2_active"]) if row else False):
            return (
                "AAL2_STALE",
                "Your AAL2 session has expired; please re-verify MFA to continue.",
            )
    elif caller.aal2_verified_at is not None:
        verified_at = caller.aal2_verified_at
        if verified_at.tzinfo is None:
            verified_at = verified_at.replace(tzinfo=UTC)
        if (datetime.now(UTC) - verified_at).total_seconds() > ADMIN_AAL2_MAX_AGE_SECONDS:
            return (
                "AAL2_STALE",
                "Your AAL2 session has expired; please re-verify MFA to continue.",
            )

    if check_role:
        roles = (
            ["SERVER_ADMIN", "WORKSPACE_ADMIN", "PROJECT_ADMIN"]
            if project_id is not None
            else ["SERVER_ADMIN", "WORKSPACE_ADMIN"]
        )
        stmt_role = text("SELECT app_principal_has_role(:p_id, CAST(:roles AS text[]))")
        is_admin = bool(
            (await session.execute(stmt_role, {"p_id": project_id, "roles": roles})).scalar_one()
        )
        if not is_admin:
            return (
                "FORBIDDEN",
                "Authorizing admin OAuth access requires an administrative role.",
            )

    return None


# =========================================================================
# Schemas
# =========================================================================


class OAuthClientRegisterRequest(BaseModel):
    """Payload for RFC 7591 dynamic client registration."""

    model_config = ConfigDict(extra="ignore")

    client_name: str | None = Field(default=None, max_length=200)
    redirect_uris: list[str] = Field(min_length=1)
    client_type: Literal["public", "confidential"] = "public"
    grant_types: list[str] | None = None
    response_types: list[str] | None = None
    token_endpoint_auth_method: str | None = None
    scope: str | None = None
    client_uri: str | None = None
    logo_uri: str | None = None
    contacts: list[str] | None = None
    tos_uri: str | None = None
    policy_uri: str | None = None
    jwks_uri: str | None = None
    software_id: str | None = Field(default=None, max_length=200)
    software_version: str | None = Field(default=None, max_length=100)


class OAuthClientRegisterResponse(BaseModel):
    """Registered client details returned on HTTP 201."""

    model_config = ConfigDict(extra="ignore")

    client_id: str
    client_name: str
    client_type: str = "public"
    redirect_uris: list[str]
    status: str
    grant_types: list[str] | None = None
    response_types: list[str] | None = None
    token_endpoint_auth_method: str = "none"  # noqa: S105
    client_secret: str | None = None
    client_secret_expires_at: int | None = None


class OAuthGrantResponse(BaseModel):
    """Details of an active or revoked OAuth grant."""

    model_config = ConfigDict(extra="ignore")

    id: uuid.UUID
    client_id: str
    client_name: str | None = None
    surface: str
    scopes: list[str]
    allowed_projects: list[uuid.UUID] | None = None
    created_at: datetime
    revoked_at: datetime | None = None


class AdminOAuthClientCreateRequest(BaseModel):
    """Payload for administrative registration of an OAuth 2.1 client (AAL2)."""

    model_config = ConfigDict(extra="forbid")

    client_name: str = Field(
        default="MCP Client",
        max_length=128,
        description="Human-readable client application name",
    )
    redirect_uris: list[str] = Field(
        ...,
        min_length=1,
        description="List of redirect URIs using HTTPS or loopback HTTP",
    )
    client_type: str = Field(
        default="public",
        description="OAuth 2.1 client type (public or confidential)",
    )
    token_endpoint_auth_method: str = Field(
        default="none",
        description=(
            "Authentication method: 'none', 'private_key_jwt', "
            "'client_secret_basic', or 'client_secret_post'"
        ),
    )
    grant_types: list[str] | None = Field(
        default=None,
        description="Optional allowed grant types",
    )
    response_types: list[str] | None = Field(
        default=None,
        description="Optional allowed response types",
    )
    pkce_enforce: bool = Field(
        default=True,
        description="Mandate RFC 7636 PKCE S256",
    )
    access_token_ttl: int = Field(
        default=3600,
        ge=60,
        le=86400,
        description="Access token TTL in seconds",
    )


class OAuthClientPatchRequest(BaseModel):
    """Admin patch request for client approval."""

    model_config = ConfigDict(extra="ignore")

    status: (
        Literal["active", "pending_admin_approval", "disabled", "suspended", "revoked"] | None
    ) = None
    redirect_uris: list[str] | None = None
    client_name: str | None = None


class OAuthClientBulkDeleteRequest(BaseModel):
    """Payload for admin bulk deleting or purging OAuth clients."""

    model_config = ConfigDict(extra="ignore")

    client_ids: list[str] = Field(
        default_factory=list,
        description="Explicit client IDs to permanently delete",
    )
    purge_unused_dcr: bool = Field(
        default=False,
        description=(
            "Purge dynamic client registration clients with no active non-expired tokens or grants"
        ),
    )
    purge_revoked: bool = Field(
        default=False,
        description="Purge revoked clients with no active non-expired tokens or grants",
    )


# =========================================================================
# RFC 8414 & RFC 7591 Root Server Endpoints
# =========================================================================


@oauth_root_router.get(
    "/.well-known/oauth-authorization-server",
    summary="OAuth 2.1 Authorization Server Metadata (RFC 8414)",
)
@oauth_root_router.get(
    "/.well-known/oauth-authorization-server/{subpath:path}",
    summary="OAuth 2.1 Authorization Server Metadata with Subpath (RFC 8414)",
    include_in_schema=False,
)
@oauth_root_router.get(
    "/.well-known/openid-configuration",
    summary="OpenID Connect Discovery Metadata",
)
@oauth_root_router.get(
    "/.well-known/openid-configuration/{subpath:path}",
    summary="OpenID Connect Discovery Metadata with Subpath",
    include_in_schema=False,
)
async def oauth_as_metadata(request: Request, subpath: str | None = None) -> JSONResponse:
    """Return RFC 8414 authorization server discovery metadata."""
    del subpath
    _check_no_token_in_query(request)
    base_url = resolve_public_base_url(request)
    return JSONResponse(
        {
            "issuer": base_url,
            "authorization_endpoint": f"{base_url}/oauth/authorize",
            "token_endpoint": f"{base_url}/oauth/token",
            "revocation_endpoint": f"{base_url}/oauth/revoke",
            "registration_endpoint": f"{base_url}/oauth/register",
            "device_authorization_endpoint": f"{base_url}/oauth/device/authorize",
            "jwks_uri": f"{base_url}/oauth/jwks.json",
            "scopes_supported": [
                "agent:read",
                "agent:write",
                "docs:read",
                "docs:write",
                "admin:read",
                "admin:write",
                "admin:destructive",
            ],
            "code_challenge_methods_supported": ["S256"],
            "grant_types_supported": [
                "authorization_code",
                "refresh_token",
                "urn:ietf:params:oauth:grant-type:device_code",
                "urn:ietf:params:oauth:grant-type:token-exchange",
            ],
            "token_exchange_token_types_supported": [
                "urn:ietf:params:oauth:token-type:jwt",
                "urn:ietf:params:oauth:token-type:id_token",
            ],
            "response_types_supported": ["code"],
            "token_endpoint_auth_methods_supported": [
                "none",
                "client_secret_basic",
                "client_secret_post",
            ],
        },
        headers={
            "Cache-Control": "public, max-age=3600",
            "Vary": "Origin, Host, X-Forwarded-Host, X-Forwarded-Proto",
            "Access-Control-Allow-Origin": "*",
        },
    )


@oauth_root_router.get(
    "/oauth/jwks.json",
    summary="OAuth Public Key Set (JWKS)",
)
async def oauth_jwks(request: Request) -> JSONResponse:
    """Return RFC 7517 public JWKS for verifying ES256 access tokens."""
    _check_no_token_in_query(request)
    return JSONResponse(
        get_jwks(),
        headers={"Cache-Control": "public, max-age=3600"},
    )


def _get_request_app_state(request: Request) -> object:
    """Safely retrieve app.state from a Request without failing on bare ASGI scopes."""
    scope = getattr(request, "scope", None)
    app_obj = scope.get("app") if isinstance(scope, dict) else getattr(request, "app", None)
    return getattr(app_obj, "state", None) if app_obj is not None else None


def _resolve_oauth_client_ip(request: Request, *, bucket_ipv6: bool = True) -> str:
    """Resolve spoof-resistant client IP for OAuth routes using trusted_proxies policy."""
    state = _get_request_app_state(request)
    settings = getattr(state, "settings", None) if state is not None else None
    trusted_proxies: str | None = None
    if settings is not None:
        raw = getattr(settings, "trusted_proxies", None)
        if isinstance(raw, str) and raw.strip():
            trusted_proxies = raw
    return resolve_client_ip(
        request.scope,
        trusted_proxies=trusted_proxies,
        bucket_ipv6=bucket_ipv6,
    )


def _get_oauth_rate_limit_deps(request: Request) -> tuple[RateLimiter | None, bytes | None]:
    """Return (rate_limiter, session_hmac_key) from request.app.state."""
    state = _get_request_app_state(request)
    rate_limiter: RateLimiter | None = getattr(state, "rate_limiter", None) if state else None
    key_mat = getattr(state, "key_material", None) if state else None
    session_hmac_key: bytes | None = (
        getattr(key_mat, "session_hmac_key", None) if key_mat is not None else None
    )
    return rate_limiter, session_hmac_key


@oauth_root_router.post(
    "/oauth/register",
    status_code=status.HTTP_201_CREATED,
    summary="Dynamic Client Registration (RFC 7591)",
)
async def oauth_register_client(  # noqa: PLR0915
    request: Request,
    payload: OAuthClientRegisterRequest,
    session: UnauthSession,
) -> JSONResponse:
    """Register public or confidential OAuth 2.1 client with strict validation."""
    _check_no_token_in_query(request)

    # 1. Atomic fail-closed IP rate limiting (100/hr)
    client_ip = _resolve_oauth_client_ip(request)
    rate_limiter, session_hmac_key = _get_oauth_rate_limit_deps(request)
    await enforce_registration_rate_limit(
        rate_limiter,
        client_ip,
        session_hmac_key=session_hmac_key,
    )

    # 2. Redirect URI validation with structured rejection logging
    safe_ip = sanitize_log_arg(client_ip)
    try:
        validate_registration_redirect_uris(payload.redirect_uris)
    except OAuth2Error as exc:
        _logger.warning(
            "OAuth DCR registration rejected for IP %s: %s (uri_count=%d)",
            safe_ip,
            sanitize_log_arg(exc.description),
            len(payload.redirect_uris),
            extra={
                "client_ip": safe_ip,
                "rejection_reason": sanitize_log_arg(exc.error),
                "rejection_detail": sanitize_log_arg(exc.description),
                "uri_count": len(payload.redirect_uris),
            },
        )
        raise

    # 3. Grant types validation
    allowed_grants = {
        "authorization_code",
        "refresh_token",
        "urn:ietf:params:oauth:grant-type:device_code",
    }
    err_meta = "invalid_client_metadata"
    if payload.grant_types is not None:
        if not payload.grant_types:
            _logger.warning("OAuth DCR rejected: empty grant_types from IP %s", safe_ip)
            raise OAuth2Error(err_meta, "grant_types cannot be empty", 400)
        unsupported = [gt for gt in payload.grant_types if gt not in allowed_grants]
        if unsupported:
            _logger.warning(
                "OAuth DCR rejected: %d unsupported grant_types from IP %s",
                len(unsupported),
                safe_ip,
            )
            raise OAuth2Error(
                err_meta,
                f"Unsupported grant_types: {unsupported}",
                400,
            )

    # 4. Token endpoint auth method validation
    supported_methods = {
        "none",
        "private_key_jwt",
        "client_secret_basic",
        "client_secret_post",
    }
    if (
        payload.token_endpoint_auth_method is not None
        and payload.token_endpoint_auth_method not in supported_methods
    ):
        _logger.warning(
            "OAuth DCR rejected: unsupported token_endpoint_auth_method from IP %s",
            safe_ip,
            extra={"client_ip": safe_ip},
        )
        raise OAuth2Error(
            err_meta,
            f"Unsupported token_endpoint_auth_method '{payload.token_endpoint_auth_method}'",
            400,
        )

    is_confidential = (
        payload.client_type == "confidential"
        or payload.token_endpoint_auth_method in ("client_secret_basic", "client_secret_post")
    )

    eff_auth_method: str
    if is_confidential:
        eff_client_type = "confidential"
        eff_auth_method = (
            payload.token_endpoint_auth_method
            if payload.token_endpoint_auth_method in ("client_secret_basic", "client_secret_post")
            else "client_secret_basic"
        )
        raw_secret = generate_client_secret()
        secret_hash = hash_client_secret(raw_secret)
        secret_prefix = mask_client_secret_prefix(raw_secret)
    else:
        eff_client_type = "public"
        eff_auth_method = (
            payload.token_endpoint_auth_method
            if payload.token_endpoint_auth_method in ("none", "private_key_jwt")
            else "none"
        )
        raw_secret = None
        secret_hash = None
        secret_prefix = None

    eff_client_name = (
        payload.client_name.strip()
        if payload.client_name and payload.client_name.strip()
        else "MCP Client"
    )
    eff_grant_types = payload.grant_types or [
        "authorization_code",
        "refresh_token",
        "urn:ietf:params:oauth:grant-type:device_code",
    ]
    eff_response_types = payload.response_types or ["code"]

    # 5. Check workspace policy for client approval
    require_approval = (
        os.environ.get("KANBAN_REQUIRE_ADMIN_OAUTH_CLIENT_APPROVAL", "").lower() in ("true", "1")
        or request.headers.get("x-require-admin-oauth-client-approval", "").lower() == "true"
    )
    initial_status = "pending_admin_approval" if require_approval else "active"

    client_id = f"client_{secrets.token_urlsafe(16)}"
    client_record = OAuthClient(
        client_id=client_id,
        client_name=eff_client_name,
        client_type=eff_client_type,
        client_secret_hash=secret_hash,
        client_secret_prefix=secret_prefix,
        redirect_uris=payload.redirect_uris,
        status=initial_status,
        workspace_id=None,
        created_by_id=None,
    )
    await _persist_registered_oauth_client(session, client_record)

    resp_payload: dict[str, Any] = {
        "client_id": client_record.client_id,
        "client_name": client_record.client_name,
        "client_type": client_record.client_type,
        "redirect_uris": client_record.redirect_uris,
        "status": client_record.status,
        "grant_types": eff_grant_types,
        "response_types": eff_response_types,
        "token_endpoint_auth_method": eff_auth_method,
    }
    if raw_secret is not None:
        resp_payload["client_secret"] = raw_secret
        resp_payload["client_secret_expires_at"] = 0

    return JSONResponse(resp_payload, status_code=201)


@oauth_root_router.post(
    "/oauth/device/authorize",
    summary="OAuth 2.0 Device Authorization (RFC 8628)",
)
async def oauth_device_authorize(
    request: Request,
    session: UnauthSession,
) -> JSONResponse:
    """Initiate RFC 8628 Device Authorization Flow for headless clients."""
    client_ip = _resolve_oauth_client_ip(request)
    rate_limiter, session_hmac_key = _get_oauth_rate_limit_deps(request)
    await enforce_oauth_rate_limit(
        rate_limiter,
        OAUTH_DEVICE_AUTHORIZE_IP,
        client_ip,
        session_hmac_key=session_hmac_key,
    )

    form = await _parse_request_payload(request)
    client_id = str(form.get("client_id", ""))
    resource = str(form.get("resource", ""))
    scope = form.get("scope")
    scope_str = str(scope) if scope is not None else None

    if not client_id or not resource:
        err = "invalid_request"
        desc = "client_id and resource required"
        raise OAuth2Error(err, desc, 400)

    base_url = resolve_public_base_url(request)
    res = await create_device_authorization(
        session,
        client_id_str=client_id,
        resource=resource,
        scope_str=scope_str,
        base_url=base_url,
    )
    return JSONResponse(
        {
            "device_code": res.device_code,
            "user_code": res.user_code,
            "verification_uri": res.verification_uri,
            "verification_uri_complete": res.verification_uri_complete,
            "expires_in": res.expires_in,
            "interval": res.interval,
        }
    )


def _redirect_with_params(registered_uri: str, params: dict[str, Any]) -> RedirectResponse:
    """Build RFC 6749 compliant 302 redirect preserving any existing query parameters."""
    err_code = "invalid_request"
    err_desc = "Invalid redirect URI"
    if "\r" in registered_uri or "\n" in registered_uri:
        raise OAuth2Error(err_code, err_desc, 400)
    parsed = urlsplit(registered_uri)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise OAuth2Error(err_code, err_desc, 400)
    if parsed.scheme == "http" and not (
        parsed.hostname in ("127.0.0.1", "localhost", "::1", "[::1]")
        or parsed.netloc.startswith(("::1", "[::1]"))
    ):
        raise OAuth2Error(err_code, err_desc, 400)
    merged_items = parse_qsl(parsed.query, keep_blank_values=True)
    merged_items.extend((str(k), str(v)) for k, v in params.items())
    target = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(merged_items), ""))
    return RedirectResponse(target, status_code=302)


async def _resolve_target_scope(
    session: AsyncSession,
    resource: str,
    base_url: str,
    caller_principal_id: uuid.UUID,
    caller_workspace_id: uuid.UUID,
) -> tuple[str, uuid.UUID, uuid.UUID, list[uuid.UUID] | None, str]:
    """Resolve (surface, ws_id, principal_id, allowed_projects, tier) from resource.

    Validates that:
    1. If a workspace is in resource (/mcp/{surface}/w/{ws_slug}), it exists and caller is a member.
    2. If a project is specified in resource (/p/{proj_key}), it exists in target workspace.
    3. If resource is server-level (/mcp/{surface}), tier is 'server'.
    """
    surface, ws_slug, proj_key = parse_resource_target(resource, base_url)

    if ws_slug is None:
        # Server-level resource
        return surface, caller_workspace_id, caller_principal_id, None, "server"

    # Workspace-level or project-level resource resolved via SECURITY DEFINER helpers
    ws_res = (
        await session.execute(
            text("SELECT resolve_workspace_by_slug_or_id(:slug)"),
            {"slug": ws_slug},
        )
    ).scalar_one_or_none()
    if ws_res is None:
        err = "access_denied"
        desc = f"Target workspace {ws_slug!r} not found"
        raise OAuth2Error(err, desc, 403)

    target_ws_id = ws_res if isinstance(ws_res, uuid.UUID) else uuid.UUID(str(ws_res))

    # Verify caller membership in target workspace using SECURITY DEFINER procedure
    try:
        switch_row = (
            await session.execute(
                text(
                    "SELECT workspace_id, principal_id FROM kb_auth_switch_workspace(:ws_id, :p_id)"
                ),
                {"ws_id": target_ws_id, "p_id": caller_principal_id},
            )
        ).first()
    except Exception as exc:
        err = "access_denied"
        desc = f"Principal is not a member of target workspace {ws_slug!r}"
        raise OAuth2Error(err, desc, 403) from exc

    if switch_row is None:
        err = "access_denied"
        desc = f"Principal is not a member of target workspace {ws_slug!r}"
        raise OAuth2Error(err, desc, 403)
    effective_principal_id = switch_row[1] or caller_principal_id

    allowed_projects: list[uuid.UUID] | None = None
    scope_tier = "workspace"

    if proj_key is not None:
        proj_res = (
            await session.execute(
                text("SELECT resolve_project_id_by_key_or_id(:ws_id, :ident)"),
                {"ws_id": target_ws_id, "ident": proj_key},
            )
        ).scalar_one_or_none()
        if proj_res is None:
            err = "access_denied"
            desc = f"Target project {proj_key!r} not found in workspace"
            raise OAuth2Error(err, desc, 403)
        proj_id = proj_res if isinstance(proj_res, uuid.UUID) else uuid.UUID(str(proj_res))
        allowed_projects = [proj_id]
        scope_tier = "project"

    return surface, target_ws_id, effective_principal_id, allowed_projects, scope_tier


# =========================================================================
# Interactive Authorization & Consent Flow
# =========================================================================


_BENIGN_META_SCOPES: Final[frozenset[str]] = frozenset(
    {"offline_access", "openid", "email", "profile"}
)


def _infer_surface_from_scopes(scopes: list[str]) -> str:
    """Infer MCP surface from requested scopes when resource parameter is omitted."""
    if not scopes:
        return "agent"
    if all(s.startswith("docs:") for s in scopes):
        return "docs"
    if all(s.startswith("admin:") for s in scopes):
        return "admin"
    return "agent"


@oauth_root_router.get(
    "/oauth/authorize",
    summary="OAuth 2.1 Interactive Authorization / Consent Screen",
)
async def oauth_authorize(  # noqa: C901, PLR0911, PLR0912, PLR0913, PLR0915, PLR0917
    request: Request,
    session: UnauthSession,
    response_type: Annotated[str | None, Query()] = None,
    client_id: Annotated[str | None, Query()] = None,
    redirect_uri: Annotated[str | None, Query()] = None,
    code_challenge: Annotated[str | None, Query()] = None,
    code_challenge_method: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    resource: Annotated[str | None, Query()] = None,
    scope: Annotated[str, Query()] = "",
) -> Response:
    """Render interactive consent screen for authorization code grant with PKCE S256."""
    _check_no_token_in_query(request)

    # 1. Validate required parameters (RFC 6749 400, never 422)
    if not response_type:
        err_code = "invalid_request"
        raise OAuth2Error(err_code, "response_type parameter is required", 400)
    if response_type != "code":
        err_code = "unsupported_response_type"
        raise OAuth2Error(err_code, "response_type must be 'code'", 400)
    if not client_id:
        err_code = "invalid_request"
        raise OAuth2Error(err_code, "client_id parameter is required", 400)
    if not redirect_uri:
        err_code = "invalid_request"
        raise OAuth2Error(err_code, "redirect_uri parameter is required", 400)
    if not state or len(state) > MAX_STATE_LEN:
        err_code = "invalid_request"
        desc = f"state parameter required and must be <= {MAX_STATE_LEN} chars"
        raise OAuth2Error(err_code, desc, 400)

    # 2. Lookup client
    client_record = await _lookup_oauth_client_by_client_id_rpc(session, client_id)
    if client_record is None:
        err_code = "invalid_client"
        raise OAuth2Error(err_code, f"Unknown client_id {client_id!r}", 400)

    # 3. Validate redirect_uri exact string match and bind server-stored URI
    registered_redirect_uri = resolve_registered_redirect_uri(
        redirect_uri, client_record.redirect_uris
    )
    if registered_redirect_uri is None:
        err_code = "invalid_request"
        raise OAuth2Error(err_code, "redirect_uri does not match registered URIs", 400)

    # 4. Validate PKCE S256 (mandatory for public clients, pkce_enforce=True, or when provided)
    pkce_required = (
        client_record.client_type == "public"
        or bool(getattr(client_record, "pkce_enforce", True))
        or code_challenge is not None
        or code_challenge_method is not None
    )
    if pkce_required:
        if code_challenge_method != "S256":
            err_code = "invalid_request"
            raise OAuth2Error(err_code, "code_challenge_method must be S256", 400)
        if not code_challenge or not (
            MIN_CODE_CHALLENGE_LEN <= len(code_challenge) <= MAX_CODE_CHALLENGE_LEN
        ):
            err_code = "invalid_request"
            raise OAuth2Error(err_code, "code_challenge must be between 43 and 128 characters", 400)
    code_challenge = code_challenge or ""
    code_challenge_method = code_challenge_method or ""

    # 5. Check client approval status (client must be active)
    if client_record.status != "active":
        params = {
            "error": "unauthorized_client",
            "error_description": f"client_{client_record.status}",
            "state": state,
        }
        return _redirect_with_params(registered_redirect_uri, params)

    # 6. Validate resource, meta-scopes & surface inference
    base_url = resolve_public_base_url(request)
    raw_scopes = [s for s in scope.split() if s]
    non_meta_scopes = [s for s in raw_scopes if s not in _BENIGN_META_SCOPES]
    if (resource or "").strip():
        effective_resource = (resource or "").strip()
        surface = parse_surface_from_resource(effective_resource, base_url)
    else:
        surface = _infer_surface_from_scopes(non_meta_scopes)
        effective_resource = f"{base_url}/mcp/{surface}"

    # 7. Scopes validation
    allowed_surface_scopes = SURFACE_SCOPES[surface]
    requested_scopes = non_meta_scopes or list(allowed_surface_scopes)
    for sc in requested_scopes:
        if sc not in allowed_surface_scopes:
            params = {
                "error": "invalid_scope",
                "error_description": f"Scope {sc} invalid for {surface}",
                "state": state,
            }
            return _redirect_with_params(registered_redirect_uri, params)

    # 9. Principal resolution (reject unauthenticated or mfa_pending before any workspace query)
    resolver = getattr(request.app.state, "principal_resolver", DenyAllResolver())
    caller = await resolver.resolve(request)

    if caller is None or caller.mfa_pending:
        accept_hdr = request.headers.get("accept", "")
        if "application/json" in accept_hdr and "text/html" not in accept_hdr:
            if caller is not None:
                raise ProblemException(
                    code="MFA_VERIFICATION_REQUIRED",
                    status=403,
                    title="MFA Verification Required",
                    detail="Complete multi-factor authentication before authorizing OAuth client.",
                )
            raise ProblemException(
                code="AUTHENTICATION_REQUIRED",
                status=401,
                title="Authentication Required",
                detail="Authentication required before authorizing OAuth client.",
            )
        # Redirect browser to login or MFA step-up with relative next parameter
        next_target = (
            f"{request.url.path}?{request.url.query}" if request.url.query else request.url.path
        )
        login_prefix = "/login/mfa" if caller is not None else "/login"
        login_url = f"{login_prefix}?next={urllib.parse.quote(next_target, safe='')}"
        return RedirectResponse(login_url, status_code=302)

    # 10. Admin surface requires interactive session with fresh AAL2
    if surface == "admin":
        pre_err = await _check_admin_oauth_access(session, caller, check_role=False)
        if pre_err is not None:
            params = {
                "error": "access_denied",
                "error_description": _oauth_admin_error_description(pre_err[0]),
                "state": state,
            }
            return _redirect_with_params(registered_redirect_uri, params)

    # 11. Target scope & workspace resolution (bind caller principal GUC first for SEC-DBRLS-003)
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', :aal, true)"
        ),
        {
            "p_id": str(caller.principal_id),
            "w_id": str(caller.workspace_id),
            "aal": str(caller.aal_level),
        },
    )
    try:
        surface, eff_ws_id, eff_p_id, req_projects, _scope_tier = await _resolve_target_scope(
            session=session,
            resource=effective_resource,
            base_url=base_url,
            caller_principal_id=caller.principal_id,
            caller_workspace_id=caller.workspace_id,
        )
    except OAuth2Error as exc:
        params = {
            "error": exc.error,
            "error_description": exc.description,
            "state": state,
        }
        return _redirect_with_params(registered_redirect_uri, params)

    # 12. Bind caller RLS context on session and load available projects + principal display name
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', :aal, true)"
        ),
        {
            "p_id": str(eff_p_id),
            "w_id": str(eff_ws_id),
            "aal": str(caller.aal_level),
        },
    )
    if surface == "admin":
        target_proj_id = req_projects[0] if _scope_tier == "project" and req_projects else None
        admin_err = await _check_admin_oauth_access(
            session,
            caller,
            project_id=target_proj_id,
            check_role=True,
        )
        if admin_err is not None:
            params = {
                "error": "access_denied",
                "error_description": _oauth_admin_error_description(admin_err[0]),
                "state": state,
            }
            return _redirect_with_params(registered_redirect_uri, params)
    if req_projects:
        stmt_projects = select(Project.id, Project.name).where(
            Project.workspace_id == eff_ws_id,
            Project.id.in_(req_projects),
        )
    else:
        stmt_projects = select(Project.id, Project.name).where(Project.workspace_id == eff_ws_id)
    projects_rows = (await session.execute(stmt_projects)).all()
    available_projects = [(row[0], row[1]) for row in projects_rows]

    # Resolve principal display name
    stmt_user = text("SELECT display_name FROM principals WHERE id = :p_id")
    p_name = (await session.execute(stmt_user, {"p_id": eff_p_id})).scalar_one_or_none()
    principal_display = p_name or str(eff_p_id)

    key_material = getattr(request.app.state, "key_material", None)
    session_service = getattr(request.app.state, "session_service", None)
    session_hmac_key: bytes | None = (
        key_material.session_hmac_key
        if key_material is not None and getattr(key_material, "session_hmac_key", None)
        else (
            session_service.session_hmac_key
            if session_service is not None and getattr(session_service, "session_hmac_key", None)
            else None
        )
    )
    if session_hmac_key is None:
        try:
            session_hmac_key = load_key_material().session_hmac_key
        except (KeyMaterialError, OSError):
            session_hmac_key = None
    if not session_hmac_key:
        msg = "Session HMAC key material is not configured."
        raise RuntimeError(msg)

    csrf_token = generate_consent_csrf_token(
        session_hmac_key=session_hmac_key,
        session_id=caller.session_id,
        client_id=client_id,
        redirect_uri=registered_redirect_uri,
        code_challenge=code_challenge,
        state=state,
        surface=surface,
        resource=effective_resource,
        code_challenge_method=code_challenge_method,
        requested_scopes=requested_scopes,
    )

    return render_consent_screen(
        client_name=client_record.client_name,
        redirect_uri=registered_redirect_uri,
        surface=surface,
        requested_scopes=requested_scopes,
        state=state,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        resource=effective_resource,
        client_id=client_id,
        csrf_token=csrf_token,
        available_projects=available_projects,
        principal_display=principal_display,
    )


@oauth_root_router.post(
    "/oauth/authorize/decision",
    summary="Process OAuth 2.1 Consent Decision",
)
async def oauth_authorize_decision(  # noqa: C901, PLR0911, PLR0912, PLR0915
    request: Request,
    caller: Caller,
    session: Session,
) -> RedirectResponse:
    """Process user consent decision, minting authorization code or returning access_denied."""
    _check_no_token_in_query(request)
    form = await _parse_request_payload(request)
    client_id = str(form.get("client_id", ""))
    redirect_uri = str(form.get("redirect_uri", ""))
    resource = str(form.get("resource", ""))
    code_challenge = str(form.get("code_challenge", ""))
    code_challenge_method = str(form.get("code_challenge_method", ""))
    state = str(form.get("state", ""))
    action = str(form.get("action", ""))
    csrf_token = str(form.get("csrf_token", ""))
    scopes_val = form.get("scopes")
    if isinstance(scopes_val, list):
        selected_scopes = [str(s) for s in scopes_val]
    elif isinstance(scopes_val, str) and scopes_val:
        selected_scopes = [scopes_val]
    else:
        selected_scopes = []
    has_requested_scopes_field = "requested_scopes" in form
    req_scopes_val = form.get("requested_scopes")
    if isinstance(req_scopes_val, list):
        form_requested_scopes: list[str] | None = [
            part for item in req_scopes_val for part in str(item).split()
        ]
    elif isinstance(req_scopes_val, str):
        form_requested_scopes = req_scopes_val.split()
    else:
        form_requested_scopes = [] if has_requested_scopes_field else None
    allowed_project_id = str(form.get("allowed_project_id", "__ALL__"))

    # 1. Same-origin Sec-Fetch-Site and Origin verification (403 CSRF_INVALID on mismatch)
    if not verify_same_origin_request(request):
        raise ProblemException(
            code="CSRF_INVALID",
            status=403,
            title="CSRF Validation Failed",
            detail="Cross-origin OAuth consent submission rejected.",
        )

    # 2. Surface resolution
    base_url = resolve_public_base_url(request)
    surface = parse_surface_from_resource(resource, base_url)

    # 3. HMAC-SHA256 CSRF verification bound to caller session and OAuth parameters
    key_material = getattr(request.app.state, "key_material", None)
    session_service = getattr(request.app.state, "session_service", None)
    session_hmac_key: bytes | None = (
        key_material.session_hmac_key
        if key_material is not None and getattr(key_material, "session_hmac_key", None)
        else (
            session_service.session_hmac_key
            if session_service is not None and getattr(session_service, "session_hmac_key", None)
            else None
        )
    )
    if session_hmac_key is None:
        try:
            session_hmac_key = load_key_material().session_hmac_key
        except (KeyMaterialError, OSError):
            session_hmac_key = None
    if not session_hmac_key:
        msg = "Session HMAC key material is not configured."
        raise RuntimeError(msg)

    if not verify_consent_csrf_token(
        token=csrf_token,
        session_hmac_key=session_hmac_key,
        session_id=caller.session_id,
        client_id=client_id,
        redirect_uri=redirect_uri,
        code_challenge=code_challenge,
        state=state,
        surface=surface,
        resource=resource,
        code_challenge_method=code_challenge_method,
        requested_scopes=form_requested_scopes,
    ):
        raise ProblemException(
            code="CSRF_INVALID",
            status=403,
            title="CSRF Validation Failed",
            detail="OAuth consent CSRF token is invalid, expired, or tampered.",
        )

    bound_requested_scopes = (
        form_requested_scopes
        if form_requested_scopes is not None
        else (parse_consent_csrf_scopes(csrf_token) or [])
    )

    # 4. Lookup client cross-workspace and validate redirect URI exact string match
    client_record = await _lookup_oauth_client_by_client_id_rpc(session, client_id)
    registered_redirect_uri = (
        resolve_registered_redirect_uri(redirect_uri, client_record.redirect_uris)
        if client_record is not None
        else None
    )
    if client_record is None or registered_redirect_uri is None:
        err = "invalid_request"
        desc = "Invalid client or redirect URI"
        raise OAuth2Error(err, desc, 400)

    # 5. Re-verify client approval status (client must be active)
    if client_record.status != "active":
        params = {
            "error": "unauthorized_client",
            "error_description": f"client_{client_record.status}",
            "state": state,
        }
        return _redirect_with_params(registered_redirect_uri, params)

    # 6. Admin surface requires interactive session with fresh AAL2
    if surface == "admin":
        pre_err = await _check_admin_oauth_access(session, caller, check_role=False)
        if pre_err is not None:
            params = {
                "error": "access_denied",
                "error_description": _oauth_admin_error_description(pre_err[0]),
                "state": state,
            }
            return _redirect_with_params(registered_redirect_uri, params)

    # 7. Handle User Deny
    if action.lower() != "approve":
        params = {
            "error": "access_denied",
            "error_description": "User denied consent",
            "state": state,
        }
        return _redirect_with_params(registered_redirect_uri, params)

    # 8. Scope validation and strict intersection with requested_scopes bounds
    allowed_surface_scopes = set(SURFACE_SCOPES[surface])
    requested_scope_set = set(bound_requested_scopes)
    deduped_selected = list(dict.fromkeys(selected_scopes))
    approved_scopes = [
        s for s in deduped_selected if s in allowed_surface_scopes and s in requested_scope_set
    ]
    if (
        not approved_scopes
        or len(approved_scopes) != len(deduped_selected)
        or not requested_scope_set
    ):
        params = {
            "error": "invalid_scope",
            "error_description": "Approved scopes must be a non-empty subset of requested scopes",
            "state": state,
        }
        return _redirect_with_params(registered_redirect_uri, params)

    # 8. Target scope & workspace resolution (bind caller principal GUC first for SEC-DBRLS-003)
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', :aal, true)"
        ),
        {
            "p_id": str(caller.principal_id),
            "w_id": str(caller.workspace_id),
            "aal": str(caller.aal_level),
        },
    )
    try:
        surface, eff_ws_id, eff_p_id, req_projects, _scope_tier = await _resolve_target_scope(
            session=session,
            resource=resource,
            base_url=base_url,
            caller_principal_id=caller.principal_id,
            caller_workspace_id=caller.workspace_id,
        )
    except OAuth2Error as exc:
        params = {
            "error": exc.error,
            "error_description": exc.description,
            "state": state,
        }
        return _redirect_with_params(registered_redirect_uri, params)

    # 9. Project narrowing (fail closed on malformed UUID or foreign project ownership)
    parsed_form_project = (
        _parse_uuid_param(allowed_project_id, param_name="allowed_project_id")
        if allowed_project_id and allowed_project_id != "__ALL__"
        else None
    )
    if req_projects:
        if parsed_form_project is not None and parsed_form_project not in req_projects:
            params = {
                "error": "access_denied",
                "error_description": "project_out_of_bounds",
                "state": state,
            }
            return _redirect_with_params(registered_redirect_uri, params)
        allowed_projects = req_projects
        eff_scope_tier = "project"
    elif parsed_form_project is not None:
        allowed_projects = [parsed_form_project]
        eff_scope_tier = "project"
    else:
        allowed_projects = None
        eff_scope_tier = _scope_tier

    # 10. Bind effective target workspace & principal RLS context on session
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', :aal, true)"
        ),
        {
            "p_id": str(eff_p_id),
            "w_id": str(eff_ws_id),
            "aal": str(caller.aal_level),
        },
    )

    if parsed_form_project is not None and _is_real_pg_session(session):
        proj_owner_row = (
            await session.execute(
                text("SELECT id FROM projects WHERE workspace_id = :ws_id AND id = :pid"),
                {"ws_id": eff_ws_id, "pid": parsed_form_project},
            )
        ).first()
        if proj_owner_row is None:
            params = {
                "error": "access_denied",
                "error_description": "project_not_found",
                "state": state,
            }
            return _redirect_with_params(registered_redirect_uri, params)

    has_destructive_scope = "admin:destructive" in approved_scopes
    if surface == "admin" or has_destructive_scope:
        target_proj_id = (
            allowed_projects[0] if eff_scope_tier == "project" and allowed_projects else None
        )
        admin_err = await _check_admin_oauth_access(
            session,
            caller,
            project_id=None if has_destructive_scope else target_proj_id,
            check_role=True,
        )
        if admin_err is not None:
            params = {
                "error": "access_denied",
                "error_description": _oauth_admin_error_description(admin_err[0]),
                "state": state,
            }
            return _redirect_with_params(registered_redirect_uri, params)

    if eff_scope_tier == "server" and _is_real_pg_session(session):
        is_srv_admin = bool(
            (
                await session.execute(
                    text("SELECT app_principal_has_role(NULL, CAST(:roles AS text[]))"),
                    {"roles": ["SERVER_ADMIN"]},
                )
            ).scalar_one()
        )
        if not is_srv_admin:
            eff_scope_tier = "workspace"

    # 11. Create or lookup OAuthGrant
    grant = OAuthGrant(
        workspace_id=eff_ws_id,
        principal_id=eff_p_id,
        client_id=client_record.id,
        surface=surface,
        scopes=approved_scopes,
        allowed_projects=allowed_projects,
        scope_tier=eff_scope_tier,
        resource=resource or f"{base_url}/mcp/{surface}",
    )
    session.add(grant)
    await session.flush()

    # 11. Generate single-use authorization code (256-bit URL-safe)
    code = secrets.token_urlsafe(32)
    code_sha = hash_token(code)
    now = datetime.now(UTC)

    auth_code_record = OAuthAuthorizationCode(
        code_sha256=code_sha,
        grant_id=grant.id,
        client_id=client_record.id,
        principal_id=eff_p_id,
        workspace_id=eff_ws_id,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        resource=resource,
        redirect_uri=registered_redirect_uri,
        surface=surface,
        scopes=approved_scopes,
        allowed_projects=allowed_projects,
        created_at=now,
        expires_at=now + timedelta(seconds=CODE_TTL_SECONDS),
        consumed_at=None,
    )
    session.add(auth_code_record)
    await session.commit()

    params = {"code": code, "state": state}
    return _redirect_with_params(registered_redirect_uri, params)


_SCOPE_TIER_RANK: Final[dict[str, int]] = {"project": 1, "workspace": 2, "server": 3}


async def _resolve_refresh_workspace(
    session: AsyncSession,
    grant: OAuthGrant,
    req_ws_slug: str,
    grant_scope_tier: str,
) -> uuid.UUID:
    """Resolve and validate refresh workspace against the parent grant."""
    err_target = "invalid_target"
    err_denied = "access_denied"
    req_ws_res = (
        await session.execute(
            text("SELECT resolve_workspace_by_slug_or_id(:slug)"),
            {"slug": req_ws_slug},
        )
    ).scalar_one_or_none()
    if req_ws_res is None:
        msg = f"Target workspace {req_ws_slug!r} not found"
        raise OAuth2Error(err_target, msg, 400)
    req_ws_id = req_ws_res if isinstance(req_ws_res, uuid.UUID) else uuid.UUID(str(req_ws_res))
    if grant_scope_tier != "server":
        if str(req_ws_id) != str(grant.workspace_id):
            msg = "Requested workspace does not match grant workspace"
            raise OAuth2Error(err_target, msg, 400)
        return req_ws_id

    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true)"
        ),
        {"p_id": str(grant.principal_id), "w_id": str(grant.workspace_id)},
    )
    try:
        switch_row = (
            await session.execute(
                text("SELECT workspace_id FROM kb_auth_switch_workspace(:ws_id, :p_id)"),
                {"ws_id": req_ws_id, "p_id": grant.principal_id},
            )
        ).first()
    except Exception as exc:
        msg = f"Principal is not a member of target workspace {req_ws_slug!r}"
        raise OAuth2Error(err_denied, msg, 403) from exc
    if switch_row is None:
        msg = f"Principal is not a member of target workspace {req_ws_slug!r}"
        raise OAuth2Error(err_denied, msg, 403)
    return req_ws_id


async def _resolve_refresh_target(  # noqa: C901, PLR0912
    *,
    session: AsyncSession,
    grant: OAuthGrant,
    eff_resource: str | None,
    base_url: str,
) -> tuple[str, str, uuid.UUID, list[uuid.UUID] | None]:
    """Validate and resolve refresh token target resource without scope-tier escalation."""
    err_target = "invalid_target"
    surface_url = f"{base_url}/mcp/{grant.surface}"
    raw_grant_resource = getattr(grant, "resource", None)
    grant_resource = (
        raw_grant_resource.strip()
        if isinstance(raw_grant_resource, str) and raw_grant_resource.strip()
        else None
    )
    raw_scope_tier = getattr(grant, "scope_tier", None)
    grant_scope_tier = (
        raw_scope_tier
        if isinstance(raw_scope_tier, str) and raw_scope_tier in _SCOPE_TIER_RANK
        else ("project" if grant.allowed_projects else "workspace")
    )
    eff_allowed_projects: list[uuid.UUID] | None = (
        list(grant.allowed_projects) if grant.allowed_projects else None
    )
    eff_ws_id = grant.workspace_id

    if eff_resource is None:
        return grant_resource or surface_url, grant_scope_tier, eff_ws_id, eff_allowed_projects

    req_surface, req_ws_slug, req_proj_key = parse_resource_target(eff_resource, base_url)
    if req_surface != grant.surface:
        msg = "Requested resource surface does not match grant surface"
        raise OAuth2Error(err_target, msg, 400)

    if req_ws_slug is None:
        req_tier = "server"
    elif eff_allowed_projects or req_proj_key is not None:
        req_tier = "project"
    else:
        req_tier = "workspace"

    if _SCOPE_TIER_RANK[req_tier] > _SCOPE_TIER_RANK[grant_scope_tier]:
        msg = "Requested resource cannot escalate grant scope tier"
        raise OAuth2Error(err_target, msg, 400)

    if grant_scope_tier == "project" and req_proj_key is None:
        grant_proj_key: str | None = None
        if grant_resource is not None:
            with contextlib.suppress(OAuth2Error):
                _, _, grant_proj_key = parse_resource_target(grant_resource, base_url)
        if grant_proj_key is not None:
            msg = "Requested resource cannot broaden project-scoped grant"
            raise OAuth2Error(err_target, msg, 400)

    if req_ws_slug is not None:
        eff_ws_id = await _resolve_refresh_workspace(session, grant, req_ws_slug, grant_scope_tier)

    if req_proj_key is not None:
        proj_res = (
            await session.execute(
                text("SELECT resolve_project_id_by_key_or_id(:ws_id, :ident)"),
                {"ws_id": eff_ws_id, "ident": req_proj_key},
            )
        ).scalar_one_or_none()
        if proj_res is None:
            msg = f"Target project {req_proj_key!r} not found in workspace"
            raise OAuth2Error(err_target, msg, 400)
        req_proj_id = proj_res if isinstance(proj_res, uuid.UUID) else uuid.UUID(str(proj_res))
        if eff_allowed_projects is not None and not any(
            str(p) == str(req_proj_id) for p in eff_allowed_projects
        ):
            msg = "Requested project is outside grant scope"
            raise OAuth2Error(err_target, msg, 400)
        eff_allowed_projects = [req_proj_id]
        req_tier = "project"

    return eff_resource, req_tier, eff_ws_id, eff_allowed_projects


def _authenticate_token_client(
    client_record: OAuthClient | None,
    *,
    eff_client_id: str,
    eff_client_secret: str | None,
    mismatch_description: str,
) -> tuple[OAuthClient, str]:
    """Verify OAuth client active status, client_id binding, and confidential secret."""
    err_inv_client = "invalid_client"
    err_inv_grant = "invalid_grant"
    if client_record is None or client_record.status != "active":
        desc = "Client is invalid or inactive"
        raise OAuth2Error(err_inv_client, desc, 401)
    if eff_client_id and eff_client_id != client_record.client_id:
        raise OAuth2Error(err_inv_grant, mismatch_description, 400)
    if client_record.client_type == "confidential":
        if not eff_client_secret:
            desc = "Confidential client authentication required"
            raise OAuth2Error(err_inv_client, desc, 401)
        if not verify_client_secret(eff_client_secret, client_record.client_secret_hash):
            desc = "Invalid client secret"
            raise OAuth2Error(err_inv_client, desc, 401)
    return client_record, client_record.client_id


@oauth_root_router.post(
    "/oauth/token",
    summary="OAuth 2.1 Token Exchange (Authorization Code & Refresh Token)",
)
async def oauth_token_endpoint(  # noqa: C901, PLR0912, PLR0915
    request: Request,
    session: UnauthSession,
) -> JSONResponse:
    """Exchange authorization code or refresh token for ES256 JWT access token."""
    _check_no_token_in_query(request)

    client_ip = _resolve_oauth_client_ip(request)
    rate_limiter, session_hmac_key = _get_oauth_rate_limit_deps(request)
    await enforce_oauth_rate_limit(
        rate_limiter,
        OAUTH_TOKEN_IP,
        client_ip,
        session_hmac_key=session_hmac_key,
    )

    form = await _parse_request_payload(request)
    eff_grant_type = str(form.get("grant_type", ""))
    err_inv_client = "invalid_client"

    # Client authentication extraction (client_secret_basic vs client_secret_post vs none)
    auth_header = request.headers.get("authorization", "")
    basic_client_id: str | None = None
    basic_client_secret: str | None = None

    if auth_header.strip().lower().startswith("basic "):
        raw_b64 = auth_header.strip()[6:].strip()
        try:
            decoded_bytes = base64.b64decode(raw_b64, validate=True)
            decoded_str = decoded_bytes.decode("utf-8", errors="replace")
            if ":" in decoded_str:
                raw_cid, raw_sec = decoded_str.split(":", 1)
                basic_client_id = urllib.parse.unquote_plus(raw_cid)
                basic_client_secret = urllib.parse.unquote_plus(raw_sec)
            else:
                desc = "Malformed Basic authorization header"
                raise OAuth2Error(err_inv_client, desc, 401)
        except (ValueError, UnicodeDecodeError) as exc:
            if isinstance(exc, OAuth2Error):
                raise
            desc = "Invalid Basic authorization header encoding"
            raise OAuth2Error(err_inv_client, desc, 401) from None

    body_client_id = form.get("client_id")
    body_client_secret = form.get("client_secret")

    if basic_client_id is not None and body_client_secret is not None:
        desc = "Multiple client authentication methods attempted"
        raise OAuth2Error(err_inv_client, desc, 401)

    if basic_client_id is not None and body_client_id and basic_client_id != str(body_client_id):
        desc = "client_id mismatch between header and body"
        raise OAuth2Error(err_inv_client, desc, 401)

    if basic_client_id is not None:
        eff_client_id = basic_client_id
        eff_client_secret = basic_client_secret
    elif body_client_secret is not None:
        eff_client_id = str(body_client_id) if body_client_id else ""
        eff_client_secret = str(body_client_secret)
    else:
        eff_client_id = str(body_client_id) if body_client_id else ""
        eff_client_secret = None

    eff_code_val = form.get("code")
    eff_code = str(eff_code_val) if eff_code_val is not None else None
    eff_cv_val = form.get("code_verifier")
    eff_code_verifier = str(eff_cv_val) if eff_cv_val is not None else None
    eff_uri_val = form.get("redirect_uri")
    eff_redirect_uri = str(eff_uri_val) if eff_uri_val is not None else None
    eff_res_val = form.get("resource")
    eff_resource = str(eff_res_val) if eff_res_val is not None else None
    eff_rt_val = form.get("refresh_token")
    eff_refresh_token = str(eff_rt_val) if eff_rt_val is not None else None

    base_url = resolve_public_base_url(request)
    now = datetime.now(UTC)

    # 1. Authorization Code Grant
    if eff_grant_type == "authorization_code":
        if not eff_code or not eff_redirect_uri:
            err = "invalid_request"
            desc = "code and redirect_uri required"
            raise OAuth2Error(err, desc, 400)

        code_sha = hash_token(eff_code)
        if _is_real_pg_session(session):
            ctx_row = (
                await session.execute(
                    text("SELECT workspace_id, principal_id FROM resolve_oauth_code_context(:sha)"),
                    {"sha": code_sha},
                )
            ).first()
            if ctx_row is not None:
                await session.execute(
                    text(
                        "SELECT set_config('app.workspace_id', :ws, true), "
                        "set_config('app.principal_id', :pid, true)"
                    ),
                    {"ws": str(ctx_row[0]), "pid": str(ctx_row[1])},
                )
        stmt = (
            select(OAuthAuthorizationCode)
            .where(OAuthAuthorizationCode.code_sha256 == code_sha)
            .with_for_update()
        )
        code_record = (await session.execute(stmt)).scalar_one_or_none()

        if code_record is None:
            err = "invalid_grant"
            desc = "Invalid authorization code"
            raise OAuth2Error(err, desc, 400)

        # Expiry check
        if code_record.expires_at <= now:
            err = "invalid_grant"
            desc = "Authorization code expired"
            raise OAuth2Error(err, desc, 400)

        # Code reuse check (Action 2: second redemption revokes entire oauth_grants family)
        if code_record.consumed_at is not None:
            _logger.warning("OAuth authorization code reuse detected! Revoking grant family.")
            if code_record.grant_id:
                await revoke_grant_family(session, code_record.grant_id, code_record.workspace_id)
                await session.commit()
            err = "invalid_grant"
            desc = "Authorization code already consumed; entire grant family revoked"
            raise OAuth2Error(err, desc, 400)

        # Client authentication and authorization code binding verification
        stmt_client = select(OAuthClient).where(OAuthClient.id == code_record.client_id)
        raw_client = (await session.execute(stmt_client)).scalar_one_or_none()
        client_record, eff_client_id = _authenticate_token_client(
            raw_client,
            eff_client_id=eff_client_id,
            eff_client_secret=eff_client_secret,
            mismatch_description="client_id mismatch with authorization code",
        )

        # Validate redirect_uri exact match
        if code_record.redirect_uri != eff_redirect_uri:
            err = "invalid_grant"
            desc = "redirect_uri mismatch"
            raise OAuth2Error(err, desc, 400)

        # Validate resource match if provided
        if eff_resource and (code_record.resource or "").rstrip("/") != eff_resource.rstrip("/"):
            err = "invalid_grant"
            desc = "resource mismatch"
            raise OAuth2Error(err, desc, 400)

        # Validate PKCE S256 when required or when code_challenge was bound
        pkce_required = (
            client_record.client_type == "public"
            or bool(getattr(client_record, "pkce_enforce", True))
            or bool(code_record.code_challenge)
        )
        if pkce_required and (
            not eff_code_verifier
            or not verify_pkce_s256(eff_code_verifier, code_record.code_challenge)
        ):
            err = "invalid_grant"
            desc = "PKCE code_verifier validation failed"
            raise OAuth2Error(err, desc, 400)

        # Mark code consumed
        code_record.consumed_at = now

        # Determine scope tier
        _t_surface, t_ws_slug, t_proj_key = parse_resource_target(
            code_record.resource or "", base_url
        )
        if t_ws_slug is None:
            scope_tier = "server"
        elif code_record.allowed_projects or t_proj_key:
            scope_tier = "project"
        else:
            scope_tier = "workspace"

        # Mint Access Token JWT
        access_token = mint_access_token(
            issuer=base_url,
            subject=code_record.principal_id,
            audience=code_record.resource,
            surface=code_record.surface,
            scopes=code_record.scopes,
            client_id=eff_client_id,
            grant_id=code_record.grant_id or uuid.uuid4(),
            workspace_id=code_record.workspace_id,
            allowed_projects=code_record.allowed_projects,
            ttl_seconds=ACCESS_TOKEN_TTL_SECONDS,
            scope_tier=scope_tier,
        )

        # Generate Refresh Token
        rt_raw = secrets.token_urlsafe(32)
        rt_sha = hash_token(rt_raw)
        rt_record = OAuthRefreshToken(
            token_sha256=rt_sha,
            grant_id=code_record.grant_id or uuid.uuid4(),
            workspace_id=code_record.workspace_id,
            client_id=code_record.client_id,
            principal_id=code_record.principal_id,
            created_at=now,
            expires_at=now + timedelta(days=REFRESH_TOKEN_TTL_DAYS),
            revoked_at=None,
        )
        session.add(rt_record)
        await session.commit()

        return JSONResponse(
            {
                "access_token": access_token,
                "token_type": "Bearer",
                "expires_in": ACCESS_TOKEN_TTL_SECONDS,
                "refresh_token": rt_raw,
                "scope": " ".join(code_record.scopes),
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    # 2. Refresh Token Grant (single-use rotation)
    if eff_grant_type == "refresh_token":
        if not eff_refresh_token:
            err = "invalid_request"
            desc = "refresh_token parameter required"
            raise OAuth2Error(err, desc, 400)

        rt_sha = hash_token(eff_refresh_token)
        if _is_real_pg_session(session):
            rt_ctx = (
                await session.execute(
                    text(
                        "SELECT workspace_id, principal_id FROM resolve_oauth_refresh_context(:sha)"
                    ),
                    {"sha": rt_sha},
                )
            ).first()
            if rt_ctx is not None:
                await session.execute(
                    text(
                        "SELECT set_config('app.workspace_id', :ws, true), "
                        "set_config('app.principal_id', :pid, true)"
                    ),
                    {"ws": str(rt_ctx[0]), "pid": str(rt_ctx[1])},
                )
        stmt_rt = (
            select(OAuthRefreshToken)
            .where(OAuthRefreshToken.token_sha256 == rt_sha)
            .with_for_update()
        )
        existing_rt = (await session.execute(stmt_rt)).scalar_one_or_none()

        if existing_rt is None or existing_rt.expires_at <= now:
            err = "invalid_grant"
            desc = "Invalid or expired refresh token"
            raise OAuth2Error(err, desc, 400)

        # Refresh token reuse detection
        if existing_rt.revoked_at is not None:
            _logger.warning("OAuth refresh token reuse detected! Revoking grant family.")
            await revoke_grant_family(session, existing_rt.grant_id, existing_rt.workspace_id)
            await session.commit()
            err = "invalid_grant"
            desc = "Refresh token reuse detected; entire grant family revoked"
            raise OAuth2Error(err, desc, 400)

        # Client lookup, active status & authentication for refresh token
        stmt_client = select(OAuthClient).where(OAuthClient.id == existing_rt.client_id)
        raw_client = (await session.execute(stmt_client)).scalar_one_or_none()
        _, eff_client_id = _authenticate_token_client(
            raw_client,
            eff_client_id=eff_client_id,
            eff_client_secret=eff_client_secret,
            mismatch_description="client_id mismatch with refresh token",
        )

        # Fetch parent grant and validate resource before rotating token
        stmt_grant = select(OAuthGrant).where(OAuthGrant.id == existing_rt.grant_id)
        grant = (await session.execute(stmt_grant)).scalar_one_or_none()
        if grant is None or grant.revoked_at is not None:
            await session.commit()
            err = "invalid_grant"
            desc = "Parent grant is revoked"
            raise OAuth2Error(err, desc, 400)

        (
            eff_target_resource,
            scope_tier,
            eff_ws_id,
            eff_allowed_projects,
        ) = await _resolve_refresh_target(
            session=session,
            grant=grant,
            eff_resource=eff_resource,
            base_url=base_url,
        )

        # Rotate: revoke current refresh token only after client & target checks pass
        existing_rt.revoked_at = now

        # Mint new access token
        new_access_token = mint_access_token(
            issuer=base_url,
            subject=grant.principal_id,
            audience=eff_target_resource,
            surface=grant.surface,
            scopes=grant.scopes,
            client_id=eff_client_id,
            grant_id=grant.id,
            workspace_id=eff_ws_id,
            allowed_projects=eff_allowed_projects,
            ttl_seconds=ACCESS_TOKEN_TTL_SECONDS,
            scope_tier=scope_tier,
        )

        # Mint rotated refresh token
        new_rt_raw = secrets.token_urlsafe(32)
        new_rt_sha = hash_token(new_rt_raw)
        new_rt_record = OAuthRefreshToken(
            token_sha256=new_rt_sha,
            grant_id=grant.id,
            workspace_id=grant.workspace_id,
            client_id=existing_rt.client_id,
            principal_id=grant.principal_id,
            created_at=now,
            expires_at=now + timedelta(days=REFRESH_TOKEN_TTL_DAYS),
            revoked_at=None,
        )
        session.add(new_rt_record)
        await session.commit()

        return JSONResponse(
            {
                "access_token": new_access_token,
                "token_type": "Bearer",
                "expires_in": ACCESS_TOKEN_TTL_SECONDS,
                "refresh_token": new_rt_raw,
                "scope": " ".join(grant.scopes),
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    # 3. Device Code Grant (RFC 8628)
    if eff_grant_type == "urn:ietf:params:oauth:grant-type:device_code":
        eff_dev_val = form.get("device_code")
        eff_dev_code = str(eff_dev_val) if eff_dev_val is not None else ""
        if not eff_dev_code:
            err = "invalid_request"
            desc = "device_code parameter required"
            raise OAuth2Error(err, desc, 400)

        grant = await poll_device_code(
            session,
            device_code=eff_dev_code,
            client_id_str=eff_client_id,
            client_secret=eff_client_secret,
        )
        if _is_real_pg_session(session):
            session.info["rls_bound"] = True
            await session.execute(
                text(
                    "SELECT set_config('app.workspace_id', :ws, true), "
                    "set_config('app.principal_id', :pid, true)"
                ),
                {"ws": str(grant.workspace_id), "pid": str(grant.principal_id)},
            )

        surface_url = f"{base_url}/mcp/{grant.surface}"
        dev_resource = getattr(grant, "resource", None) or surface_url
        dev_scope_tier = getattr(grant, "scope_tier", None) or (
            "project" if grant.allowed_projects else "workspace"
        )

        access_token = mint_access_token(
            issuer=base_url,
            subject=grant.principal_id,
            audience=dev_resource,
            surface=grant.surface,
            scopes=grant.scopes,
            client_id=eff_client_id,
            grant_id=grant.id,
            workspace_id=grant.workspace_id,
            allowed_projects=grant.allowed_projects,
            ttl_seconds=ACCESS_TOKEN_TTL_SECONDS,
            scope_tier=dev_scope_tier,
        )

        rt_raw = secrets.token_urlsafe(32)
        rt_sha = hash_token(rt_raw)
        rt_record = OAuthRefreshToken(
            token_sha256=rt_sha,
            grant_id=grant.id,
            workspace_id=grant.workspace_id,
            client_id=grant.client_id,
            principal_id=grant.principal_id,
            created_at=now,
            expires_at=now + timedelta(days=REFRESH_TOKEN_TTL_DAYS),
            revoked_at=None,
        )
        session.add(rt_record)
        await session.commit()

        return JSONResponse(
            {
                "access_token": access_token,
                "token_type": "Bearer",
                "expires_in": ACCESS_TOKEN_TTL_SECONDS,
                "refresh_token": rt_raw,
                "scope": " ".join(grant.scopes),
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    # 4. RFC 8693 OAuth 2.0 Token Exchange (KB-AUTH-OIDC-EXCHANGE-01, KAN-74)
    if eff_grant_type == "urn:ietf:params:oauth:grant-type:token-exchange":
        eff_subj_token = form.get("subject_token")
        if not eff_subj_token or not isinstance(eff_subj_token, str):
            err = "invalid_request"
            desc = "subject_token parameter required"
            raise OAuth2Error(err, desc, 400)

        eff_subj_type = form.get("subject_token_type")
        allowed_token_types = {
            "urn:ietf:params:oauth:token-type:jwt",
            "urn:ietf:params:oauth:token-type:id_token",
            "id_token",
        }
        if not eff_subj_type or str(eff_subj_type) not in allowed_token_types:
            err = "invalid_request"
            desc = f"Unsupported subject_token_type {eff_subj_type!r}"
            raise OAuth2Error(err, desc, 400)

        from database.models.workload_identity import WorkloadIdentityPolicy  # noqa: PLC0415
        from kanban.auth.oidc.workload import (  # noqa: PLC0415
            _extract_unverified_header_and_claims,
            validate_workload_jwt,
        )

        _, unverified_claims = _extract_unverified_header_and_claims(eff_subj_token)
        unverified_iss = str(unverified_claims.get("iss", "")).rstrip("/")
        if not unverified_iss:
            err = "invalid_grant"
            desc = "subject_token missing iss claim"
            raise OAuth2Error(err, desc, 400)

        eff_policy_id = form.get("policy_id")
        pol_uuid: uuid.UUID | None = None
        if eff_policy_id:
            pol_uuid = _parse_uuid_param(str(eff_policy_id), param_name="policy_id")

        if _is_real_pg_session(session):
            pol_rows = (
                await session.execute(
                    text(
                        "SELECT id, workspace_id, name, issuer, client_id, subject_pattern, "
                        "required_claims_json, surface, scopes, allowed_project_ids, "
                        "capability_mask, allowed_cidrs, max_ttl_seconds, is_enabled, "
                        "created_by_id "
                        "FROM lookup_enabled_workload_policies(:iss, :cid, :pid)"
                    ),
                    {
                        "iss": unverified_iss,
                        "cid": eff_client_id or None,
                        "pid": pol_uuid,
                    },
                )
            ).all()
            all_policies = [
                WorkloadIdentityPolicy(
                    id=r[0],
                    workspace_id=r[1],
                    name=r[2],
                    issuer=r[3],
                    client_id=r[4],
                    subject_pattern=r[5],
                    required_claims_json=dict(r[6] or {}),
                    surface=r[7],
                    scopes=list(r[8] or []),
                    allowed_project_ids=list(r[9] or []),
                    capability_mask=r[10],
                    allowed_cidrs=list(r[11] or []),
                    max_ttl_seconds=r[12],
                    is_enabled=r[13],
                    created_by_id=r[14],
                )
                for r in pol_rows
            ]
        else:
            stmt_pol = select(WorkloadIdentityPolicy).where(
                WorkloadIdentityPolicy.is_enabled.is_(True)
            )
            if pol_uuid is not None:
                stmt_pol = stmt_pol.where(WorkloadIdentityPolicy.id == pol_uuid)
            if eff_client_id:
                stmt_pol = stmt_pol.where(WorkloadIdentityPolicy.client_id == eff_client_id)

            all_policies = list((await session.execute(stmt_pol)).scalars().all())
        matched_policy: WorkloadIdentityPolicy | None = None
        for pol in all_policies:
            if pol.issuer.rstrip("/") == unverified_iss:
                matched_policy = pol
                break

        if matched_policy is None:
            err = "invalid_grant"
            desc = f"No active workload identity policy found for issuer {unverified_iss!r}"
            raise OAuth2Error(err, desc, 400)

        if matched_policy.allowed_cidrs:
            import ipaddress  # noqa: PLC0415

            workload_client_ip = _resolve_oauth_client_ip(request, bucket_ipv6=False)
            if not workload_client_ip:
                err = "invalid_grant"
                desc = "Could not resolve client IP for policy CIDR enforcement"
                raise OAuth2Error(err, desc, 403)

            try:
                ip_obj = ipaddress.ip_address(workload_client_ip)
                cidr_allowed = any(
                    ip_obj in ipaddress.ip_network(str(c), strict=False)
                    for c in matched_policy.allowed_cidrs
                )
            except ValueError:
                cidr_allowed = False

            if not cidr_allowed:
                err = "invalid_grant"
                desc = (
                    f"Client IP {workload_client_ip!r} is not permitted by workload policy "
                    "CIDR restrictions"
                )
                raise OAuth2Error(err, desc, 403)

        validated_claims = await validate_workload_jwt(
            session=session,
            raw_jwt=eff_subj_token,
            policy=matched_policy,
        )

        from joserfc import jwt  # noqa: PLC0415

        from kanban.oauth.jwt import _get_signing_eckey  # noqa: PLC0415

        token_ttl = min(matched_policy.max_ttl_seconds, ACCESS_TOKEN_TTL_SECONDS)
        current_ts = int(time.time())
        eckey, kid = _get_signing_eckey()
        jwt_header = {"alg": "ES256", "typ": "JWT", "kid": kid}
        jwt_jti = str(uuid.uuid4())
        surface_url = f"{base_url}/mcp/{matched_policy.surface}"

        if _is_real_pg_session(session):
            service_principal_uuid = (
                await session.execute(
                    text("SELECT ensure_workload_service_principal(:ws, :pid, :pname)"),
                    {
                        "ws": matched_policy.workspace_id,
                        "pid": matched_policy.id,
                        "pname": matched_policy.name,
                    },
                )
            ).scalar_one_or_none()
            if service_principal_uuid is None:
                err = "invalid_grant"
                desc = "Workload identity policy or bound service principal is inactive"
                raise OAuth2Error(err, desc, 400)
        else:
            raw_sp = getattr(matched_policy, "service_principal_id", None)
            if isinstance(raw_sp, uuid.UUID):
                service_principal_uuid = raw_sp
            else:
                service_principal_uuid = uuid.uuid5(
                    uuid.NAMESPACE_OID, f"workload-service-principal:{matched_policy.id}"
                )

        sub_principal = str(service_principal_uuid)
        claims_out: dict[str, Any] = {
            "iss": base_url,
            "sub": sub_principal,
            "aud": surface_url,
            "surface": matched_policy.surface,
            "scope": " ".join(matched_policy.scopes),
            "client_id": matched_policy.client_id,
            "policy_id": str(matched_policy.id),
            "ws": str(matched_policy.workspace_id),
            "jti": jwt_jti,
            "iat": current_ts,
            "exp": current_ts + token_ttl,
            "token_kind": "workload",
            "capability_mask": matched_policy.capability_mask,
            "workload_sub": validated_claims.get("sub"),
        }
        if matched_policy.allowed_project_ids:
            claims_out["allowed_project_ids"] = [str(p) for p in matched_policy.allowed_project_ids]
            claims_out["allowed_projects"] = [str(p) for p in matched_policy.allowed_project_ids]
        if matched_policy.allowed_cidrs:
            claims_out["allowed_cidrs"] = list(matched_policy.allowed_cidrs)

        access_token = jwt.encode(jwt_header, claims_out, eckey)

        import json  # noqa: PLC0415

        await session.execute(
            text("SELECT set_config('app.workspace_id', :ws, true)"),
            {"ws": str(matched_policy.workspace_id)},
        )
        await session.execute(
            text(
                "SELECT append_activity("
                "  :ws, NULL, NULL, NULL, 'WORKLOAD_TOKEN_EXCHANGED',"
                "  CAST(:payload AS jsonb)"
                ")"
            ),
            {
                "ws": matched_policy.workspace_id,
                "payload": json.dumps(
                    {
                        "policy_id": str(matched_policy.id),
                        "policy_name": matched_policy.name,
                        "issuer": matched_policy.issuer,
                        "subject": validated_claims.get("sub"),
                        "surface": matched_policy.surface,
                        "scopes": matched_policy.scopes,
                        "created_by_id": str(matched_policy.created_by_id),
                        "service_principal_id": sub_principal,
                        "jti": jwt_jti,
                    }
                ),
            },
        )
        await session.commit()

        return JSONResponse(
            {
                "access_token": access_token,
                "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
                "token_type": "Bearer",
                "expires_in": token_ttl,
                "scope": " ".join(matched_policy.scopes),
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    err = "unsupported_grant_type"
    desc = f"Unsupported grant_type {eff_grant_type!r}"
    raise OAuth2Error(err, desc, 400)


async def _revoke_access_token_jwt(
    session: AsyncSession,
    eff_token: str,
    now: datetime,
) -> None:
    """Revoke an OAuth or workload JWT access token by persisting its JTI fail-closed."""
    claims: dict[str, Any] | None = None
    with contextlib.suppress(Exception):
        claims = verify_access_token(eff_token, now=0)
    if claims is None:
        return

    jti_uuid: uuid.UUID | None = None
    ws_uuid: uuid.UUID | None = None
    grant_uuid: uuid.UUID | None = None
    exp_dt: datetime | None = None
    with contextlib.suppress(ValueError, TypeError, OverflowError):
        jti_str = claims.get("jti")
        ws_id_str = claims.get("ws")
        grant_id_str = claims.get("grant_id")
        exp_ts = float(claims.get("exp", time.time() + 900))
        if jti_str and ws_id_str:
            jti_uuid = uuid.UUID(str(jti_str))
            ws_uuid = uuid.UUID(str(ws_id_str))
            exp_dt = datetime.fromtimestamp(exp_ts, tz=UTC)
            if grant_id_str:
                grant_uuid = uuid.UUID(str(grant_id_str))

    if jti_uuid is None or ws_uuid is None or exp_dt is None:
        return

    if grant_uuid is not None:
        sub_str = claims.get("sub")
        if _is_real_pg_session(session) and sub_str:
            with contextlib.suppress(ValueError):
                sub_uuid = uuid.UUID(str(sub_str))
                await session.execute(
                    text(
                        "SELECT set_config('app.workspace_id', :ws, true), "
                        "set_config('app.principal_id', :pid, true)"
                    ),
                    {"ws": str(ws_uuid), "pid": str(sub_uuid)},
                )

        revoked_jti = OAuthRevokedJti(
            jti=jti_uuid,
            grant_id=grant_uuid,
            workspace_id=ws_uuid,
            expires_at=exp_dt,
            revoked_at=now,
        )
        session.add(revoked_jti)
        await revoke_grant_family(session, grant_uuid, ws_uuid)
        await session.commit()
        return

    if _is_real_pg_session(session):
        revoked_ok = (
            await session.execute(
                text("SELECT revoke_workload_jwt_jti(:ws, :jti, :exp)"),
                {"ws": ws_uuid, "jti": jti_uuid, "exp": exp_dt},
            )
        ).scalar_one_or_none()
        if not revoked_ok:
            await session.rollback()
            err = "server_error"
            desc = "Failed to persist workload token revocation"
            raise OAuth2Error(err, desc, 500)
        await session.commit()
        return

    revoked_jti = OAuthRevokedJti(
        jti=jti_uuid,
        grant_id=None,
        workspace_id=ws_uuid,
        expires_at=exp_dt,
        revoked_at=now,
    )
    session.add(revoked_jti)
    await session.commit()


@oauth_root_router.post(
    "/oauth/revoke",
    summary="OAuth Token Revocation (RFC 7009)",
)
async def oauth_revoke_endpoint(
    request: Request,
    session: UnauthSession,
) -> JSONResponse:
    """Revoke an access token or refresh token per RFC 7009."""
    _check_no_token_in_query(request)

    client_ip = _resolve_oauth_client_ip(request)
    rate_limiter, session_hmac_key = _get_oauth_rate_limit_deps(request)
    await enforce_oauth_rate_limit(
        rate_limiter,
        OAUTH_REVOKE_IP,
        client_ip,
        session_hmac_key=session_hmac_key,
    )

    form = await _parse_request_payload(request)
    eff_token = str(form.get("token", ""))

    if not eff_token:
        return JSONResponse({}, status_code=200)

    now = datetime.now(UTC)

    # 1. Access token JWT revocation
    if eff_token.startswith("eyJ"):
        await _revoke_access_token_jwt(session, eff_token, now)
        return JSONResponse({}, status_code=200)

    # 2. Refresh token revocation
    rt_sha = hash_token(eff_token)
    if _is_real_pg_session(session):
        rt_ctx = (
            await session.execute(
                text("SELECT workspace_id, principal_id FROM resolve_oauth_refresh_context(:sha)"),
                {"sha": rt_sha},
            )
        ).first()
        if rt_ctx is not None:
            await session.execute(
                text(
                    "SELECT set_config('app.workspace_id', :ws, true), "
                    "set_config('app.principal_id', :pid, true)"
                ),
                {"ws": str(rt_ctx[0]), "pid": str(rt_ctx[1])},
            )
    stmt_rt = select(OAuthRefreshToken).where(OAuthRefreshToken.token_sha256 == rt_sha)
    rt_record = (await session.execute(stmt_rt)).scalar_one_or_none()
    if rt_record:
        await revoke_grant_family(session, rt_record.grant_id, rt_record.workspace_id)
        await session.commit()

    return JSONResponse({}, status_code=200)


# =========================================================================
# Self-Service & Admin Grant Management Endpoints (/api/v1/...)
# =========================================================================


@oauth_v1_router.get(
    "/auth/oauth-grants",
    response_model=list[OAuthGrantResponse],
    summary="List caller's connected OAuth grants",
)
async def list_user_oauth_grants(
    caller: Caller,
    session: Session,
) -> list[OAuthGrantResponse]:
    """List all active and recent OAuth grants for the authenticated principal."""
    stmt = (
        select(OAuthGrant, OAuthClient.client_id, OAuthClient.client_name)
        .join(OAuthClient, OAuthGrant.client_id == OAuthClient.id)
        .where(
            OAuthGrant.principal_id == caller.principal_id,
            OAuthGrant.workspace_id == caller.workspace_id,
            OAuthGrant.revoked_at.is_(None),
        )
        .order_by(OAuthGrant.created_at.desc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        OAuthGrantResponse(
            id=grant.id,
            client_id=client_id,
            client_name=client_name,
            surface=grant.surface,
            scopes=grant.scopes,
            allowed_projects=grant.allowed_projects,
            created_at=grant.created_at,
            revoked_at=grant.revoked_at,
        )
        for grant, client_id, client_name in rows
    ]


@oauth_v1_router.delete(
    "/auth/oauth-grants/{grant_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Self-service deauthorize connected OAuth grant",
)
async def revoke_user_oauth_grant(
    grant_id: uuid.UUID,
    caller: Caller,
    session: Session,
) -> Response:
    """Revoke caller's own OAuth grant and invalidate all active tokens."""
    stmt = select(OAuthGrant).where(
        OAuthGrant.id == grant_id,
        OAuthGrant.principal_id == caller.principal_id,
        OAuthGrant.workspace_id == caller.workspace_id,
    )
    grant = (await session.execute(stmt)).scalar_one_or_none()
    if grant is None:
        not_found()

    await revoke_grant_family(
        session,
        grant.id,
        caller.workspace_id,
        actor_principal_id=caller.principal_id,
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@oauth_v1_router.delete(
    "/admin/oauth-grants/{grant_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Admin revoke connected OAuth grant (AAL2)",
    dependencies=[Depends(require_admin_aal2)],
)
async def admin_revoke_oauth_grant(
    grant_id: uuid.UUID,
    caller: Caller,
    session: Session,
) -> Response:
    """Workspace Admin revocation of any workspace OAuth grant requiring AAL2."""
    await _require_admin_aal2(caller, session)

    stmt = select(OAuthGrant).where(
        OAuthGrant.id == grant_id,
        OAuthGrant.workspace_id == caller.workspace_id,
    )
    grant = (await session.execute(stmt)).scalar_one_or_none()
    if grant is None:
        not_found()

    await revoke_grant_family(
        session,
        grant.id,
        caller.workspace_id,
        actor_principal_id=caller.principal_id,
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@oauth_v1_router.post(
    "/admin/oauth-clients",
    status_code=status.HTTP_201_CREATED,
    summary="Admin register OAuth 2.1 client (AAL2)",
    dependencies=[Depends(require_admin_aal2)],
)
@oauth_v1_router.post(
    "/oauth/admin/oauth-clients",
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
    dependencies=[Depends(require_admin_aal2)],
)
async def admin_register_oauth_client(
    payload: AdminOAuthClientCreateRequest,
    caller: Caller,
    session: Session,
) -> JSONResponse:
    """Workspace Admin registration of an OAuth 2.1 client requiring AAL2."""
    await _require_admin_aal2(caller, session)

    # 1. Strict redirect URI validation allowing https:// or loopback http://
    validate_registration_redirect_uris(payload.redirect_uris)

    # 2. Token endpoint auth method and client type validation
    valid_auth_methods = ("none", "private_key_jwt", "client_secret_basic", "client_secret_post")
    if payload.token_endpoint_auth_method not in valid_auth_methods:
        raise ProblemException(
            code="INVALID_CLIENT_METADATA",
            status=400,
            title="Invalid Client Metadata",
            detail=f"token_endpoint_auth_method must be one of {valid_auth_methods}.",
        )

    if payload.grant_types and "client_credentials" in payload.grant_types:
        raise ProblemException(
            code="UNSUPPORTED_GRANT_TYPE",
            status=400,
            title="Unsupported Grant Type",
            detail="The client_credentials grant type is strictly prohibited in 👍kanban.",
        )

    if payload.client_type not in ("public", "confidential"):
        raise ProblemException(
            code="INVALID_CLIENT_METADATA",
            status=400,
            title="Invalid Client Metadata",
            detail="client_type must be 'public' or 'confidential'.",
        )

    if payload.client_type == "public" and not payload.pkce_enforce:
        raise ProblemException(
            code="INVALID_CLIENT_METADATA",
            status=400,
            title="Invalid Client Metadata",
            detail="Public OAuth 2.1 clients must enforce PKCE S256.",
        )

    is_confidential = (
        payload.client_type == "confidential"
        or payload.token_endpoint_auth_method in ("client_secret_basic", "client_secret_post")
    )

    eff_auth_method: str
    if is_confidential:
        eff_client_type = "confidential"
        eff_auth_method = (
            payload.token_endpoint_auth_method
            if payload.token_endpoint_auth_method in ("client_secret_basic", "client_secret_post")
            else "client_secret_basic"
        )
        raw_secret = generate_client_secret()
        secret_hash = hash_client_secret(raw_secret)
        secret_prefix = mask_client_secret_prefix(raw_secret)
    else:
        eff_client_type = "public"
        eff_auth_method = (
            payload.token_endpoint_auth_method
            if payload.token_endpoint_auth_method in ("none", "private_key_jwt")
            else "none"
        )
        raw_secret = None
        secret_hash = None
        secret_prefix = None

    eff_client_name = (
        payload.client_name.strip()
        if payload.client_name and payload.client_name.strip()
        else "MCP Client"
    )

    client_id = f"client_{secrets.token_urlsafe(16)}"
    client_record = OAuthClient(
        client_id=client_id,
        client_name=eff_client_name,
        client_type=eff_client_type,
        client_secret_hash=secret_hash,
        client_secret_prefix=secret_prefix,
        pkce_enforce=True if eff_client_type == "public" else bool(payload.pkce_enforce),
        redirect_uris=payload.redirect_uris,
        status="active",
        workspace_id=caller.workspace_id,
        created_by_id=caller.principal_id,
    )
    session.add(client_record)
    await session.flush()

    # 4. Record audit activity event
    await record_activity(
        session=session,
        workspace_id=caller.workspace_id,
        actor_principal_id=caller.principal_id,
        event_type=ActivityEventType.OAUTH_CLIENT_REGISTERED,
        payload={
            "client_id": client_record.client_id,
            "client_name": client_record.client_name,
            "client_type": client_record.client_type,
            "redirect_uris": client_record.redirect_uris,
            "token_endpoint_auth_method": eff_auth_method,
        },
    )

    await session.commit()

    resp: dict[str, Any] = {
        "client_id": client_record.client_id,
        "client_name": client_record.client_name,
        "client_type": client_record.client_type,
        "token_endpoint_auth_method": eff_auth_method,
        "redirect_uris": client_record.redirect_uris,
        "status": client_record.status,
        "pkce_enforce": payload.pkce_enforce,
        "access_token_ttl": payload.access_token_ttl,
        "grant_types": payload.grant_types,
        "created_at": client_record.created_at.isoformat(),
        "updated_at": client_record.updated_at.isoformat(),
    }
    if raw_secret is not None:
        resp["client_secret"] = raw_secret
        resp["client_secret_prefix"] = secret_prefix

    return JSONResponse(resp, status_code=status.HTTP_201_CREATED)


async def _permanently_delete_clients(
    session: AsyncSession,
    client_uuids: list[uuid.UUID],
) -> int:
    """Permanently delete OAuth clients and cascade dependent records across all 5 tables."""
    if not client_uuids:
        return 0

    # 1. Fetch grant IDs for these clients
    stmt_g = select(OAuthGrant.id).where(OAuthGrant.client_id.in_(client_uuids))
    grant_ids = (await session.execute(stmt_g)).scalars().all()

    # 2. oauth_revoked_jtis (FK -> oauth_grants.id)
    if grant_ids:
        await session.execute(
            delete(OAuthRevokedJti).where(OAuthRevokedJti.grant_id.in_(grant_ids))
        )

    # 3. oauth_refresh_tokens (FK -> oauth_clients.id and oauth_grants.id)
    await session.execute(
        delete(OAuthRefreshToken).where(
            (OAuthRefreshToken.client_id.in_(client_uuids))
            | (OAuthRefreshToken.grant_id.in_(grant_ids) if grant_ids else False)
        )
    )

    # 4. oauth_authorization_codes (FK -> oauth_clients.id and oauth_grants.id)
    await session.execute(
        delete(OAuthAuthorizationCode).where(
            (OAuthAuthorizationCode.client_id.in_(client_uuids))
            | (OAuthAuthorizationCode.grant_id.in_(grant_ids) if grant_ids else False)
        )
    )

    # 5. oauth_device_codes (FK -> oauth_clients.id)
    await session.execute(
        delete(OAuthDeviceCode).where(OAuthDeviceCode.client_id.in_(client_uuids))
    )

    # 6. oauth_grants (FK -> oauth_clients.id)
    await session.execute(delete(OAuthGrant).where(OAuthGrant.client_id.in_(client_uuids)))

    # 7. oauth_clients
    del_res = await session.execute(delete(OAuthClient).where(OAuthClient.id.in_(client_uuids)))
    return del_res.rowcount or len(client_uuids)


@oauth_v1_router.get(
    "/admin/oauth-clients",
    summary="Admin list registered OAuth 2.1 clients (AAL2)",
    dependencies=[Depends(require_admin_aal2)],
)
@oauth_v1_router.get(
    "/oauth/admin/oauth-clients",
    include_in_schema=False,
    dependencies=[Depends(require_admin_aal2)],
)
async def admin_list_oauth_clients(  # noqa: PLR0913
    caller: Caller,
    session: Session,
    *,
    status: Annotated[
        Literal["active", "pending_admin_approval", "disabled", "suspended", "revoked"] | None,
        Query(description="Optional filter by client status"),
    ] = None,
    q: Annotated[
        str | None,
        Query(
            description=(
                "Case-insensitive search query across client_name, client_id, and redirect_uris"
            )
        ),
    ] = None,
    limit: Annotated[
        int,
        Query(ge=1, le=200, description="Pagination limit (1-200)"),
    ] = 50,
    offset: Annotated[
        int,
        Query(ge=0, description="Pagination offset"),
    ] = 0,
    envelope: Annotated[
        bool,
        Query(description="Wrap response in envelope containing items, total, limit, and offset"),
    ] = False,
) -> JSONResponse:
    """Workspace/Server Admin list of all dynamically registered OAuth clients."""
    await _require_admin_aal2(caller, session)

    stmt = select(OAuthClient)
    count_stmt = select(func.count(OAuthClient.id))

    if status is not None:
        stmt = stmt.where(OAuthClient.status == status)
        count_stmt = count_stmt.where(OAuthClient.status == status)

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        search_filter = (
            OAuthClient.client_name.ilike(pattern)
            | OAuthClient.client_id.ilike(pattern)
            | func.array_to_string(OAuthClient.redirect_uris, " ").ilike(pattern)
        )
        stmt = stmt.where(search_filter)
        count_stmt = count_stmt.where(search_filter)

    total = (await session.execute(count_stmt)).scalar_one()

    stmt = stmt.order_by(OAuthClient.created_at.desc()).offset(offset).limit(limit)
    records = (await session.execute(stmt)).scalars().all()

    items = [
        {
            "client_id": c.client_id,
            "client_name": c.client_name,
            "client_type": c.client_type,
            "client_secret_prefix": c.client_secret_prefix,
            "redirect_uris": c.redirect_uris,
            "status": c.status,
            "created_at": c.created_at.isoformat(),
            "updated_at": c.updated_at.isoformat(),
        }
        for c in records
    ]

    resp_headers = {"X-Total-Count": str(total)}
    if envelope:
        return JSONResponse(
            {
                "items": items,
                "total": total,
                "limit": limit,
                "offset": offset,
            },
            headers=resp_headers,
        )

    return JSONResponse(items, headers=resp_headers)


@oauth_v1_router.patch(
    "/admin/oauth-clients/{client_id}",
    summary="Admin approve or disable OAuth client (AAL2)",
    dependencies=[Depends(require_admin_aal2)],
)
@oauth_v1_router.patch(
    "/oauth/admin/oauth-clients/{client_id}",
    include_in_schema=False,
    dependencies=[Depends(require_admin_aal2)],
)
async def admin_patch_oauth_client(
    client_id: str,
    payload: OAuthClientPatchRequest,
    caller: Caller,
    session: Session,
) -> JSONResponse:
    """Workspace Admin approval for dynamically registered clients requiring AAL2."""
    await _require_admin_aal2(caller, session)

    stmt = select(OAuthClient).where(OAuthClient.client_id == client_id)
    client_record = (await session.execute(stmt)).scalar_one_or_none()
    if client_record is None:
        not_found()

    if payload.redirect_uris is not None:
        validate_registration_redirect_uris(payload.redirect_uris)
        client_record.redirect_uris = payload.redirect_uris
    if payload.client_name is not None:
        client_record.client_name = payload.client_name
    if payload.status is not None:
        client_record.status = payload.status
        if payload.status in ("disabled", "suspended", "revoked"):
            stmt_g = select(OAuthGrant).where(
                OAuthGrant.client_id == client_record.id,
                OAuthGrant.revoked_at.is_(None),
            )
            grants = (await session.execute(stmt_g)).scalars().all()
            for g in grants:
                await revoke_grant_family(session, g.id, g.workspace_id)

    client_record.updated_at = datetime.now(UTC)
    await session.commit()

    return JSONResponse(
        {
            "client_id": client_record.client_id,
            "client_name": client_record.client_name,
            "client_type": client_record.client_type,
            "client_secret_prefix": client_record.client_secret_prefix,
            "status": client_record.status,
            "redirect_uris": client_record.redirect_uris,
            "updated_at": client_record.updated_at.isoformat(),
        }
    )


@oauth_v1_router.delete(
    "/admin/oauth-clients/{client_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Admin revoke or delete OAuth client (AAL2)",
    dependencies=[Depends(require_admin_aal2)],
)
@oauth_v1_router.delete(
    "/oauth/admin/oauth-clients/{client_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    include_in_schema=False,
    dependencies=[Depends(require_admin_aal2)],
)
async def admin_delete_oauth_client(
    client_id: str,
    caller: Caller,
    session: Session,
    *,
    permanent: Annotated[
        bool,
        Query(description="Whether to permanently hard-delete client and cascade tokens/grants"),
    ] = False,
) -> Response:
    """Admin revocation of OAuth client and all issued grants, or permanent cascade deletion."""
    await _require_admin_aal2(caller, session)

    stmt = select(OAuthClient).where(OAuthClient.client_id == client_id)
    client_record = (await session.execute(stmt)).scalar_one_or_none()
    if client_record is None:
        not_found()

    if permanent:
        await _permanently_delete_clients(session, [client_record.id])
        await session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    stmt_g = select(OAuthGrant).where(
        OAuthGrant.client_id == client_record.id,
        OAuthGrant.revoked_at.is_(None),
    )
    grants = (await session.execute(stmt_g)).scalars().all()
    for g in grants:
        await revoke_grant_family(session, g.id, g.workspace_id)

    client_record.status = "revoked"
    client_record.updated_at = datetime.now(UTC)
    await session.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _has_active_grants_or_tokens(
    session: AsyncSession,
    client_internal_id: uuid.UUID,
    now_ts: datetime,
) -> bool:
    """Check whether a client has active grants or non-expired refresh tokens."""
    stmt_grants = select(func.count(OAuthGrant.id)).where(
        OAuthGrant.client_id == client_internal_id,
        OAuthGrant.revoked_at.is_(None),
    )
    if (await session.execute(stmt_grants)).scalar_one() > 0:
        return True

    stmt_tokens = select(func.count(OAuthRefreshToken.id)).where(
        OAuthRefreshToken.client_id == client_internal_id,
        OAuthRefreshToken.revoked_at.is_(None),
        OAuthRefreshToken.expires_at > now_ts,
    )
    return (await session.execute(stmt_tokens)).scalar_one() > 0


async def _collect_stale_clients(
    session: AsyncSession,
    where_clause: ColumnElement[bool],
    already_selected: set[uuid.UUID],
    now_ts: datetime,
) -> dict[uuid.UUID, str]:
    """Collect candidate clients matching where_clause that have zero active grants or tokens."""
    stmt = select(OAuthClient).where(where_clause)
    clients = (await session.execute(stmt)).scalars().all()
    found: dict[uuid.UUID, str] = {}
    for c in clients:
        if c.id not in already_selected and not await _has_active_grants_or_tokens(
            session, c.id, now_ts
        ):
            found[c.id] = c.client_id
    return found


@oauth_v1_router.post(
    "/admin/oauth-clients/bulk-delete",
    summary="Admin bulk delete or purge OAuth clients (AAL2)",
    dependencies=[Depends(require_admin_aal2)],
)
@oauth_v1_router.post(
    "/oauth/admin/oauth-clients/bulk-delete",
    include_in_schema=False,
    dependencies=[Depends(require_admin_aal2)],
)
async def admin_bulk_delete_oauth_clients(
    payload: OAuthClientBulkDeleteRequest,
    caller: Caller,
    session: Session,
) -> JSONResponse:
    """Atomically hard-delete specific clients or purge stale DCR / revoked clients."""
    await _require_admin_aal2(caller, session)

    if not payload.client_ids and not payload.purge_unused_dcr and not payload.purge_revoked:
        raise ProblemException(
            code="INVALID_BULK_DELETE_REQUEST",
            status=400,
            title="Invalid Bulk Delete Request",
            detail=(
                "At least one target mode (client_ids, purge_unused_dcr, or purge_revoked) "
                "must be specified."
            ),
        )

    targets_to_delete: dict[uuid.UUID, str] = {}
    now_ts = datetime.now(UTC)

    # 1. Explicit client_ids
    if payload.client_ids:
        stmt_explicit = select(OAuthClient).where(OAuthClient.client_id.in_(payload.client_ids))
        explicit_clients = (await session.execute(stmt_explicit)).scalars().all()
        for c in explicit_clients:
            targets_to_delete[c.id] = c.client_id

    # 2. Purge unused DCR clients
    if payload.purge_unused_dcr:
        stale_dcr = await _collect_stale_clients(
            session,
            OAuthClient.created_by_id.is_(None),
            set(targets_to_delete.keys()),
            now_ts,
        )
        targets_to_delete.update(stale_dcr)

    # 3. Purge revoked clients
    if payload.purge_revoked:
        stale_revoked = await _collect_stale_clients(
            session,
            OAuthClient.status == "revoked",
            set(targets_to_delete.keys()),
            now_ts,
        )
        targets_to_delete.update(stale_revoked)

    target_uuids = list(targets_to_delete.keys())
    deleted_client_ids = [targets_to_delete[uid] for uid in target_uuids]

    if target_uuids:
        await _permanently_delete_clients(session, target_uuids)

    await session.commit()

    return JSONResponse(
        {
            "deleted_count": len(deleted_client_ids),
            "deleted_client_ids": sorted(deleted_client_ids),
        }
    )


# =========================================================================
# RFC 8628 Device Flow Activation & Personal MCP Keys
# =========================================================================


class DeviceActivateRequest(BaseModel):
    """Payload for RFC 8628 OAuth 2.0 device authorization activation."""

    user_code: str = Field(
        description="Normalized 8-character device verification user code (e.g. WDFG-BTRJ)"
    )
    approved: bool = Field(
        description="Whether the authenticating user approves or denies authorization"
    )
    scopes: list[str] | None = Field(
        default=None, description="Optional narrowed scopes granted to the device session"
    )
    allowed_projects: list[uuid.UUID] | None = Field(
        default=None, description="Optional list of project UUIDs granted to the device session"
    )
    scope_tier_opt_in: Literal["workspace", "server"] | None = Field(
        default=None,
        description="Explicit opt-in required for all-project workspace or server tier grants",
    )


class PersonalMcpKeyMintRequest(BaseModel):
    """Payload for minting a personal Model Context Protocol (MCP) API access key."""

    surface: Literal["agent", "docs", "admin"] = Field(
        description="Target MCP surface tier: agent, docs, or admin"
    )
    scopes: list[str] = Field(description="List of capability scope tokens granted to this key")
    expires_in_days: int | None = Field(
        default=30, ge=1, le=365, description="Token validity duration in days"
    )
    unlimited: bool = Field(
        default=False, description="Whether to request an unlimited lifetime key"
    )
    confirm_unlimited: bool = Field(
        default=False, description="Explicit confirmation for minting an unlimited lifetime key"
    )
    disabled_tools: list[str] = Field(
        default_factory=list, description="Tool names explicitly narrowed and disabled on this key"
    )


@oauth_v1_router.get(
    "/oauth/device/info",
    summary="Get pending device authorization info",
)
async def get_device_info(
    request: Request,
    session: Session,
    user_code: Annotated[str, Query(description="User code in format XXXX-XXXX")],
) -> JSONResponse:
    """Retrieve metadata for a pending device authorization request."""
    client_ip = _resolve_oauth_client_ip(request)
    rate_limiter, session_hmac_key = _get_oauth_rate_limit_deps(request)
    await enforce_device_rate_limit(
        rate_limiter,
        client_ip,
        session_hmac_key=session_hmac_key,
    )
    info = await get_device_code_info(session, user_code, rate_limit_key=client_ip)
    is_server_admin = False
    is_workspace_admin = False
    is_workspace_member = False
    if _is_real_pg_session(session):
        is_server_admin = bool(
            (
                await session.execute(
                    text("SELECT app_principal_has_role(NULL, CAST(:roles AS text[]))"),
                    {"roles": ["SERVER_ADMIN"]},
                )
            ).scalar_one()
        )
        is_workspace_admin = bool(
            (
                await session.execute(
                    text("SELECT app_principal_has_role(NULL, CAST(:roles AS text[]))"),
                    {"roles": ["SERVER_ADMIN", "WORKSPACE_ADMIN"]},
                )
            ).scalar_one()
        )
        is_workspace_member = bool(
            (
                await session.execute(
                    text("SELECT app_principal_has_role(NULL, CAST(:roles AS text[]))"),
                    {"roles": ["SERVER_ADMIN", "WORKSPACE_ADMIN", "WORKSPACE_MEMBER"]},
                )
            ).scalar_one()
        )
    has_destructive = "admin:destructive" in info.requested_scopes
    is_admin_req = info.surface == "admin" or "/mcp/admin" in (info.resource or "")
    is_project_bound = info.scope_tier == "project"
    can_opt_in_workspace = not is_project_bound and (
        is_workspace_admin if (is_admin_req or has_destructive) else is_workspace_member
    )
    can_opt_in_server = not is_project_bound and is_server_admin
    return JSONResponse(
        {
            "user_code": info.user_code,
            "client_name": info.client_name,
            "client_id": info.client_id,
            "resource": info.resource,
            "surface": info.surface,
            "requested_scopes": info.requested_scopes,
            "allowed_projects": (
                [str(p) for p in info.allowed_projects] if info.allowed_projects else None
            ),
            "expires_at": info.expires_at.isoformat(),
            "scope_tier": info.scope_tier,
            "can_opt_in_workspace_tier": can_opt_in_workspace,
            "can_opt_in_server_tier": can_opt_in_server,
            "requires_aal2": info.requires_aal2,
        }
    )


@oauth_v1_router.post(
    "/oauth/device/activate",
    summary="Activate or deny RFC 8628 device code",
)
async def activate_device(  # noqa: C901, PLR0912
    request: Request,
    body: DeviceActivateRequest,
    caller: Caller,
    session: Session,
) -> JSONResponse:
    """Approve or deny a device authorization request with optional scope and project narrowing.

    Per RFC 8628 Sections 3.3 and 5.4 (and aligned with OAuth 2.0 Security BCP / RFC 9700),
    device activation is a user-interaction endpoint and rejects non-interactive API keys,
    MCP credentials, boundary-confined tokens, and callers without an interactive session
    across all surfaces (agent, docs, admin). This prevents headless tokens from
    self-approving persistent refresh grants without changing browser-based interaction.
    """
    if not verify_same_origin_request(request):
        raise ProblemException(
            code="CSRF_INVALID",
            status=403,
            title="CSRF Validation Failed",
            detail="Cross-origin device activation request rejected.",
        )

    client_ip = _resolve_oauth_client_ip(request)
    rate_limiter, session_hmac_key = _get_oauth_rate_limit_deps(request)
    await enforce_device_rate_limit(
        rate_limiter,
        client_ip,
        session_hmac_key=session_hmac_key,
    )
    if (
        caller.is_mcp_credential
        or caller.session_id is None
        or caller.credential_boundary is not None
    ):
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Interactive Session Required",
            detail=(
                "RFC 8628 device activation requires an interactive browser session "
                "(RFC 8628 Section 3.3 / 5.4)."
            ),
        )
    if body.approved:
        code_row = await lookup_device_code_for_activation(session, body.user_code)
        has_destructive_scope = code_row is not None and (
            (body.scopes is not None and "admin:destructive" in body.scopes)
            or (body.scopes is None and "admin:destructive" in (code_row.requested_scopes or ()))
        )
        if (
            code_row is not None
            and code_row.status == "pending"
            and code_row.expires_at > datetime.now(UTC)
            and (
                code_row.surface == "admin"
                or "/mcp/admin" in (code_row.resource or "")
                or has_destructive_scope
            )
        ):
            _t_surf, _t_ws, t_proj_key = parse_resource_target(code_row.resource or "")
            eff_projs = (
                body.allowed_projects
                if body.allowed_projects is not None
                else code_row.allowed_projects
            )
            target_proj_id: uuid.UUID | None = None
            missing_target_proj = False
            if t_proj_key is not None:
                raw_proj_id = (
                    await session.execute(
                        text("SELECT resolve_project_id_by_key_or_id(:ws_id, :ident)"),
                        {"ws_id": caller.workspace_id, "ident": t_proj_key},
                    )
                ).scalar_one_or_none()
                if raw_proj_id is None:
                    missing_target_proj = True
                else:
                    target_proj_id = (
                        raw_proj_id
                        if isinstance(raw_proj_id, uuid.UUID)
                        else uuid.UUID(str(raw_proj_id))
                    )
            per_project_admin_check = (
                not has_destructive_scope
                and target_proj_id is None
                and body.scope_tier_opt_in is None
                and bool(eff_projs)
                and _is_real_pg_session(session)
            )
            admin_err = await _check_admin_oauth_access(
                session,
                caller,
                project_id=None if has_destructive_scope else target_proj_id,
                check_role=not missing_target_proj and not per_project_admin_check,
            )
            if admin_err is not None:
                err_code, err_detail = admin_err
                raise ProblemException(
                    code=err_code,
                    status=403,
                    title="Admin Authorization Denied",
                    detail=err_detail,
                )
            if missing_target_proj:
                raise ProblemException(
                    code="FORBIDDEN",
                    status=403,
                    title="Admin Authorization Denied",
                    detail="Target project in device authorization resource was not found.",
                )
            if per_project_admin_check and eff_projs:
                for pid in eff_projs:
                    proj_admin_err = await _check_admin_oauth_access(
                        session,
                        caller,
                        project_id=pid,
                        check_role=True,
                    )
                    if proj_admin_err is not None:
                        raise ProblemException(
                            code=proj_admin_err[0],
                            status=403,
                            title="Admin Authorization Denied",
                            detail=(
                                "Admin device approval requires ADMIN dominance on every "
                                "requested project."
                            ),
                        )
            if (
                target_proj_id is not None
                and eff_projs is not None
                and (len(eff_projs) != 1 or eff_projs[0] != target_proj_id)
            ):
                raise ProblemException(
                    code="FORBIDDEN",
                    status=403,
                    title="Admin Authorization Denied",
                    detail=(
                        "Allowed projects must match the project targeted by the "
                        "admin device authorization resource."
                    ),
                )

    is_aal2 = caller.aal_level == _REQUIRED_AAL_LEVEL
    grant = await activate_device_code(
        session,
        raw_user_code=body.user_code,
        principal_id=caller.principal_id,
        workspace_id=caller.workspace_id,
        approved=body.approved,
        allowed_scopes=body.scopes,
        allowed_projects=body.allowed_projects,
        scope_tier_opt_in=body.scope_tier_opt_in,
        session_id=caller.session_id,
        aal2_verified_at=caller.aal2_verified_at,
        rate_limit_key=client_ip,
        is_aal2=is_aal2,
    )
    return JSONResponse({"status": "approved" if grant is not None else "denied"})
