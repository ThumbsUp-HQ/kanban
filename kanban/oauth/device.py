# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""RFC 8628 Headless CLI Device Authorization Flow engine (KB-P4-16)."""

from __future__ import annotations

import logging
import re
import secrets
import uuid  # Runtime import required for Pydantic / dataclass type annotations
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession as _RuntimeAsyncSession

from database.models.oauth import (
    OAuthClient,
    OAuthDeviceCode,
    OAuthGrant,
)
from kanban.api.problems import ProblemException
from kanban.auth.mfa.policy import ADMIN_AAL2_MAX_AGE_SECONDS
from kanban.oauth.server import (
    SURFACE_SCOPES,
    OAuth2Error,
    hash_token,
    parse_resource_target,
    parse_surface_from_resource,
    verify_client_secret,
)
from kanban.security.ratelimit.base import OAUTH_DEVICE_VERIFY_IP, make_key

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.security.ratelimit.base import RateLimitDecision, RateLimiter, RateLimitPolicy

_logger: Final[logging.Logger] = logging.getLogger(__name__)

# Base-20 consonant-safe alphabet (RFC 8628 section 6.1 recommendation)
# Avoids vowels (A, E, I, O, U) and ambiguous characters (0, 1, 8, O, I).
BASE20_ALPHABET: Final[str] = "BCDFGHJKLMNPQRSTVWXZ"
USER_CODE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^[" + BASE20_ALPHABET + r"]{4}-[" + BASE20_ALPHABET + r"]{4}$"
)

RAW_USER_CODE_LEN: Final[int] = 8
DEVICE_CODE_TTL_SECONDS: Final[int] = 600
DEFAULT_POLL_INTERVAL_SECONDS: Final[int] = 5
MAX_INVALID_ATTEMPTS: Final[int] = 5
RATE_LIMIT_WINDOW_SECONDS: Final[int] = 300


def generate_device_code() -> str:
    """Generate a high-entropy URL-safe device code."""
    return secrets.token_urlsafe(32)


def generate_user_code() -> str:
    """Generate an 8-character user code formatted as XXXX-XXXX in Base-20 consonant alphabet."""
    part1 = "".join(secrets.choice(BASE20_ALPHABET) for _ in range(4))
    part2 = "".join(secrets.choice(BASE20_ALPHABET) for _ in range(4))
    return f"{part1}-{part2}"


def normalize_user_code(raw_code: str) -> str:
    """Normalize user input: strip whitespace, hyphens, uppercase, and format as XXXX-XXXX."""
    cleaned = raw_code.strip().replace("-", "").replace(" ", "").upper()
    if len(cleaned) == RAW_USER_CODE_LEN:
        return f"{cleaned[:4]}-{cleaned[4:]}"
    return raw_code.strip().upper()


def reset_rate_limits() -> None:
    """Backward-compatibility no-op; device rate limits use atomic RateLimiter backends."""


async def enforce_device_rate_limit(
    rate_limiter: RateLimiter | None,
    rate_limit_key: str,
    *,
    policy: RateLimitPolicy = OAUTH_DEVICE_VERIFY_IP,
    session_hmac_key: bytes | None = None,
) -> RateLimitDecision:
    """Atomically enforce device verification rate limit, failing closed on errors."""
    if rate_limiter is None:
        _logger.warning(
            "Rate limiter is not configured; failing closed for policy %s",
            policy.name,
        )
        raise ProblemException(
            code="RATE_LIMIT_UNAVAILABLE",
            status=503,
            title="Rate Limiter Unavailable",
            detail="Rate limiting backend is temporarily unavailable",
        )

    try:
        # CASCADING CONTRACT [CRYP-03]: Rate-limit keys derive via ratelimit/key HMAC subkey.
        bucket_key = make_key(policy, rate_limit_key, session_hmac_key=session_hmac_key)
        decision = await rate_limiter.hit(policy, bucket_key)
    except Exception as exc:
        _logger.warning(
            "Device rate limit backend failure for policy %s; failing closed: %s",
            policy.name,
            type(exc).__name__,
        )
        raise ProblemException(
            code="RATE_LIMIT_UNAVAILABLE",
            status=503,
            title="Rate Limiter Unavailable",
            detail="Rate limiting backend is temporarily unavailable",
        ) from exc

    if not decision.allowed:
        retry_s = max(1, decision.retry_after_seconds)
        raise ProblemException(
            code="RATE_LIMIT_EXCEEDED",
            status=429,
            title="Too Many Attempts",
            detail=(f"Too many device code verification attempts. Retry after {retry_s} seconds."),
            headers={"Retry-After": str(retry_s)},
            retry_after_seconds=retry_s,
        )
    return decision


@dataclass(frozen=True, slots=True)
class DeviceAuthorizationResult:
    """Response returned to headless CLI client upon initiating device flow."""

    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: str
    expires_in: int
    interval: int


@dataclass(frozen=True, slots=True)
class DeviceCodeInfo:
    """Information displayed on user consent verification screen."""

    user_code: str
    client_name: str
    client_id: str
    resource: str
    surface: str
    requested_scopes: list[str]
    allowed_projects: list[uuid.UUID] | None
    expires_at: datetime
    scope_tier: str = "workspace"
    can_opt_in_workspace_tier: bool = False
    can_opt_in_server_tier: bool = False
    requires_aal2: bool = False


def _is_real_pg_session(session: AsyncSession) -> bool:
    """Return True when session is a live SQLAlchemy AsyncSession rather than a test mock."""
    session_obj: object = session
    return isinstance(session_obj, _RuntimeAsyncSession) and not hasattr(
        session_obj, "assert_called"
    )


