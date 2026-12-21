# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""WebAuthn and Passkeys endpoints for registration, assertion, and credentials (KB-P2-05b)."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal, cast

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.requests import Request  # noqa: TC002  # Required at runtime for FastAPI dependency analysis
from starlette.responses import JSONResponse
from webauthn.helpers import bytes_to_base64url
from webauthn.helpers.structs import UserVerificationRequirement

from database.session import RLSContext
from kanban.api.deps import PrincipalContext, get_principal  # Required at runtime
from kanban.api.problems import ProblemException
from kanban.api.request_id import format_log_actor, set_log_user
from kanban.api.v1.auth_mfa import _get_auth_pepper
from kanban.auth.mfa.policy import require_aal2
from kanban.auth.mfa.recovery import RecoveryCodeService
from kanban.auth.mfa.webauthn import WebauthnCloneDetectedError, WebauthnService
from kanban.auth.origin_policy import (
    derive_rp_id_for_origin,
    resolve_request_candidate_origin,
    resolve_webauthn_origin_and_rp_id,
)
from kanban.auth.sessions.cookies import (
    attach_session_and_csrf_cookies,
    extract_session_cookie,
)
from kanban.security.client_ip import resolve_client_ip
from kanban.security.ratelimit import AUTH_LOGIN_ACCOUNT, AUTH_LOGIN_IP, AUTH_MFA_VERIFY
from kanban.security.ratelimit.base import RateLimitPolicy, make_key
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.settings import Settings

if TYPE_CHECKING:
    from collections.abc import Mapping

    from sqlalchemy.engine import RowMapping
    from sqlalchemy.ext.asyncio import AsyncSession

    from database.session import RLSSessionFactory
    from kanban.auth.sessions.service import IssuedSession, SessionService
    from kanban.security.keys import KeyMaterial
    from kanban.security.ratelimit.base import RateLimiter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/webauthn", tags=["auth", "webauthn"])

AAL2_ELEVATED_LEVEL: Final[int] = 2
AAL2_MAX_AGE_SECONDS: Final[int] = 900
MAX_NICKNAME_LENGTH: Final[int] = 64


class WebauthnRegisterOptionsRequest(BaseModel):
    """Payload for requesting WebAuthn registration options."""

    authenticator_attachment: Literal["platform", "cross-platform"] | None = Field(
        default=None,
        description="Optional attachment modality hint ('platform' or 'cross-platform')",
    )


class WebauthnRegisterVerifyRequest(BaseModel):
    """Payload for verifying WebAuthn registration."""

    nickname: str | None = Field(
        default=None, max_length=64, description="Optional friendly nickname"
    )
    credential: dict[str, Any] = Field(description="PublicKeyCredential creation response")


class WebauthnRenameRequest(BaseModel):
    """Payload for renaming a WebAuthn passkey credential."""

    nickname: str = Field(min_length=1, max_length=64, description="Friendly nickname")


class WebauthnAuthenticateVerifyRequest(BaseModel):
    """Payload for verifying WebAuthn authentication/assertion."""

    credential: dict[str, Any] = Field(description="PublicKeyCredential assertion response")


def _get_webauthn_service(request: Request) -> WebauthnService:
    """Resolve or construct WebauthnService from app state."""
    service: WebauthnService | None = getattr(request.app.state, "webauthn_service", None)
    if service is not None:
        return service

    settings: Settings | None = getattr(request.app.state, "settings", None)
    if settings is None:
        settings = Settings()

    # CASCADING CONTRACT [URI-04]: WebAuthn rp_id must stay stable to preserve passkeys.
    service = WebauthnService(
        rp_id=settings.effective_rp_id,
        rp_name=settings.webauthn_rp_name,
        expected_origin=settings.effective_origin,
        primary_rp_id=settings.effective_rp_id,
    )
    request.app.state.webauthn_service = service
    return service


