# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""LDAP and StartTLS authentication API endpoints (KB-P2-07)."""

from __future__ import annotations

import json
import logging
import time
import unicodedata
import uuid
from typing import TYPE_CHECKING, Annotated, Any, Literal, NoReturn, cast

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request  # noqa: TC002
from starlette.responses import JSONResponse, Response

from database.models.auth import AuthProviderCard
from database.session import RLSContext
from kanban.api.deps import PrincipalContext  # noqa: TC001
from kanban.api.problems import ProblemException
from kanban.api.request_id import bind_request_log_user, format_log_actor
from kanban.api.timing import timing_floor
from kanban.auth.cards.repository import admin_get
from kanban.auth.ldap.client import (
    LdapBindError,
    LdapError,
    LdapTlsError,
    LdapTlsHardClient,
)
from kanban.auth.ldap.config import LdapCardConfig
from kanban.auth.ldap.service import LdapAuthService
from kanban.auth.mfa.policy import require_server_admin_aal2
from kanban.auth.sessions.cookies import (
    attach_session_and_csrf_cookies,
    extract_session_cookie,
)
from kanban.logging import sanitize_log_arg
from kanban.security.client_ip import resolve_client_ip
from kanban.security.envelope import SealedSecret, StaticKekProvider, open_card_secret
from kanban.security.keys import load_key_material
from kanban.security.ratelimit import AUTH_LOGIN_ACCOUNT, AUTH_LOGIN_IP
from kanban.security.ratelimit.base import make_key

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from database.session import RLSSessionFactory
    from kanban.security.envelope import KekProvider
    from kanban.security.ratelimit.base import RateLimiter, RateLimitPolicy

logger = logging.getLogger(__name__)

router = APIRouter(tags=["auth"])

ANONYMOUS_RLS_CONTEXT = RLSContext(
    principal_id=uuid.UUID(int=0),
    workspace_id=uuid.UUID(int=0),
    aal_level=1,
)