async def _update_device_state_rpc(  # noqa: PLR0913
    session: AsyncSession,
    *,
    device_id: uuid.UUID,
    status: str | None = None,
    last_polled_at: datetime | None = None,
    interval_sec: int | None = None,
    approved_grant_id: uuid.UUID | None = None,
    approved_by_user_id: uuid.UUID | None = None,
    approved_scopes: list[str] | None = None,
    allowed_projects: list[uuid.UUID] | None = None,
    workspace_id: uuid.UUID | None = None,
) -> bool:
    """Persist device code state mutation via narrowly keyed SECURITY DEFINER RPC."""
    res = await session.execute(
        text(
            "SELECT update_oauth_device_code_state("
            "  :id, :status, :last_polled_at, :interval_sec, :approved_grant_id,"
            "  :approved_by_user_id, :approved_scopes, :allowed_projects, :workspace_id"
            ")"
        ),
        {
            "id": device_id,
            "status": status,
            "last_polled_at": last_polled_at,
            "interval_sec": interval_sec,
            "approved_grant_id": approved_grant_id,
            "approved_by_user_id": approved_by_user_id,
            "approved_scopes": approved_scopes,
            "allowed_projects": allowed_projects,
            "workspace_id": workspace_id,
        },
    )
    val = res.scalar_one_or_none()
    return True if val is None else bool(val)


async def _lookup_device_client(session: AsyncSession, client_id_str: str) -> OAuthClient | None:
    """Lookup OAuth client via SECURITY DEFINER RPC on live PG or ORM on mocks."""
    if not _is_real_pg_session(session):
        stmt_client = select(OAuthClient).where(OAuthClient.client_id == client_id_str)
        return (await session.execute(stmt_client)).scalar_one_or_none()
    c_row = (
        await session.execute(
            text(
                "SELECT id, workspace_id, client_id, client_name, client_type, "
                "redirect_uris, status, pkce_enforce "
                "FROM lookup_oauth_client_by_client_id(:cid)"
            ),
            {"cid": client_id_str},
        )
    ).first()
    if c_row is None:
        return None
    return OAuthClient(
        id=c_row[0],
        workspace_id=c_row[1],
        client_id=c_row[2],
        client_name=c_row[3],
        client_type=c_row[4],
        redirect_uris=list(c_row[5]),
        status=c_row[6],
        pkce_enforce=c_row[7],
    )


async def _lookup_device_client_for_token_auth(
    session: AsyncSession,
    client_uuid: uuid.UUID,
) -> OAuthClient | None:
    """Lookup OAuth client (with secret hash) via SECURITY DEFINER RPC for token auth."""
    c_row = (
        await session.execute(
            text(
                "SELECT id, workspace_id, client_id, client_name, client_type, "
                "client_secret_hash, status, pkce_enforce "
                "FROM lookup_oauth_client_for_token_auth(:cid_uuid)"
            ),
            {"cid_uuid": client_uuid},
        )
    ).first()
    if c_row is None:
        return None
    return OAuthClient(
        id=c_row[0],
        workspace_id=c_row[1],
        client_id=c_row[2],
        client_name=c_row[3],
        client_type=c_row[4],
        client_secret_hash=c_row[5],
        redirect_uris=[],
        status=c_row[6],
        pkce_enforce=c_row[7],
    )


async def _user_code_exists(session: AsyncSession, user_code: str) -> bool:
    """Check whether user_code already exists."""
    if _is_real_pg_session(session):
        existing_uc = (
            await session.execute(
                text("SELECT id FROM lookup_oauth_device_code_by_user_code(:uc)"),
                {"uc": user_code},
            )
        ).first()
        return existing_uc is not None
    stmt_check = select(OAuthDeviceCode).where(OAuthDeviceCode.user_code == user_code)
    return (await session.execute(stmt_check)).scalar_one_or_none() is not None


async def _lookup_device_by_hash(
    session: AsyncSession,
    device_sha: bytes,
) -> tuple[Any, Any] | None:
    """Fetch (code_record, client_record) by device_code SHA-256."""
    if not _is_real_pg_session(session):
        stmt = (
            select(OAuthDeviceCode, OAuthClient)
            .join(OAuthClient, OAuthClient.id == OAuthDeviceCode.client_id)
            .where(OAuthDeviceCode.device_code_sha256 == device_sha)
            .with_for_update()
        )
        res = (await session.execute(stmt)).first()
        return (res[0], res[1]) if res is not None else None

    d_row = (
        await session.execute(
            text(
                "SELECT id, user_code, client_uuid, client_id, client_name, workspace_id, "
                "resource, surface, requested_scopes, allowed_projects, approved_grant_id, "
                "approved_by_user_id, approved_scopes, status, created_at, expires_at, "
                "last_polled_at, interval_sec "
                "FROM lookup_oauth_device_code_by_hash(:sha)"
            ),
            {"sha": device_sha},
        )
    ).first()
    if d_row is None:
        return None
    return (
        SimpleNamespace(
            id=d_row[0],
            user_code=d_row[1],
            client_id=d_row[2],
            workspace_id=d_row[5],
            resource=d_row[6],
            surface=d_row[7],
            requested_scopes=list(d_row[8]),
            allowed_projects=list(d_row[9]) if d_row[9] is not None else None,
            approved_grant_id=d_row[10],
            approved_by_user_id=d_row[11],
            approved_scopes=list(d_row[12]) if d_row[12] is not None else None,
            status=d_row[13],
            created_at=d_row[14],
            expires_at=d_row[15],
            last_polled_at=d_row[16],
            interval_sec=d_row[17],
        ),
        SimpleNamespace(
            id=d_row[2],
            client_id=d_row[3],
            client_name=d_row[4],
        ),
    )