async def _resolve_request_webauthn_service(
    request: Request,
    session: AsyncSession | None,
    *,
    enforce_origin: bool = True,
    actor_principal_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
) -> WebauthnService:
    """Resolve a per-request WebauthnService without caching origin state on app.state.

    Honors pre-injected ``request.app.state.webauthn_service`` mocks if explicitly
    configured by existing unit tests; otherwise derives ``(expected_origin, rp_id)``
    dynamically per request via the whitelisted multi-origin security policy.
    """
    settings: Settings | None = getattr(request.app.state, "settings", None)
    if settings is None:
        settings = Settings()

    injected: WebauthnService | None = getattr(request.app.state, "webauthn_service", None)
    if injected is not None:
        return injected

    if enforce_origin:
        resolved_origin, resolved_rp_id, _ = await resolve_webauthn_origin_and_rp_id(
            request,
            settings,
            session,
            check_browser_origin_header=True,
            actor_principal_id=actor_principal_id,
            workspace_id=workspace_id,
        )
    else:
        try:
            resolved_origin, resolved_rp_id, _ = await resolve_webauthn_origin_and_rp_id(
                request,
                settings,
                session,
                check_browser_origin_header=False,
                actor_principal_id=actor_principal_id,
                workspace_id=workspace_id,
            )
        except ProblemException:
            try:
                cand_origin = resolve_request_candidate_origin(request, settings)
                resolved_origin = cand_origin
                resolved_rp_id = derive_rp_id_for_origin(cand_origin, settings)
            except (ProblemException, ValueError):
                resolved_origin = settings.effective_origin
                resolved_rp_id = settings.effective_rp_id

    return WebauthnService(
        rp_id=resolved_rp_id,
        rp_name=settings.webauthn_rp_name,
        expected_origin=resolved_origin,
        primary_rp_id=settings.effective_rp_id,
    )


def _get_rate_limiter(request: Request) -> RateLimiter:
    """Resolve or construct rate limiter instance."""
    limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
    if limiter is not None:
        return limiter

    engine = getattr(request.app.state, "engine", None)
    if engine is None and hasattr(request.app.state, "session_factory"):
        engine = request.app.state.session_factory.engine
    built = build_rate_limiter(engine=engine)
    request.app.state.rate_limiter = built
    return built


def _get_session_hmac_key(request: Request) -> bytes:
    """Resolve session HMAC key from session_service or key_material."""
    session_service: SessionService | None = getattr(request.app.state, "session_service", None)
    if session_service is not None:
        return session_service.session_hmac_key
    key_material: KeyMaterial | None = getattr(request.app.state, "key_material", None)
    if key_material is not None:
        return key_material.session_hmac_key
    return b"\x00" * 32


async def _enforce_rate_limit(
    request: Request,
    policy: RateLimitPolicy,
    identifier: str,
) -> bytes:
    """Hit sliding-window rate limiter and raise 429 ProblemException if exceeded."""
    limiter = _get_rate_limiter(request)
    limit_key = make_key(
        policy,
        identifier,
        session_hmac_key=_get_session_hmac_key(request),
    )
    decision = await limiter.hit(policy, limit_key)
    if not decision.allowed:
        raise ProblemException(
            code="RATE_LIMITED",
            status=429,
            title="Rate Limit Exceeded",
            detail=f"Rate limit exceeded for policy '{policy.name}'",
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )
    return limit_key


def _build_elevated_response(
    elevated: IssuedSession | None,
    session_id: uuid.UUID | None,
    extra_data: dict[str, Any] | None = None,
    request: Request | None = None,
) -> JSONResponse:
    """Build response with rotated credentials and set-cookie headers."""
    response_data: dict[str, Any] = {
        "verified": True,
        "aal_level": AAL2_ELEVATED_LEVEL,
        "session_id": str(elevated.session_id) if elevated else str(session_id),
        "csrf_token": elevated.csrf_token if elevated else "",
    }
    if extra_data:
        response_data.update(extra_data)

    response = JSONResponse(content=response_data)
    if elevated is not None:
        attach_session_and_csrf_cookies(
            response,
            request,
            elevated,
            elevated.csrf_token,
            persistent=elevated.is_persistent,
        )
        if elevated.aal2_expires_at is not None:
            response.headers["X-KB-AAL2-Expires-At"] = elevated.aal2_expires_at.isoformat()
    return response