class LdapLoginRequest(BaseModel):
    """LDAP username and password login request."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=1024)
    remember_me: bool = Field(default=True, description="Keep signed in on this device")


async def get_auth_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Provide an unauthenticated database session bound to anonymous RLS context."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is not None:
        async with session_factory.session(ANONYMOUS_RLS_CONTEXT) as session:
            yield session
    else:
        msg = "No session_factory configured on application state"
        raise RuntimeError(msg)


def get_ldap_service(request: Request) -> LdapAuthService:
    """Retrieve or construct the LdapAuthService from application state."""
    service = getattr(request.app.state, "ldap_auth_service", None)
    if service is not None:
        return cast("LdapAuthService", service)

    kek_provider: KekProvider | None = getattr(request.app.state, "kek_provider", None)
    if kek_provider is None:
        key_material = getattr(request.app.state, "key_material", None)
        if key_material is None:
            key_material = load_key_material()
        kek_provider = StaticKekProvider(
            {key_material.master_kek_kid: key_material.master_kek},
            current=key_material.master_kek_kid,
        )

    service = LdapAuthService(
        kek_provider=kek_provider,
        identity_resolver=getattr(request.app.state, "identity_resolver", None),
        unix_socket_path=getattr(request.app.state, "ldap_unix_socket_path", None),
    )
    request.app.state.ldap_auth_service = service
    return service


AuthSession = Annotated[AsyncSession, Depends(get_auth_session)]
LdapServiceDep = Annotated[LdapAuthService, Depends(get_ldap_service)]


def _raise_invalid_credentials() -> NoReturn:
    """Raise uniform 401 INVALID_CREDENTIALS preventing user enumeration."""
    raise ProblemException(
        code="INVALID_CREDENTIALS",
        status=401,
        title="Authentication Failed",
        detail="Invalid credentials",
    )


_SURROGATE_MIN = 0xD800
_SURROGATE_MAX = 0xDFFF
_ASCII_CTRL_MAX = 0x20
_ASCII_DEL_ORD = 0x7F


def _resolve_trusted_proxies_setting(request: Request) -> str | None:
    """Return configured trusted_proxies from app.state.settings, or None to use env/defaults."""
    settings = getattr(request.app.state, "settings", None)
    if settings is not None:
        raw = getattr(settings, "trusted_proxies", None)
        if isinstance(raw, str) and raw.strip():
            return raw
    return None


def _normalize_ldap_username(raw_username: str) -> str:
    """Normalize LDAP username via NFKC + strip + casefold, rejecting surrogates and controls."""
    for ch in raw_username:
        code_pt = ord(ch)
        if _SURROGATE_MIN <= code_pt <= _SURROGATE_MAX:
            raise ProblemException(
                code="INVALID_UTF8_SURROGATE",
                status=400,
                title="Invalid Username Encoding",
                detail="Username contains forbidden UTF-16 lone surrogate character.",
            )
        if (
            code_pt == 0
            or code_pt < _ASCII_CTRL_MAX
            or code_pt == _ASCII_DEL_ORD
            or unicodedata.category(ch) == "Cc"
        ):
            raise ProblemException(
                code="VALIDATION_ERROR",
                status=400,
                title="Invalid Username",
                detail="Username contains forbidden control characters.",
            )

    normalized = unicodedata.normalize("NFKC", raw_username).strip().casefold()
    if not normalized:
        _raise_invalid_credentials()

    for ch in normalized:
        code_pt = ord(ch)
        if (
            code_pt == 0
            or code_pt < _ASCII_CTRL_MAX
            or code_pt == _ASCII_DEL_ORD
            or unicodedata.category(ch) == "Cc"
        ):
            raise ProblemException(
                code="VALIDATION_ERROR",
                status=400,
                title="Invalid Username",
                detail="Username contains forbidden control characters.",
            )
    return normalized


def _raise_rate_limit_unavailable() -> NoReturn:
    """Raise 503 RATE_LIMIT_UNAVAILABLE when the rate-limit backend is missing or fails."""
    raise ProblemException(
        code="RATE_LIMIT_UNAVAILABLE",
        status=503,
        title="Rate Limiter Unavailable",
        detail="Rate limiting backend is temporarily unavailable",
    )


async def _enforce_ldap_rate_limit(
    rate_limiter: RateLimiter,
    policy: RateLimitPolicy,
    *parts: str,
    session_hmac_key: bytes | None,
) -> None:
    """Atomically hit an LDAP rate-limit bucket, failing closed (503/429)."""
    try:
        bucket_key = make_key(policy, *parts, session_hmac_key=session_hmac_key)
        decision = await rate_limiter.hit(policy, bucket_key)
    except Exception as exc:
        logger.warning(
            "LDAP rate limit backend failure for %s; failing closed: %s",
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
        retry_s = decision.retry_after_seconds
        raise ProblemException(
            code="RATE_LIMITED",
            status=429,
            title="Too Many Requests",
            detail=f"Rate limit exceeded. Retry after {retry_s} seconds.",
            headers={"Retry-After": str(retry_s)},
            retry_after_seconds=retry_s,
        )


async def _handle_ldap_login(
    slug: str,
    payload: LdapLoginRequest,
    request: Request,
    session: AsyncSession,
    service: LdapAuthService,
) -> Response:
    """Handle LDAP authentication with fail-closed rate limiting and timing equalization."""
    rate_limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
    if rate_limiter is None:
        logger.warning("Rate limiter is not configured on app.state; failing closed for LDAP login")
        _raise_rate_limit_unavailable()

    client_ip = resolve_client_ip(
        request.scope,
        trusted_proxies=_resolve_trusted_proxies_setting(request),
    )

    key_mat = getattr(request.app.state, "key_material", None)
    session_hmac_key: bytes | None = key_mat.session_hmac_key if key_mat else None

    await _enforce_ldap_rate_limit(
        rate_limiter, AUTH_LOGIN_IP, client_ip, session_hmac_key=session_hmac_key
    )

    norm_username = _normalize_ldap_username(payload.username)
    clean_username = payload.username.strip()

    await _enforce_ldap_rate_limit(
        rate_limiter,
        AUTH_LOGIN_ACCOUNT,
        slug,
        norm_username,
        session_hmac_key=session_hmac_key,
    )

    async with timing_floor(floor_ms=120.0):
        # Reject empty password prior to network I/O
        if not payload.password or not payload.password.strip():
            _raise_invalid_credentials()

        # Query card
        stmt = select(AuthProviderCard).where(AuthProviderCard.slug == slug)
        res = await session.execute(stmt)
        card = res.scalars().first()

        if card is None or not card.is_enabled or card.provider_kind != "LDAP":
            logger.debug("Card '%s' not found, disabled, or not LDAP", sanitize_log_arg(slug))
            _raise_invalid_credentials()

        try:
            assertion, resolved = await service.authenticate(
                session=session,
                card=card,
                username=clean_username,
                password=payload.password,
                request=request,
            )
        except (LdapError, OSError, TimeoutError, ValueError):
            logger.debug(
                "LDAP authentication failed for card '%s'", sanitize_log_arg(slug), exc_info=True
            )
            _raise_invalid_credentials()

        response_data: dict[str, Any] = {
            "status": "authenticated",
            "card_id": str(assertion.card_id),
            "subject": assertion.subject,
            "email": assertion.email,
            "display_name": assertion.display_name,
            "groups": list(assertion.groups),
        }

        session_service = getattr(request.app.state, "session_service", None)
        issued_session = None

        if resolved is not None:
            bind_request_log_user(
                request,
                format_log_actor(resolved.principal_id, mfa_pending=resolved.mfa_pending),
            )
            response_data["principal_id"] = str(resolved.principal_id)
            response_data["workspace_id"] = str(resolved.workspace_id)
            response_data["aal_level"] = resolved.aal_level

            if session_service is not None:
                existing_cookie = extract_session_cookie(
                    request.headers.get("cookie"), request=request
                )
                issued_session = await session_service.create_after_login(
                    session,
                    principal_id=resolved.principal_id,
                    workspace_id=resolved.workspace_id,
                    auth_card_id=card.id,
                    aal_level=resolved.aal_level,
                    mfa_pending=resolved.mfa_pending,
                    existing_cookie=existing_cookie,
                    remember_me=payload.remember_me,
                )
                await session.commit()
                response_data["session_id"] = str(issued_session.session_id)
                response_data["csrf_token"] = issued_session.csrf_token

        response = JSONResponse(status_code=200, content=response_data)
        if issued_session is not None:
            attach_session_and_csrf_cookies(
                response,
                request,
                issued_session,
                issued_session.csrf_token,
                persistent=issued_session.is_persistent,
            )
        return response


@router.post("/auth/ldap/{slug}/login", summary="Login with LDAP credentials")
async def ldap_login(
    slug: str,
    payload: LdapLoginRequest,
    request: Request,
    session: AuthSession,
    service: LdapServiceDep,
) -> Response:
    """Authenticate with LDAP credentials via /auth/ldap/{slug}/login."""
    return await _handle_ldap_login(slug, payload, request, session, service)


@router.post("/auth/cards/{slug}/ldap-login", summary="Login with LDAP card alias")
async def ldap_card_login_alias(
    slug: str,
    payload: LdapLoginRequest,
    request: Request,
    session: AuthSession,
    service: LdapServiceDep,
) -> Response:
    """Authenticate with LDAP credentials via alias /auth/cards/{slug}/ldap-login."""
    return await _handle_ldap_login(slug, payload, request, session, service)


@router.post("/admin/auth-cards/{card_id}/ldap-test", summary="Test LDAP card connection")
async def ldap_test_connection(  # noqa: C901, PLR0912, PLR0915
    card_id: uuid.UUID,
    request: Request,
    principal: Annotated[PrincipalContext, Depends(require_server_admin_aal2)],
) -> JSONResponse:
    """Test LDAP/StartTLS handshake, CA trust, SPKI pinning, and optional service bind."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "No session_factory configured on application state"
        raise RuntimeError(msg)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    async with timing_floor(floor_ms=25.0):
        async with session_factory.session(rls_ctx) as session:
            card = await admin_get(session, card_id)

        if card is None or card.provider_kind != "LDAP":
            raise ProblemException(
                code="CARD_NOT_FOUND",
                status=404,
                title="Card Not Found",
                detail="Authentication provider card not found",
            )

        config = LdapCardConfig(**card.public_config)
        unix_socket_path = getattr(request.app.state, "ldap_unix_socket_path", None)
        client = LdapTlsHardClient(config, unix_socket_path=unix_socket_path)

        start_time = time.perf_counter()
        try:
            await client.connect()
            # Test service bind if configured
            if config.service_bind_dn:
                kek_provider: KekProvider | None = getattr(request.app.state, "kek_provider", None)
                if (
                    card.encrypted_secret_blob is not None
                    and card.wrapped_dek is not None
                    and kek_provider is not None
                ):
                    sealed = SealedSecret(
                        encrypted_secret_blob=card.encrypted_secret_blob,
                        wrapped_dek=card.wrapped_dek,
                        dek_kid=card.dek_kid,
                    )
                    secret_buf = open_card_secret(card.id, "LDAP", sealed, kek_provider)
                    try:
                        secret_data = json.loads(secret_buf.decode("utf-8"))
                        pwd_str = str(secret_data.get("bind_dn_password", ""))
                        await client.bind(config.service_bind_dn, pwd_str.encode("utf-8"))
                    finally:
                        for i in range(len(secret_buf)):
                            secret_buf[i] = 0

            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            return JSONResponse(
                status_code=200,
                content={
                    "success": True,
                    "transport_mode": config.transport_mode,
                    "spki_sha256": client.verified_spki_sha256,
                    "latency_ms": round(elapsed_ms, 2),
                },
            )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            logger.debug(
                "LDAP test connection failed for card '%s': %s",
                sanitize_log_arg(card_id),
                type(exc).__name__,
                exc_info=True,
            )
            err_str = str(exc)
            if "SPKI_PIN_MISMATCH" in err_str:
                err_code = "SPKI_PIN_MISMATCH"
                err_message = "Server public key does not match configured SPKI pins"
            elif isinstance(exc, LdapTlsError):
                err_code = "TLS_HANDSHAKE_FAILED"
                err_message = "TLS handshake or certificate verification failed"
            elif isinstance(exc, LdapBindError):
                err_code = "BIND_FAILED"
                err_message = "Service bind failed with provided credentials"
            elif isinstance(exc, TimeoutError):
                err_code = "TIMEOUT"
                err_message = "Connection or operation timed out"
            else:
                err_code = "CONNECTION_FAILED"
                err_message = "Connection to LDAP server failed"

            return JSONResponse(
                status_code=200,
                content={
                    "success": False,
                    "error_code": err_code,
                    "message": err_message,
                    "latency_ms": round(elapsed_ms, 2),
                },
            )
        finally:
            await client.unbind()