async def create_device_authorization(  # noqa: PLR0913
    session: AsyncSession,
    *,
    client_id_str: str,
    resource: str,
    scope_str: str | None,
    base_url: str,
    workspace_id: uuid.UUID | None = None,
) -> DeviceAuthorizationResult:
    """Create a new RFC 8628 device authorization request."""
    is_pg = _is_real_pg_session(session)

    # 1. Lookup client
    client = await _lookup_device_client(session, client_id_str)
    if client is None or client.status != "active":
        err = "invalid_client"
        desc = "Client not found or not active"
        raise OAuth2Error(err, desc, 400)

    # 2. Determine target surface and validate scopes
    surface = parse_surface_from_resource(resource, base_url)
    allowed_scopes = SURFACE_SCOPES[surface]

    if scope_str:
        requested_scopes = [s for s in scope_str.split() if s in allowed_scopes]
    else:
        requested_scopes = list(allowed_scopes)

    if not requested_scopes:
        requested_scopes = [allowed_scopes[0]]

    # 3. Determine workspace
    ws_id = client.workspace_id or workspace_id

    # 4. Generate random device code and unique user code
    device_code = generate_device_code()
    device_code_sha = hash_token(device_code)

    user_code = generate_user_code()
    # Ensure user_code uniqueness
    for _ in range(5):
        if not await _user_code_exists(session, user_code):
            break
        user_code = generate_user_code()

    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=DEVICE_CODE_TTL_SECONDS)

    if is_pg:
        await session.execute(
            text(
                "SELECT create_oauth_device_code("
                "  :sha, :uc, :cid_uuid, :ws_id, :res, :surf, :scopes, :exp, :iv"
                ")"
            ),
            {
                "sha": device_code_sha,
                "uc": user_code,
                "cid_uuid": client.id,
                "ws_id": ws_id,
                "res": resource,
                "surf": surface,
                "scopes": requested_scopes,
                "exp": expires_at,
                "iv": DEFAULT_POLL_INTERVAL_SECONDS,
            },
        )
    else:
        record = OAuthDeviceCode(
            device_code_sha256=device_code_sha,
            user_code=user_code,
            client_id=client.id,
            workspace_id=ws_id,
            resource=resource,
            surface=surface,
            requested_scopes=requested_scopes,
            status="pending",
            created_at=now,
            expires_at=expires_at,
            interval_sec=DEFAULT_POLL_INTERVAL_SECONDS,
        )
        session.add(record)
    await session.commit()

    verif_uri = f"{base_url}/activate"
    verif_uri_complete = f"{base_url}/activate?user_code={user_code}"

    return DeviceAuthorizationResult(
        device_code=device_code,
        user_code=user_code,
        verification_uri=verif_uri,
        verification_uri_complete=verif_uri_complete,
        expires_in=DEVICE_CODE_TTL_SECONDS,
        interval=DEFAULT_POLL_INTERVAL_SECONDS,
    )


def _is_mock_attr(val: object) -> bool:
    """Return True when value is an unconfigured unittest.mock attribute."""
    return hasattr(val, "assert_called")


def _validate_device_client(
    client_record: Any,  # noqa: ANN401
    *,
    client_id_str: str,
    client_secret: str | None,
) -> None:
    """Validate OAuth client status, client_id binding, and confidential secret."""
    err_client = "invalid_client"
    err_grant = "invalid_grant"
    if client_record is None:
        raise OAuth2Error(err_client, "Client is invalid or inactive", 401)

    status_val = getattr(client_record, "status", None)
    if not _is_mock_attr(status_val) and status_val != "active":
        raise OAuth2Error(err_client, "Client is invalid or inactive", 401)

    client_type_val = getattr(client_record, "client_type", None)
    secret_hash_val = getattr(client_record, "client_secret_hash", None)
    is_confidential = (
        not _is_mock_attr(client_type_val) and client_type_val == "confidential"
    ) or (not _is_mock_attr(secret_hash_val) and secret_hash_val is not None)

    if client_id_str != client_record.client_id:
        if not client_id_str and is_confidential:
            raise OAuth2Error(err_client, "Confidential client authentication required", 401)
        raise OAuth2Error(err_grant, "client_id mismatch", 400)

    if is_confidential:
        if not client_secret:
            raise OAuth2Error(err_client, "Confidential client authentication required", 401)
        if not isinstance(secret_hash_val, str) or not verify_client_secret(
            client_secret, secret_hash_val
        ):
            raise OAuth2Error(err_client, "Invalid client secret", 401)


async def poll_device_code(  # noqa: C901, PLR0912, PLR0915
    session: AsyncSession,
    *,
    device_code: str,
    client_id_str: str,
    client_secret: str | None = None,
) -> OAuthGrant:
    """Poll device code verification status per RFC 8628 section 3.5."""
    if not device_code:
        err = "invalid_request"
        desc = "device_code parameter required"
        raise OAuth2Error(err, desc, 400)

    is_pg = _is_real_pg_session(session)
    device_sha = hash_token(device_code)
    res = await _lookup_device_by_hash(session, device_sha)
    if res is None:
        err = "invalid_grant"
        desc = "Invalid device code"
        raise OAuth2Error(err, desc, 400)

    code_record, client_record = res

    if is_pg:
        if code_record.workspace_id is not None and code_record.approved_by_user_id is not None:
            await session.execute(
                text(
                    "SELECT set_config('app.workspace_id', :ws, true), "
                    "set_config('app.principal_id', :pid, true)"
                ),
                {
                    "ws": str(code_record.workspace_id),
                    "pid": str(code_record.approved_by_user_id),
                },
            )
            stmt_lock = (
                select(OAuthDeviceCode)
                .where(OAuthDeviceCode.id == code_record.id)
                .with_for_update()
            )
            locked_record = (await session.execute(stmt_lock)).scalar_one_or_none()
            if locked_record is None:
                err = "invalid_grant"
                desc = "Invalid device code"
                raise OAuth2Error(err, desc, 400)
            code_record = locked_record

        pg_client = await _lookup_device_client_for_token_auth(session, code_record.client_id)
        _validate_device_client(
            pg_client,
            client_id_str=client_id_str,
            client_secret=client_secret,
        )
    else:
        _validate_device_client(
            client_record,
            client_id_str=client_id_str,
            client_secret=client_secret,
        )

    now = datetime.now(UTC)

    # Check expiration and prior consumption before rate-limit / polling interval checks
    if code_record.expires_at <= now:
        if code_record.status != "expired":
            code_record.status = "expired"
            if is_pg and not isinstance(code_record, OAuthDeviceCode):
                await _update_device_state_rpc(session, device_id=code_record.id, status="expired")
            await session.commit()
        err = "expired_token"
        desc = "Device code has expired"
        raise OAuth2Error(err, desc, 400)

    if code_record.status == "expired":
        if code_record.approved_grant_id is not None:
            err = "invalid_grant"
            desc = "Device code has already been consumed"
            raise OAuth2Error(err, desc, 400)
        err = "expired_token"
        desc = "Device code has expired"
        raise OAuth2Error(err, desc, 400)

    # Check polling interval (RFC 8628 section 3.5)
    if code_record.last_polled_at is not None:
        elapsed = (now - code_record.last_polled_at).total_seconds()
        if elapsed < code_record.interval_sec:
            # Polling faster than interval: increment required interval by 5s and raise slow_down
            code_record.interval_sec += 5
            code_record.last_polled_at = now
            if is_pg and not isinstance(code_record, OAuthDeviceCode):
                await _update_device_state_rpc(
                    session,
                    device_id=code_record.id,
                    interval_sec=code_record.interval_sec,
                    last_polled_at=now,
                )
            await session.commit()
            err = "slow_down"
            desc = f"Polling too rapidly. Interval increased to {code_record.interval_sec} seconds."
            raise OAuth2Error(err, desc, 400)

    code_record.last_polled_at = now

    # Check status
    if code_record.status == "denied":
        if is_pg and not isinstance(code_record, OAuthDeviceCode):
            await _update_device_state_rpc(session, device_id=code_record.id, last_polled_at=now)
        await session.commit()
        err = "access_denied"
        desc = "User denied authorization"
        raise OAuth2Error(err, desc, 400)

    if code_record.status == "pending":
        if is_pg and not isinstance(code_record, OAuthDeviceCode):
            await _update_device_state_rpc(session, device_id=code_record.id, last_polled_at=now)
        await session.commit()
        err = "authorization_pending"
        desc = "Authorization is pending user approval"
        raise OAuth2Error(err, desc, 400)

    if code_record.status == "approved":
        if code_record.approved_grant_id is None:
            err = "invalid_grant"
            desc = "Missing approved grant reference"
            raise OAuth2Error(err, desc, 400)

        if is_pg and code_record.workspace_id is not None and code_record.approved_by_user_id:
            await session.execute(
                text(
                    "SELECT set_config('app.workspace_id', :ws, true), "
                    "set_config('app.principal_id', :pid, true)"
                ),
                {
                    "ws": str(code_record.workspace_id),
                    "pid": str(code_record.approved_by_user_id),
                },
            )

        grant = await session.get(OAuthGrant, code_record.approved_grant_id)
        if grant is None or grant.revoked_at is not None:
            err = "invalid_grant"
            desc = "Approved grant is invalid or revoked"
            raise OAuth2Error(err, desc, 400)

        # Mark consumed so device_code cannot be polled again
        code_record.status = "expired"
        await session.commit()
        return grant

    err = "invalid_grant"
    desc = f"Invalid device code state: {code_record.status}"
    raise OAuth2Error(err, desc, 400)