def _compute_registration_step_up_methods(
    status_row: RowMapping | Mapping[str, Any] | None,
) -> tuple[bool, int, list[str], str]:
    """Compute global MFA presence and per-domain step-up options from mfa_status row."""
    has_totp = bool(status_row["has_active_totp"]) if status_row else False
    global_webauthn_count = int(status_row["webauthn_credential_count"]) if status_row else 0
    domain_webauthn_count = int(status_row["domain_webauthn_credential_count"]) if status_row else 0
    unused_recovery = int(status_row["unused_recovery_codes"]) if status_row else 0

    methods: list[str] = []
    if domain_webauthn_count > 0:
        methods.append("webauthn")
    if has_totp:
        methods.append("totp")
    if unused_recovery > 0:
        methods.append("recovery")

    if domain_webauthn_count > 0:
        preferred = "webauthn"
    elif has_totp:
        preferred = "totp"
    elif unused_recovery > 0:
        preferred = "recovery"
    else:
        preferred = "totp"
    return has_totp, global_webauthn_count, methods, preferred


async def _assert_can_register(
    session: AsyncSession,
    principal: PrincipalContext,
    *,
    rp_id: str | None = None,
    primary_rp_id: str | None = None,
) -> bool:
    """Verify principal has AAL2 or is eligible for first-factor enrollment.

    Security invariant: first-factor AAL1 enrollment is permitted ONLY when the
    principal has zero MFA factors GLOBALLY across all domains (preventing AAL1
    cross-domain passkey self-enrollment hijack). Prompted step-up ``methods``
    and ``preferred_method`` use the per-domain passkey count so Domain B never
    prompts a non-functional Domain A passkey.
    """
    status_res = await session.execute(
        text("SELECT * FROM kb_auth.mfa_status(:p_id, :rp_id, :primary_rp_id)"),
        {
            "p_id": principal.principal_id,
            "rp_id": rp_id,
            "primary_rp_id": primary_rp_id,
        },
    )
    has_totp, global_webauthn_count, methods, preferred = _compute_registration_step_up_methods(
        status_res.mappings().first()
    )

    if not has_totp and global_webauthn_count == 0:
        return True

    if principal.aal_level < AAL2_ELEVATED_LEVEL:
        raise ProblemException(
            code="AAL2_REQUIRED",
            status=403,
            title="AAL2 Required",
            detail="Registering additional factors requires an active AAL2 session.",
            methods=methods,
            preferred_method=preferred,
        )

    verified_at = principal.aal2_verified_at
    if verified_at is None:
        raise ProblemException(
            code="AAL2_STALE",
            status=403,
            title="AAL2 Session Stale",
            detail=(
                "AAL2 verification timestamp is missing or stale. "
                "Your 15-minute Admin 2FA security window "
                "(Authenticator Assurance Level 2) requires re-verification "
                "with your Passkey or Authenticator app (TOTP) to continue."
            ),
            methods=methods,
            preferred_method=preferred,
        )

    now = datetime.now(UTC)
    if verified_at.tzinfo is None:
        verified_at = verified_at.replace(tzinfo=UTC)
    age = (now - verified_at).total_seconds()
    if age > AAL2_MAX_AGE_SECONDS:
        detail_msg = (
            f"AAL2 verification is stale ({int(age)}s > {AAL2_MAX_AGE_SECONDS}s). "
            "Your 15-minute Admin 2FA security window "
            "(Authenticator Assurance Level 2) has expired; please re-verify "
            "with your Passkey or Authenticator app (TOTP) to continue."
        )
        raise ProblemException(
            code="AAL2_STALE",
            status=403,
            title="AAL2 Session Stale",
            detail=detail_msg,
            methods=methods,
            preferred_method=preferred,
        )

    return False