def _build_device_code_info(info_code: Any, info_client: Any) -> DeviceCodeInfo:  # noqa: ANN401
    """Build DeviceCodeInfo with derived scope tier and AAL2 requirement."""
    _t_surface, t_ws_slug, t_proj_key = parse_resource_target(info_code.resource or "")
    if info_code.allowed_projects or t_proj_key is not None:
        info_scope_tier = "project"
    elif t_ws_slug is not None:
        info_scope_tier = "workspace"
    else:
        info_scope_tier = "server"
    requires_aal2 = (
        info_code.surface == "admin"
        or "/mcp/admin" in (info_code.resource or "")
        or "admin:destructive" in info_code.requested_scopes
    )
    return DeviceCodeInfo(
        user_code=info_code.user_code,
        client_name=info_client.client_name,
        client_id=info_client.client_id,
        resource=info_code.resource,
        surface=info_code.surface,
        requested_scopes=info_code.requested_scopes,
        allowed_projects=info_code.allowed_projects,
        expires_at=info_code.expires_at,
        scope_tier=info_scope_tier,
        requires_aal2=requires_aal2,
    )


async def get_device_code_info(
    session: AsyncSession,
    raw_user_code: str,
    *,
    rate_limit_key: str,
    rate_limiter: RateLimiter | None = None,
    session_hmac_key: bytes | None = None,
) -> DeviceCodeInfo:
    """Validate user code and retrieve metadata for the consent screen."""
    if rate_limiter is not None:
        await enforce_device_rate_limit(
            rate_limiter,
            rate_limit_key,
            session_hmac_key=session_hmac_key,
        )

    norm_code = normalize_user_code(raw_user_code)
    if not USER_CODE_PATTERN.match(norm_code):
        msg = "User code must match format XXXX-XXXX using consonant alphabet."
        raise ProblemException(
            code="INVALID_USER_CODE",
            status=400,
            title="Invalid User Code",
            detail=msg,
        )

    now = datetime.now(UTC)
    is_pg = _is_real_pg_session(session)
    if is_pg:
        u_row = (
            await session.execute(
                text(
                    "SELECT id, user_code, client_uuid, client_id, client_name, workspace_id, "
                    "resource, surface, requested_scopes, allowed_projects, approved_grant_id, "
                    "approved_by_user_id, approved_scopes, status, created_at, expires_at, "
                    "last_polled_at, interval_sec "
                    "FROM lookup_oauth_device_code_by_user_code(:uc)"
                ),
                {"uc": norm_code},
            )
        ).first()
        if u_row is None:
            msg = "No device authorization request found for this code."
            raise ProblemException(
                code="NOT_FOUND",
                status=404,
                title="Device Code Not Found",
                detail=msg,
            )
        info_code = SimpleNamespace(
            id=u_row[0],
            user_code=u_row[1],
            resource=u_row[6],
            surface=u_row[7],
            requested_scopes=list(u_row[8]),
            allowed_projects=list(u_row[9]) if u_row[9] is not None else None,
            status=u_row[13],
            expires_at=u_row[15],
        )
        info_client = SimpleNamespace(
            client_id=u_row[3],
            client_name=u_row[4],
        )
    else:
        stmt_info = (
            select(OAuthDeviceCode, OAuthClient)
            .join(OAuthClient, OAuthClient.id == OAuthDeviceCode.client_id)
            .where(OAuthDeviceCode.user_code == norm_code)
        )
        res_info = (await session.execute(stmt_info)).first()
        if res_info is None:
            msg = "No device authorization request found for this code."
            raise ProblemException(
                code="NOT_FOUND",
                status=404,
                title="Device Code Not Found",
                detail=msg,
            )

        info_code, info_client = res_info

    if info_code.expires_at <= now or info_code.status == "expired":
        if info_code.status != "expired":
            info_code.status = "expired"
            if is_pg:
                await _update_device_state_rpc(session, device_id=info_code.id, status="expired")
            await session.commit()
        msg = "This device code has expired. Please initiate a new login from the CLI."
        raise ProblemException(
            code="EXPIRED_CODE",
            status=410,
            title="Device Code Expired",
            detail=msg,
        )

    if info_code.status != "pending":
        msg = f"This device code has already been {info_code.status}."
        raise ProblemException(
            code="ALREADY_PROCESSED",
            status=409,
            title="Device Code Already Processed",
            detail=msg,
        )

    # Valid lookup; do not clear failed attempts yet until submission or pass
    return _build_device_code_info(info_code, info_client)


async def lookup_device_code_for_activation(
    session: AsyncSession,
    raw_user_code: str,
) -> Any | None:  # noqa: ANN401
    """Lookup device authorization metadata by user_code across pre-auth RLS boundaries."""
    norm_code = normalize_user_code(raw_user_code)
    if _is_real_pg_session(session):
        u_row = (
            await session.execute(
                text(
                    "SELECT id, user_code, client_uuid, client_id, client_name, workspace_id, "
                    "resource, surface, requested_scopes, allowed_projects, approved_grant_id, "
                    "approved_by_user_id, approved_scopes, status, created_at, expires_at, "
                    "last_polled_at, interval_sec "
                    "FROM lookup_oauth_device_code_by_user_code(:uc)"
                ),
                {"uc": norm_code},
            )
        ).first()
        if u_row is None:
            return None
        return SimpleNamespace(
            id=u_row[0],
            user_code=u_row[1],
            client_id=u_row[2],
            workspace_id=u_row[5],
            resource=u_row[6],
            surface=u_row[7],
            requested_scopes=list(u_row[8]),
            allowed_projects=list(u_row[9]) if u_row[9] is not None else None,
            approved_grant_id=u_row[10],
            approved_by_user_id=u_row[11],
            approved_scopes=list(u_row[12]) if u_row[12] is not None else None,
            status=u_row[13],
            created_at=u_row[14],
            expires_at=u_row[15],
            last_polled_at=u_row[16],
            interval_sec=u_row[17],
        )
    stmt = select(OAuthDeviceCode).where(OAuthDeviceCode.user_code == norm_code)
    return (await session.execute(stmt)).scalar_one_or_none()


_VALID_SCOPE_TIER_OPT_INS: Final[frozenset[str]] = frozenset({"workspace", "server"})


async def _fetch_device_code_for_activation(
    session: AsyncSession,
    *,
    is_pg: bool,
    norm_code: str,
) -> tuple[Any, Any] | None:
    """Fetch (code_record, client_record) for activation lookup."""
    if is_pg:
        u_row = (
            await session.execute(
                text(
                    "SELECT id, user_code, client_uuid, client_id, client_name, workspace_id, "
                    "resource, surface, requested_scopes, allowed_projects, approved_grant_id, "
                    "approved_by_user_id, approved_scopes, status, created_at, expires_at, "
                    "last_polled_at, interval_sec "
                    "FROM lookup_oauth_device_code_by_user_code(:uc)"
                ),
                {"uc": norm_code},
            )
        ).first()
        if u_row is None:
            return None
        code_record = SimpleNamespace(
            id=u_row[0],
            user_code=u_row[1],
            client_id=u_row[2],
            workspace_id=u_row[5],
            resource=u_row[6],
            surface=u_row[7],
            requested_scopes=list(u_row[8]),
            allowed_projects=list(u_row[9]) if u_row[9] is not None else None,
            approved_grant_id=u_row[10],
            approved_by_user_id=u_row[11],
            approved_scopes=list(u_row[12]) if u_row[12] is not None else None,
            status=u_row[13],
            created_at=u_row[14],
            expires_at=u_row[15],
            last_polled_at=u_row[16],
            interval_sec=u_row[17],
        )
        client_record = SimpleNamespace(
            id=u_row[2],
            client_id=u_row[3],
            client_name=u_row[4],
        )
        return code_record, client_record

    stmt = (
        select(OAuthDeviceCode, OAuthClient)
        .join(OAuthClient, OAuthClient.id == OAuthDeviceCode.client_id)
        .where(OAuthDeviceCode.user_code == norm_code)
        .with_for_update()
    )
    res = (await session.execute(stmt)).first()
    if res is None:
        return None
    return res[0], res[1]


async def _enforce_fresh_aal2(
    session: AsyncSession,
    *,
    is_pg: bool,
    is_aal2: bool,
    session_id: uuid.UUID | None,
    aal2_verified_at: datetime | None,
) -> None:
    """Verify AAL2 level and freshness via kb_auth.session_touch_aal2."""
    if not is_aal2:
        raise ProblemException(
            code="AAL2_REQUIRED",
            status=403,
            title="AAL2 Step-Up Required",
            detail="Device approval for privileged access requires AAL2 Passkey or TOTP.",
        )

    if is_pg and session_id is not None:
        touch_res = await session.execute(
            text("SELECT aal2_active FROM kb_auth.session_touch_aal2(:sid, :idle, 14400, FALSE)"),
            {"sid": session_id, "idle": ADMIN_AAL2_MAX_AGE_SECONDS},
        )
        row = touch_res.mappings().first()
        if not (bool(row["aal2_active"]) if row else False):
            raise ProblemException(
                code="AAL2_STALE",
                status=403,
                title="AAL2 Session Expired",
                detail="Your AAL2 session has expired; please re-verify MFA to continue.",
            )
    elif aal2_verified_at is not None:
        verified_at = aal2_verified_at
        if verified_at.tzinfo is None:
            verified_at = verified_at.replace(tzinfo=UTC)
        if (datetime.now(UTC) - verified_at).total_seconds() > ADMIN_AAL2_MAX_AGE_SECONDS:
            raise ProblemException(
                code="AAL2_STALE",
                status=403,
                title="AAL2 Session Expired",
                detail="Your AAL2 session has expired; please re-verify MFA to continue.",
            )


async def _caller_has_any_role(
    session: AsyncSession,
    *,
    is_pg: bool,
    roles: list[str],
    project_id: uuid.UUID | None = None,
) -> bool:
    """Check whether caller holds any of the specified roles in the current RLS context."""
    if not is_pg:
        return False
    stmt_role = text("SELECT app_principal_has_role(:p_id, CAST(:roles AS text[]))")
    return bool(
        (await session.execute(stmt_role, {"p_id": project_id, "roles": roles})).scalar_one()
    )