async def _is_admin_principal(
    session: AsyncSession,
    principal: PrincipalContext,
) -> bool:
    """Return True if principal holds SERVER_ADMIN, WORKSPACE_ADMIN, or PROJECT_ADMIN.

    Fails closed (returns True) on lookup errors so UV enforcement cannot be bypassed.
    """
    if bool(getattr(principal, "is_server_admin", False)):
        return True

    try:
        async with session.begin_nested():
            admin_res = await session.execute(
                text(
                    "SELECT 1 "
                    "WHERE app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) "
                    "   OR EXISTS ( "
                    "       SELECT 1 FROM role_bindings "
                    "       WHERE ( "
                    "           principal_id = :p_id "
                    "           OR principal_id = ANY(app_effective_principal_set()) "
                    "       ) "
                    "       AND role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN') "
                    "   ) "
                    "LIMIT 1"
                ),
                {"p_id": principal.principal_id},
            )
            return admin_res.scalar_one_or_none() is not None
    except Exception:
        logger.warning(
            "Admin role lookup failed during WebAuthn UV policy check; failing closed",
            exc_info=True,
        )
        return True


async def _resolve_uv_policy(
    session: AsyncSession,
    principal: PrincipalContext,
    request: Request,
) -> tuple[UserVerificationRequirement, bool]:
    """Resolve WebAuthn user-verification requirement and enforcement flag."""
    settings: Settings | None = getattr(request.app.state, "settings", None)
    if settings is None:
        settings = Settings()

    allow_non_admin_up_only = bool(getattr(settings, "webauthn_allow_non_admin_up_only", True))
    if not allow_non_admin_up_only:
        return UserVerificationRequirement.REQUIRED, True

    if await _is_admin_principal(session, principal):
        return UserVerificationRequirement.REQUIRED, True

    return UserVerificationRequirement.PREFERRED, False


async def _parse_credential_payload(
    request: Request,
) -> tuple[str | None, dict[str, Any]]:
    """Parse and validate incoming verify request JSON body."""
    nickname, credential_payload, _ = await _parse_credential_body(request)
    return nickname, credential_payload


async def _parse_credential_body(
    request: Request,
) -> tuple[str | None, dict[str, Any], bool]:
    """Parse and validate incoming verify request JSON body including remember_me."""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        raise ProblemException(
            code="VALIDATION_ERROR",
            status=422,
            title="Validation Error",
            detail="Malformed JSON body.",
        ) from None

    if not isinstance(body, dict):
        raise ProblemException(
            code="VALIDATION_ERROR",
            status=422,
            title="Validation Error",
            detail="Request body must be a JSON object.",
        )

    nickname = body.get("nickname")
    if nickname is not None and (
        not isinstance(nickname, str) or len(nickname) > MAX_NICKNAME_LENGTH
    ):
        raise ProblemException(
            code="VALIDATION_ERROR",
            status=422,
            title="Validation Error",
            detail="Credential nickname must not exceed 64 characters.",
        )

    raw_remember = body.get("remember_me", True)
    if not isinstance(raw_remember, bool):
        raise ProblemException(
            code="VALIDATION_ERROR",
            status=422,
            title="Validation Error",
            detail="remember_me must be a boolean.",
        )

    credential_payload = body.get("credential", body)
    if not isinstance(credential_payload, dict):
        raise ProblemException(
            code="VALIDATION_ERROR",
            status=422,
            title="Validation Error",
            detail="Credential payload must be a JSON object.",
        )

    return nickname, credential_payload, raw_remember


# --- Registration Options ---