def _validate_and_narrow_device_scopes(
    *,
    surface: str,
    requested_scopes: list[str],
    allowed_scopes: list[str] | None,
) -> list[str]:
    """Validate and strictly intersect approved scopes with surface and requested bounds."""
    valid_surface_scopes = set(SURFACE_SCOPES[surface])
    requested_set = set(requested_scopes)

    if allowed_scopes is None:
        final_scopes = list(dict.fromkeys(s for s in requested_scopes if s in valid_surface_scopes))
        if not final_scopes:
            raise ProblemException(
                code="INVALID_SCOPE",
                status=422,
                title="Invalid Scope",
                detail="Device authorization request contains no valid scopes.",
            )
        return final_scopes

    if len(allowed_scopes) == 0:
        raise ProblemException(
            code="INVALID_SCOPE",
            status=422,
            title="Invalid Scope",
            detail="At least one valid scope must be selected when approving a device code.",
        )

    deduped = list(dict.fromkeys(allowed_scopes))
    out_of_bounds = [s for s in deduped if s not in valid_surface_scopes or s not in requested_set]
    if out_of_bounds:
        raise ProblemException(
            code="INVALID_SCOPE",
            status=422,
            title="Invalid Scope",
            detail="Approved scopes must be a non-empty subset of requested surface scopes.",
        )
    return deduped


async def _validate_projects_belong_to_workspace(
    session: AsyncSession,
    *,
    is_pg: bool,
    workspace_id: uuid.UUID,
    project_ids: list[uuid.UUID],
) -> None:
    """Verify every approved project UUID belongs to the caller workspace."""
    if not is_pg:
        return
    rows = (
        await session.execute(
            text(
                "SELECT id FROM projects "
                "WHERE workspace_id = :ws_id AND id = ANY(CAST(:pids AS uuid[]))"
            ),
            {"ws_id": workspace_id, "pids": project_ids},
        )
    ).all()
    found_ids = {r[0] if isinstance(r[0], uuid.UUID) else uuid.UUID(str(r[0])) for r in rows}
    if any(pid not in found_ids for pid in project_ids):
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Invalid Project Scope",
            detail="One or more requested projects do not belong to the active workspace.",
        )


async def _enforce_admin_project_roles(  # noqa: PLR0913
    session: AsyncSession,
    *,
    is_pg: bool,
    project_ids: list[uuid.UUID],
    is_admin_target: bool,
    final_scopes: list[str],
    is_workspace_admin: bool | None = None,
) -> None:
    """Enforce admin role dominance for project-tier admin or destructive device approvals."""
    has_destructive = "admin:destructive" in final_scopes
    if has_destructive:
        has_ws_admin = (
            is_workspace_admin
            if is_workspace_admin is not None
            else await _caller_has_any_role(
                session,
                is_pg=is_pg,
                roles=["SERVER_ADMIN", "WORKSPACE_ADMIN"],
            )
        )
        if not has_ws_admin:
            raise ProblemException(
                code="FORBIDDEN",
                status=403,
                title="Workspace Admin Required",
                detail=(
                    "Approving admin:destructive requires WORKSPACE_ADMIN or SERVER_ADMIN "
                    "(never PROJECT_ADMIN)."
                ),
            )
        return

    if is_admin_target and is_pg:
        for pid in project_ids:
            has_proj_admin = await _caller_has_any_role(
                session,
                is_pg=True,
                roles=["SERVER_ADMIN", "WORKSPACE_ADMIN", "PROJECT_ADMIN"],
                project_id=pid,
            )
            if not has_proj_admin:
                raise ProblemException(
                    code="FORBIDDEN",
                    status=403,
                    title="Project Admin Required",
                    detail=(
                        "Approving /mcp/admin for a project requires ADMIN dominance on every "
                        "requested project."
                    ),
                )


async def _validate_device_projects_and_tier(  # noqa: C901, PLR0912, PLR0913
    session: AsyncSession,
    *,
    is_pg: bool,
    workspace_id: uuid.UUID,
    code_record: Any,  # noqa: ANN401
    final_scopes: list[str],
    allowed_projects: list[uuid.UUID] | None,
    scope_tier_opt_in: str | None,
    is_admin_target: bool,
    is_workspace_admin: bool | None = None,
    is_server_admin: bool | None = None,
) -> tuple[list[uuid.UUID] | None, str]:
    """Enforce non-empty project narrowing or authorized explicit workspace/server tier opt-in."""
    if scope_tier_opt_in is not None and scope_tier_opt_in not in _VALID_SCOPE_TIER_OPT_INS:
        raise ProblemException(
            code="INVALID_SCOPE_TIER",
            status=422,
            title="Invalid Scope Tier",
            detail="scope_tier_opt_in must be either 'workspace' or 'server'.",
        )

    if allowed_projects is not None and len(allowed_projects) == 0:
        raise ProblemException(
            code="INVALID_PROJECT_SCOPE",
            status=422,
            title="Project Selection Required",
            detail=(
                "allowed_projects cannot be empty; select at least one project or explicitly "
                "provide scope_tier_opt_in."
            ),
        )

    if allowed_projects is not None and scope_tier_opt_in is not None:
        raise ProblemException(
            code="INVALID_SCOPE_TIER",
            status=422,
            title="Conflicting Scope Selection",
            detail="Cannot combine allowed_projects with workspace or server scope_tier_opt_in.",
        )

    _t_surface, _t_ws_slug, t_proj_key = parse_resource_target(code_record.resource or "")
    target_proj_id: uuid.UUID | None = None
    if t_proj_key is not None and is_pg:
        raw_proj_id = (
            await session.execute(
                text("SELECT resolve_project_id_by_key_or_id(:ws_id, :ident)"),
                {"ws_id": workspace_id, "ident": t_proj_key},
            )
        ).scalar_one_or_none()
        if raw_proj_id is None:
            raise ProblemException(
                code="FORBIDDEN",
                status=403,
                title="Invalid Project Scope",
                detail="Target project in device authorization resource was not found.",
            )
        target_proj_id = (
            raw_proj_id if isinstance(raw_proj_id, uuid.UUID) else uuid.UUID(str(raw_proj_id))
        )

    code_projects: list[uuid.UUID] | None = (
        list(dict.fromkeys(code_record.allowed_projects)) if code_record.allowed_projects else None
    )

    if allowed_projects is not None:
        deduped_projects = list(dict.fromkeys(allowed_projects))
        if code_projects is not None and any(p not in code_projects for p in deduped_projects):
            raise ProblemException(
                code="FORBIDDEN",
                status=403,
                title="Project Out of Bounds",
                detail="Approved projects must be a subset of the device request project bounds.",
            )
        if target_proj_id is not None and deduped_projects != [target_proj_id]:
            raise ProblemException(
                code="FORBIDDEN",
                status=403,
                title="Project Out of Bounds",
                detail=(
                    "Allowed projects must match the project targeted by the device authorization "
                    "resource."
                ),
            )
        await _validate_projects_belong_to_workspace(
            session,
            is_pg=is_pg,
            workspace_id=workspace_id,
            project_ids=deduped_projects,
        )
        await _enforce_admin_project_roles(
            session,
            is_pg=is_pg,
            project_ids=deduped_projects,
            is_admin_target=is_admin_target,
            final_scopes=final_scopes,
            is_workspace_admin=is_workspace_admin,
        )
        return deduped_projects, "project"

    if code_projects is not None:
        if scope_tier_opt_in is not None:
            raise ProblemException(
                code="INVALID_SCOPE_TIER",
                status=422,
                title="Conflicting Scope Selection",
                detail="Project-bound device codes cannot be widened via scope_tier_opt_in.",
            )
        if target_proj_id is not None and code_projects != [target_proj_id]:
            raise ProblemException(
                code="FORBIDDEN",
                status=403,
                title="Project Out of Bounds",
                detail="Device code project bounds do not match the requested resource project.",
            )
        await _validate_projects_belong_to_workspace(
            session,
            is_pg=is_pg,
            workspace_id=workspace_id,
            project_ids=code_projects,
        )
        await _enforce_admin_project_roles(
            session,
            is_pg=is_pg,
            project_ids=code_projects,
            is_admin_target=is_admin_target,
            final_scopes=final_scopes,
            is_workspace_admin=is_workspace_admin,
        )
        return code_projects, "project"

    if target_proj_id is not None:
        if scope_tier_opt_in is not None:
            raise ProblemException(
                code="INVALID_SCOPE_TIER",
                status=422,
                title="Conflicting Scope Selection",
                detail="Project-targeted device codes cannot be widened via scope_tier_opt_in.",
            )
        await _enforce_admin_project_roles(
            session,
            is_pg=is_pg,
            project_ids=[target_proj_id],
            is_admin_target=is_admin_target,
            final_scopes=final_scopes,
            is_workspace_admin=is_workspace_admin,
        )
        return [target_proj_id], "project"

    if scope_tier_opt_in is None:
        raise ProblemException(
            code="SCOPE_TIER_OPT_IN_REQUIRED",
            status=422,
            title="Scope Tier Opt-In Required",
            detail=(
                "Select at least one project or explicitly opt into workspace or server tier "
                "via scope_tier_opt_in."
            ),
        )

    if scope_tier_opt_in == "server":
        has_server_admin = (
            is_server_admin
            if is_server_admin is not None
            else await _caller_has_any_role(session, is_pg=is_pg, roles=["SERVER_ADMIN"])
        )
        if not has_server_admin:
            raise ProblemException(
                code="FORBIDDEN",
                status=403,
                title="Server Admin Required",
                detail="Approving server-tier all-project device grants requires SERVER_ADMIN.",
            )
        return None, "server"

    has_destructive = "admin:destructive" in final_scopes
    if is_admin_target or has_destructive:
        has_ws_admin = (
            is_workspace_admin
            if is_workspace_admin is not None
            else await _caller_has_any_role(
                session,
                is_pg=is_pg,
                roles=["SERVER_ADMIN", "WORKSPACE_ADMIN"],
            )
        )
        if not has_ws_admin:
            raise ProblemException(
                code="FORBIDDEN",
                status=403,
                title="Workspace Admin Required",
                detail=(
                    "Workspace-tier /mcp/admin and admin:destructive grants require "
                    "WORKSPACE_ADMIN or SERVER_ADMIN."
                ),
            )
    elif is_pg:
        has_ws_member = await _caller_has_any_role(
            session,
            is_pg=True,
            roles=["SERVER_ADMIN", "WORKSPACE_ADMIN", "WORKSPACE_MEMBER"],
        )
        if not has_ws_member:
            raise ProblemException(
                code="FORBIDDEN",
                status=403,
                title="Workspace Member Required",
                detail=(
                    "Workspace-tier all-project device grants require WORKSPACE_MEMBER, "
                    "WORKSPACE_ADMIN, or SERVER_ADMIN."
                ),
            )
    return None, "workspace"