@router.post("/register/options")
@router.post("/registration/options", include_in_schema=False)
async def register_options(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    body: WebauthnRegisterOptionsRequest | None = None,
) -> JSONResponse:
    """Generate WebAuthn registration options. Requires AAL2 or first enrollment on mfa_pending."""
    if principal.session_id is None:
        raise ProblemException(
            code="UNAUTHENTICATED",
            status=401,
            title="Unauthorized",
            detail="Session id is required for WebAuthn challenge binding.",
        )

    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    async with session_factory.session(rls_ctx) as session:
        service = await _resolve_request_webauthn_service(
            request,
            session,
            actor_principal_id=principal.principal_id,
            workspace_id=principal.workspace_id,
        )
        await _assert_can_register(
            session,
            principal,
            rp_id=service.rp_id,
            primary_rp_id=service.primary_rp_id,
        )

        # Lookup username and display_name
        username: str | None = None
        display_name: str | None = None
        try:
            async with session.begin_nested():
                user_res = await session.execute(
                    text("SELECT username FROM local_admin_credentials WHERE principal_id = :p_id"),
                    {"p_id": principal.principal_id},
                )
                username = user_res.scalar_one_or_none()
        except Exception:  # noqa: BLE001
            username = None

        name_res = await session.execute(
            text("SELECT display_name FROM principals WHERE id = :p_id"),
            {"p_id": principal.principal_id},
        )
        display_name = name_res.scalar_one_or_none()
        if not username:
            username = display_name or str(principal.principal_id)

        attachment_hint = body.authenticator_attachment if body else None
        uv_req, _ = await _resolve_uv_policy(session, principal, request)

        options = await service.registration_options(
            session,
            session_id=principal.session_id,
            principal_id=principal.principal_id,
            username=username,
            display_name=display_name,
            authenticator_attachment=attachment_hint,
            user_verification=uv_req,
        )

    return JSONResponse(content=options)


register_options.allow_mfa_pending = True  # type: ignore[attr-defined]


# --- Registration Verify ---