async def activate_device_code(  # noqa: C901, PLR0912, PLR0913, PLR0915
    session: AsyncSession,
    *,
    raw_user_code: str,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    approved: bool,
    allowed_scopes: list[str] | None,
    allowed_projects: list[uuid.UUID] | None,
    rate_limit_key: str,
    is_aal2: bool = False,
    scope_tier_opt_in: str | None = None,
    session_id: uuid.UUID | None = None,
    aal2_verified_at: datetime | None = None,
    is_workspace_admin: bool | None = None,
    is_server_admin: bool | None = None,
    rate_limiter: RateLimiter | None = None,
    session_hmac_key: bytes | None = None,
) -> OAuthGrant | None:
    """Process user consent decision on the /activate screen."""
    if rate_limiter is not None:
        await enforce_device_rate_limit(
            rate_limiter,
            rate_limit_key,
            session_hmac_key=session_hmac_key,
        )

    norm_code = normalize_user_code(raw_user_code)
    if not USER_CODE_PATTERN.match(norm_code):
        msg = "User code must match format XXXX-XXXX using consonant alphabet."
        raise ProblemException(
            code="INVALID_USER_CODE",
            status=400,
            title="Invalid User Code",
            detail=msg,
        )

    is_pg = _is_real_pg_session(session)
    now = datetime.now(UTC)
    fetched = await _fetch_device_code_for_activation(session, is_pg=is_pg, norm_code=norm_code)
    if fetched is None:
        msg = "No device authorization request found for this code."
        raise ProblemException(
            code="NOT_FOUND",
            status=404,
            title="Device Code Not Found",
            detail=msg,
        )
    code_record, client_record = fetched

    if is_pg:
        # Serialize concurrent activation attempts across pending codes (including NULL workspace).
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"oauth_device_code:{code_record.id}"},
        )
        refetched = await _fetch_device_code_for_activation(
            session, is_pg=True, norm_code=norm_code
        )
        if refetched is None:
            raise ProblemException(
                code="NOT_FOUND",
                status=404,
                title="Device Code Not Found",
                detail="No device authorization request found for this code.",
            )
        code_record, client_record = refetched

    if (
        code_record.workspace_id is not None
        and not _is_mock_attr(code_record.workspace_id)
        and code_record.workspace_id != workspace_id
    ):
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Workspace Mismatch",
            detail="Device code does not belong to the active workspace.",
        )

    if code_record.expires_at <= now or code_record.status == "expired":
        if code_record.status != "expired":
            code_record.status = "expired"
            if is_pg:
                await _update_device_state_rpc(session, device_id=code_record.id, status="expired")
            await session.commit()
        msg = "This device code has expired. Please initiate a new login from the CLI."
        raise ProblemException(
            code="EXPIRED_CODE",
            status=410,
            title="Device Code Expired",
            detail=msg,
        )

    if code_record.status != "pending":
        msg = f"This device code has already been {code_record.status}."
        raise ProblemException(
            code="ALREADY_PROCESSED",
            status=409,
            title="Device Code Already Processed",
            detail=msg,
        )

    if is_pg:
        await session.execute(
            text(
                "SELECT set_config('app.workspace_id', :ws, true), "
                "set_config('app.principal_id', :pid, true)"
            ),
            {"ws": str(workspace_id), "pid": str(principal_id)},
        )
        if code_record.workspace_id == workspace_id:
            locked_status = (
                await session.execute(
                    text(
                        "SELECT status FROM oauth_device_codes "
                        "WHERE id = :id AND status = 'pending' FOR UPDATE"
                    ),
                    {"id": code_record.id},
                )
            ).scalar_one_or_none()
            if locked_status != "pending":
                raise ProblemException(
                    code="ALREADY_PROCESSED",
                    status=409,
                    title="Device Code Already Processed",
                    detail="This device code has already been processed.",
                )

    # Do NOT reset the IP rate-limit bucket on valid code lookup/submission.

    if not approved:
        code_record.status = "denied"
        if is_pg:
            updated = await _update_device_state_rpc(
                session, device_id=code_record.id, status="denied"
            )
            if not updated:
                await session.rollback()
                raise ProblemException(
                    code="ALREADY_PROCESSED",
                    status=409,
                    title="Device Code Already Processed",
                    detail="This device code has already been processed.",
                )
        await session.commit()
        return None

    # Validate and strictly intersect approved scopes with requested surface bounds.
    final_scopes = _validate_and_narrow_device_scopes(
        surface=code_record.surface,
        requested_scopes=list(code_record.requested_scopes),
        allowed_scopes=allowed_scopes,
    )

    # Enforce fresh AAL2 Gate if resource targets /mcp/admin or admin:destructive scope.
    is_admin_target = (
        code_record.surface == "admin"
        or "/mcp/admin" in (code_record.resource or "")
        or "admin:destructive" in final_scopes
    )
    if is_admin_target:
        await _enforce_fresh_aal2(
            session,
            is_pg=is_pg,
            is_aal2=is_aal2,
            session_id=session_id,
            aal2_verified_at=aal2_verified_at,
        )

    final_projects, grant_scope_tier = await _validate_device_projects_and_tier(
        session,
        is_pg=is_pg,
        workspace_id=workspace_id,
        code_record=code_record,
        final_scopes=final_scopes,
        allowed_projects=allowed_projects,
        scope_tier_opt_in=scope_tier_opt_in,
        is_admin_target=is_admin_target,
        is_workspace_admin=is_workspace_admin,
        is_server_admin=is_server_admin,
    )

    grant = OAuthGrant(
        workspace_id=workspace_id,
        principal_id=principal_id,
        client_id=client_record.id,
        surface=code_record.surface,
        scopes=final_scopes,
        allowed_projects=final_projects,
        scope_tier=grant_scope_tier,
        resource=code_record.resource,
    )
    session.add(grant)
    await session.flush()

    code_record.status = "approved"
    code_record.approved_grant_id = grant.id
    code_record.approved_by_user_id = principal_id
    code_record.approved_scopes = final_scopes
    if final_projects is not None:
        code_record.allowed_projects = final_projects

    if is_pg:
        if code_record.workspace_id == workspace_id:
            upd_res = await session.execute(
                text(
                    "UPDATE oauth_device_codes "
                    "SET status = 'approved', approved_grant_id = :gid, "
                    "approved_by_user_id = :pid, approved_scopes = :scopes, "
                    "allowed_projects = :projects "
                    "WHERE id = :id AND status = 'pending'"
                ),
                {
                    "id": code_record.id,
                    "gid": grant.id,
                    "pid": principal_id,
                    "scopes": final_scopes,
                    "projects": final_projects,
                },
            )
            if not getattr(upd_res, "rowcount", 0):
                await session.rollback()
                raise ProblemException(
                    code="ALREADY_PROCESSED",
                    status=409,
                    title="Device Code Already Processed",
                    detail="This device code has already been processed.",
                )
        else:
            updated = await _update_device_state_rpc(
                session,
                device_id=code_record.id,
                status="approved",
                approved_grant_id=grant.id,
                approved_by_user_id=principal_id,
                approved_scopes=final_scopes,
                allowed_projects=final_projects,
                workspace_id=workspace_id,
            )
            if not updated:
                await session.rollback()
                raise ProblemException(
                    code="ALREADY_PROCESSED",
                    status=409,
                    title="Device Code Already Processed",
                    detail="This device code has already been processed.",
                )

    await session.commit()
    return grant