@router.post("/register/verify")
@router.post("/registration/verify", include_in_schema=False)
async def register_verify(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> JSONResponse:
    """Verify WebAuthn registration and persist credential. Elevates to AAL2 on first enrollment."""
    if principal.session_id is None:
        raise ProblemException(
            code="UNAUTHENTICATED",
            status=401,
            title="Unauthorized",
            detail="Session id is required for WebAuthn challenge binding.",
        )

    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    session_service: SessionService | None = getattr(request.app.state, "session_service", None)
    if session_service is None:
        msg = "Session service is not configured on app.state.session_service"
        raise RuntimeError(msg)

    limiter = _get_rate_limiter(request)
    limit_key = make_key(
        AUTH_MFA_VERIFY,
        str(principal.principal_id),
        session_hmac_key=session_service.session_hmac_key,
    )
    decision = await limiter.hit(AUTH_MFA_VERIFY, limit_key)
    if not decision.allowed:
        raise ProblemException(
            code="RATE_LIMITED",
            status=429,
            title="Rate Limit Exceeded",
            detail="Rate limit exceeded for policy 'auth_mfa_verify'",
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    nickname, credential_payload = await _parse_credential_payload(request)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    async with session_factory.session(rls_ctx) as session:
        service = await _resolve_request_webauthn_service(
            request,
            session,
            actor_principal_id=principal.principal_id,
            workspace_id=principal.workspace_id,
        )
        # Serialize first-enrollment check and recovery-code generation per principal.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"webauthn_first_enroll:{principal.principal_id}"},
        )
        is_first_enrollment = await _assert_can_register(
            session,
            principal,
            rp_id=service.rp_id,
            primary_rp_id=service.primary_rp_id,
        )
        _, require_uv = await _resolve_uv_policy(session, principal, request)

        cred_record = await service.verify_registration(
            session,
            session_id=principal.session_id,
            principal_id=principal.principal_id,
            credential_payload=credential_payload,
            nickname=nickname,
            workspace_id=principal.workspace_id,
            require_user_verification=require_uv,
        )

        if is_first_enrollment:
            status_res = await session.execute(
                text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
                {"p_id": principal.principal_id},
            )
            status_row = status_res.mappings().first()
            unused_recovery = int(status_row["unused_recovery_codes"]) if status_row else 0
            recovery_codes: list[str] | None = None
            if unused_recovery == 0:
                pepper = _get_auth_pepper(request)
                recovery_service = RecoveryCodeService(pepper)
                recovery_codes = await recovery_service.regenerate_codes(
                    session, principal.principal_id
                )

            elevated = await session_service.elevate_aal(
                session,
                old_session_id=principal.session_id,
                new_aal=AAL2_ELEVATED_LEVEL,
            )
            extra_data: dict[str, Any] = {
                "credential_id": str(cred_record.id),
                "nickname": cred_record.nickname,
            }
            if recovery_codes is not None:
                extra_data["recovery_codes"] = recovery_codes
            return _build_elevated_response(
                elevated,
                principal.session_id,
                extra_data=extra_data,
                request=request,
            )

    return JSONResponse(
        content={
            "verified": True,
            "credential_id": str(cred_record.id),
            "nickname": cred_record.nickname,
        }
    )


register_verify.allow_mfa_pending = True  # type: ignore[attr-defined]


# --- Authentication / Assertion Options ---


@router.post("/authenticate/options")
@router.post("/assert/options", include_in_schema=False)
@router.post("/assertion/options", include_in_schema=False)
async def authenticate_options(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> JSONResponse:
    """Generate WebAuthn authentication/assertion options for AAL2 elevation."""
    if principal.session_id is None:
        raise ProblemException(
            code="UNAUTHENTICATED",
            status=401,
            title="Unauthorized",
            detail="Session id is required for WebAuthn challenge binding.",
        )

    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    async with session_factory.session(rls_ctx) as session:
        service = await _resolve_request_webauthn_service(
            request,
            session,
            actor_principal_id=principal.principal_id,
            workspace_id=principal.workspace_id,
        )
        uv_req, _ = await _resolve_uv_policy(session, principal, request)
        options = await service.authentication_options(
            session,
            session_id=principal.session_id,
            principal_id=principal.principal_id,
            user_verification=uv_req,
        )

    return JSONResponse(content=options)


authenticate_options.allow_mfa_pending = True  # type: ignore[attr-defined]


# --- Authentication / Assertion Verify ---


@router.post("/authenticate/verify")
@router.post("/assert/verify", include_in_schema=False)
@router.post("/assertion/verify", include_in_schema=False)
async def authenticate_verify(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> JSONResponse:
    """Verify WebAuthn authentication response and elevate session to AAL2."""
    if principal.session_id is None:
        raise ProblemException(
            code="UNAUTHENTICATED",
            status=401,
            title="Unauthorized",
            detail="Session id is required for WebAuthn challenge binding.",
        )

    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    session_service: SessionService | None = getattr(request.app.state, "session_service", None)
    if session_service is None:
        msg = "Session service is not configured on app.state.session_service"
        raise RuntimeError(msg)

    limiter = _get_rate_limiter(request)
    limit_key = make_key(
        AUTH_MFA_VERIFY,
        str(principal.principal_id),
        session_hmac_key=session_service.session_hmac_key,
    )
    decision = await limiter.hit(AUTH_MFA_VERIFY, limit_key)
    if not decision.allowed:
        raise ProblemException(
            code="RATE_LIMITED",
            status=429,
            title="Rate Limit Exceeded",
            detail="Rate limit exceeded for policy 'auth_mfa_verify'",
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    _, credential_payload = await _parse_credential_payload(request)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    clone_detected = False
    cred_id_str: str | None = None
    elevated: IssuedSession | None = None
    async with session_factory.session(rls_ctx) as session:
        service = await _resolve_request_webauthn_service(
            request,
            session,
            actor_principal_id=principal.principal_id,
            workspace_id=principal.workspace_id,
        )
        try:
            _, require_uv = await _resolve_uv_policy(session, principal, request)
            cred_record, _ = await service.verify_authentication(
                session,
                session_id=principal.session_id,
                principal_id=principal.principal_id,
                credential_payload=credential_payload,
                workspace_id=principal.workspace_id,
                require_user_verification=require_uv,
            )
            cred_id_str = str(cred_record.id)
            elevated = await session_service.elevate_aal(
                session,
                old_session_id=principal.session_id,
                new_aal=AAL2_ELEVATED_LEVEL,
            )
        except WebauthnCloneDetectedError:
            clone_detected = True

    if clone_detected:
        raise ProblemException(
            code="MFA_INVALID",
            status=401,
            title="MFA Invalid",
            detail="WebAuthn verification failed.",
        )

    return _build_elevated_response(
        elevated,
        principal.session_id,
        extra_data={"credential_id": cred_id_str} if cred_id_str else None,
        request=request,
    )


authenticate_verify.allow_mfa_pending = True  # type: ignore[attr-defined]


# --- Discoverable 1st-Factor Passkey Login ---


@router.post("/login/options")
async def login_options(request: Request) -> JSONResponse:
    """Generate unauthenticated discoverable Passkey authentication options."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    client_ip = resolve_client_ip(request.scope)
    await _enforce_rate_limit(request, AUTH_LOGIN_IP, client_ip)

    anon_ctx = RLSContext(
        principal_id=uuid.UUID(int=0),
        workspace_id=uuid.UUID(int=0),
        token_scopes=("auth",),
        aal_level=1,
    )

    async with session_factory.session(anon_ctx) as session:
        service = await _resolve_request_webauthn_service(
            request,
            session,
        )
        options = await service.login_options(session)

    return JSONResponse(content=options)


@router.post("/login/verify")
async def login_verify(request: Request) -> JSONResponse:
    """Verify unauthenticated discoverable Passkey assertion and establish full AAL2 session."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    session_service: SessionService | None = getattr(request.app.state, "session_service", None)
    if session_service is None:
        msg = "Session service is not configured on app.state.session_service"
        raise RuntimeError(msg)

    client_ip = resolve_client_ip(request.scope)
    await _enforce_rate_limit(request, AUTH_LOGIN_IP, client_ip)

    _, credential_payload, remember_me = await _parse_credential_body(request)
    existing_cookie = extract_session_cookie(request.headers.get("cookie"), request=request)
    limiter = _get_rate_limiter(request)

    account_limit_key: bytes | None = None

    async def _check_account_limit(principal_id: uuid.UUID) -> None:
        nonlocal account_limit_key
        account_limit_key = await _enforce_rate_limit(
            request, AUTH_LOGIN_ACCOUNT, str(principal_id)
        )

    anon_ctx = RLSContext(
        principal_id=uuid.UUID(int=0),
        workspace_id=uuid.UUID(int=0),
        token_scopes=("auth",),
        aal_level=1,
    )

    clone_detected = False
    cred_id_str: str | None = None
    issued: IssuedSession | None = None

    async with session_factory.session(anon_ctx) as challenge_session:
        service = await _resolve_request_webauthn_service(
            request,
            challenge_session,
        )
        consumed_challenge_bytes = await service.consume_login_challenge(
            challenge_session,
            credential_payload=credential_payload,
        )

    async with session_factory.session(anon_ctx) as session:
        try:
            cred_record, workspace_id = await service.verify_login(
                session,
                credential_payload=credential_payload,
                consumed_challenge_bytes=consumed_challenge_bytes,
                on_principal_resolved=_check_account_limit,
            )
            cred_id_str = str(cred_record.id)
            if account_limit_key is not None:
                await limiter.reset(AUTH_LOGIN_ACCOUNT, account_limit_key)
            issued = await session_service.create_after_login(
                session,
                principal_id=cred_record.principal_id,
                workspace_id=workspace_id,
                auth_card_id=None,
                aal_level=AAL2_ELEVATED_LEVEL,
                mfa_pending=False,
                existing_cookie=existing_cookie,
                remember_me=remember_me,
            )
            set_log_user(format_log_actor(cred_record.principal_id, mfa_pending=False))
        except WebauthnCloneDetectedError:
            clone_detected = True

    if clone_detected:
        raise ProblemException(
            code="MFA_INVALID",
            status=401,
            title="MFA Invalid",
            detail="WebAuthn verification failed.",
        )

    return _build_elevated_response(
        issued,
        issued.session_id if issued is not None else None,
        extra_data={
            "authenticated": True,
            "status": "authenticated",
            "mfa_pending": False,
            **({"credential_id": cred_id_str} if cred_id_str else {}),
        },
        request=request,
    )


# --- Credential Management ---


@router.get("/credentials")
async def list_credentials(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> JSONResponse:
    """List registered WebAuthn credentials for authenticated principal."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    async with session_factory.session(rls_ctx) as session:
        service = await _resolve_request_webauthn_service(
            request,
            session,
            enforce_origin=False,
            actor_principal_id=principal.principal_id,
            workspace_id=principal.workspace_id,
        )
        records = await service.list_credentials(session, principal.principal_id)

    return JSONResponse(
        content=[
            {
                "id": str(r.id),
                "credential_id": bytes_to_base64url(bytes(r.credential_id)),
                "nickname": r.nickname,
                "rp_id": r.effective_rp_id(service.primary_rp_id),
                "current_rp_id": service.rp_id,
                "matches_current_domain": (
                    r.effective_rp_id(service.primary_rp_id) == service.rp_id
                ),
                "sign_count": r.sign_count,
                "aaguid": str(r.aaguid) if r.aaguid else None,
                "transports": r.transports,
                "suspect_clone_at": (
                    r.suspect_clone_at.isoformat() if r.suspect_clone_at else None
                ),
                "created_at": r.created_at.isoformat(),
                "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None,
            }
            for r in records
        ]
    )


@router.patch("/credentials/{credential_id}")
async def rename_credential(
    credential_id: uuid.UUID,
    body: WebauthnRenameRequest,
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> JSONResponse:
    """Rename a registered WebAuthn passkey credential."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    async with session_factory.session(rls_ctx) as session:
        service = await _resolve_request_webauthn_service(
            request,
            session,
            enforce_origin=False,
            actor_principal_id=principal.principal_id,
            workspace_id=principal.workspace_id,
        )
        res = await session.execute(
            text("SELECT kb_auth.webauthn_credential_update_nickname(:cred_id, :p_id, :nickname)"),
            {
                "cred_id": credential_id,
                "p_id": principal.principal_id,
                "nickname": body.nickname.strip(),
            },
        )
        updated = bool(res.scalar_one())
        if not updated:
            raise ProblemException(
                code="NOT_FOUND",
                status=404,
                title="Credential Not Found",
                detail="WebAuthn credential was not found or not owned by principal.",
            )

        records = await service.list_credentials(session, principal.principal_id)
        matched = next((r for r in records if r.id == credential_id), None)

    return JSONResponse(
        content={
            "id": str(credential_id),
            "nickname": body.nickname.strip(),
            "rp_id": (matched.effective_rp_id(service.primary_rp_id) if matched else service.rp_id),
            "current_rp_id": service.rp_id,
            "matches_current_domain": (
                matched.effective_rp_id(service.primary_rp_id) == service.rp_id if matched else True
            ),
            "sign_count": matched.sign_count if matched else 0,
            "aaguid": str(matched.aaguid) if (matched and matched.aaguid) else None,
            "transports": matched.transports if matched else [],
            "suspect_clone_at": (
                matched.suspect_clone_at.isoformat()
                if (matched and matched.suspect_clone_at)
                else None
            ),
            "created_at": matched.created_at.isoformat() if matched else None,
            "last_used_at": (
                matched.last_used_at.isoformat() if (matched and matched.last_used_at) else None
            ),
        }
    )


@router.delete("/credentials/{credential_id}")
async def delete_credential(
    credential_id: uuid.UUID,
    request: Request,
    principal: Annotated[
        PrincipalContext,
        Depends(require_aal2(max_age_seconds=900, verification_only=True)),
    ],
) -> JSONResponse:
    """Delete a registered WebAuthn credential. Refuses deleting last factor of admin."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    async with session_factory.session(rls_ctx) as session:
        service = await _resolve_request_webauthn_service(
            request,
            session,
            enforce_origin=False,
            actor_principal_id=principal.principal_id,
            workspace_id=principal.workspace_id,
        )
        is_admin = bool(getattr(principal, "is_server_admin", False))
        if not is_admin:
            admin_res = await session.execute(
                text(
                    "SELECT 1 FROM role_bindings "
                    "WHERE principal_id = :p_id "
                    "  AND role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN') "
                    "LIMIT 1"
                ),
                {"p_id": principal.principal_id},
            )
            is_admin = admin_res.scalar_one_or_none() is not None

        await service.delete_credential(
            session,
            principal_id=principal.principal_id,
            credential_id=credential_id,
            is_admin=is_admin,
            workspace_id=principal.workspace_id,
        )

    return JSONResponse(content={"deleted": True})
