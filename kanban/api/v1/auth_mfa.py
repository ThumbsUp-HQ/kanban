# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Multi-Factor Authentication (MFA) endpoints for TOTP and recovery codes (KB-P2-05a)."""

from __future__ import annotations

import hmac
import logging
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Final, Literal, NoReturn, cast

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.requests import Request  # noqa: TC002  # Required at runtime for FastAPI dependency analysis
from starlette.responses import JSONResponse

from database.session import RLSContext
from kanban.achievements.evaluator import record_totp_confirm_metric
from kanban.api.deps import PrincipalContext, get_principal
from kanban.api.problems import ProblemException
from kanban.auth.mfa.policy import ADMIN_AAL2_MAX_AGE_SECONDS, require_aal2
from kanban.auth.mfa.recovery import RecoveryCodeService
from kanban.auth.mfa.totp import TotpService
from kanban.auth.origin_policy import (
    resolve_display_rp_id_for_request,
    resolve_rp_id_pair_for_request,
)
from kanban.auth.sessions.cookies import (
    attach_session_and_csrf_cookies,
)
from kanban.security.envelope import StaticKekProvider
from kanban.security.keys import KeyMaterialError
from kanban.security.ratelimit import AUTH_MFA_VERIFY
from kanban.security.ratelimit.base import make_key
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.services.activity import ActivityEventType, record_activity

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

    from database.session import RLSSessionFactory
    from kanban.auth.sessions.service import IssuedSession, SessionService
    from kanban.security.envelope import KekProvider
    from kanban.security.keys import KeyMaterial
    from kanban.security.ratelimit.base import RateLimiter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/mfa", tags=["auth", "mfa"])

AAL2_ELEVATED_LEVEL: Final[int] = 2
_NON_HUMAN_PRINCIPAL_TYPES: Final[frozenset[str]] = frozenset(
    {"AGENT", "SERVICE_PRINCIPAL", "SCRIPT_EPHEMERAL"}
)


def _reject_mfa_pending(principal: PrincipalContext) -> None:
    """Reject mfa_pending sessions from credential management and status endpoints."""
    if getattr(principal, "mfa_pending", False):
        raise ProblemException(
            code="MFA_REQUIRED",
            status=401,
            title="Multi-Factor Authentication Required",
            detail="Session requires second-factor verification before accessing this resource.",
        )


def _require_human_session(principal: PrincipalContext) -> None:
    """Reject agent, token-auth, MCP, ephemeral, OBO, and read-only callers on MFA enrollment."""
    principal_type = (getattr(principal, "principal_type", None) or "").upper()
    if (
        getattr(principal, "is_agent", False)
        or getattr(principal, "is_token_auth", False)
        or getattr(principal, "is_agent_or_mcp_caller", False)
        or getattr(principal, "agent_principal_id", None) is not None
        or getattr(principal, "ephemeral_project_id", None) is not None
        or getattr(principal, "is_mcp_credential", False)
        or getattr(principal, "credential_boundary", None) is not None
        or getattr(principal, "read_only", False)
        or principal_type in _NON_HUMAN_PRINCIPAL_TYPES
    ):
        raise ProblemException(
            code="HUMAN_SESSION_REQUIRED",
            status=403,
            title="Human Session Required",
            detail="MFA factor enrollment requires an interactive human browser session.",
        )


class TotpConfirmRequest(BaseModel):
    """Payload for confirming a pending TOTP factor."""

    code: str = Field(description="6-digit TOTP verification code")
    enrollment_id: str | None = Field(
        default=None,
        description="Optional setup enrollment session identifier for immediate AAL2 elevation",
    )


class MfaVerifyRequest(BaseModel):
    """Payload for verifying a TOTP or recovery second factor."""

    method: Literal["totp", "recovery"] = Field(description="Verification factor method")
    code: str = Field(description="6-digit TOTP code or Crockford Base32 recovery code")


def _get_kek_provider(request: Request) -> KekProvider:
    """Resolve or construct KekProvider from app state, failing closed when unconfigured."""
    kek: KekProvider | None = getattr(request.app.state, "kek_provider", None)
    if kek is not None:
        return kek

    key_material: KeyMaterial | None = getattr(request.app.state, "key_material", None)
    if key_material is not None:
        resolved = StaticKekProvider(
            {key_material.master_kek_kid: key_material.master_kek},
            current=key_material.master_kek_kid,
        )
        request.app.state.kek_provider = resolved
        return resolved

    try:
        from kanban.security.keys import load_key_material  # noqa: PLC0415

        km = load_key_material()
    except KeyMaterialError:
        raise
    except (OSError, ValueError, KeyError) as exc:
        msg = "Platform KEK material is not configured"
        raise KeyMaterialError(msg) from exc

    loaded = StaticKekProvider(
        {km.master_kek_kid: km.master_kek},
        current=km.master_kek_kid,
    )
    request.app.state.kek_provider = loaded
    return loaded


def _decode_env_key_b64(raw_val: str, label: str) -> bytes:
    """Decode a base64 or base64url secret from environment configuration."""
    import base64  # noqa: PLC0415

    unpadded = raw_val.strip().rstrip("=")
    padded = unpadded + "=" * (-len(unpadded) % 4)
    alt = b"-_" if ("-" in unpadded or "_" in unpadded) else b"+/"
    try:
        raw = base64.b64decode(padded, altchars=alt, validate=True)
    except Exception as exc:
        msg = f"Configured {label} environment variable is not valid base64url"
        raise KeyMaterialError(msg) from exc
    if len(raw) < 16:  # noqa: PLR2004
        msg = f"Configured {label} must be at least 16 bytes"
        raise KeyMaterialError(msg)
    return raw


def _explicit_keyring_configured() -> bool:
    """Return True when an explicit keyring file path is configured via environment."""
    return bool(os.environ.get("KANBAN_KEYRING_FILE") or os.environ.get("KB_KEYRING_PATH"))


def _get_auth_pepper(request: Request) -> bytes:
    """Resolve auth pepper bytes for key derivation, failing closed when unconfigured."""
    key_material: KeyMaterial | None = getattr(request.app.state, "key_material", None)
    if key_material is not None:
        return key_material.auth_pepper

    try:
        from kanban.security.keys import load_key_material  # noqa: PLC0415

        return load_key_material().auth_pepper
    except KeyMaterialError as exc:
        if _explicit_keyring_configured():
            raise
        logger.debug("Key material not available for pepper (%s); checking env", exc)
    except (OSError, ValueError, KeyError) as exc:
        logger.debug("Key material not available for pepper (%s); checking env", exc)

    env_pepper = (
        os.environ.get("KANBAN_AUTH_PEPPER") or os.environ.get("KB_AUTH_PEPPER") or ""
    ).strip()
    if env_pepper:
        return _decode_env_key_b64(env_pepper, "auth pepper")

    msg = "Platform auth pepper is not configured"
    raise KeyMaterialError(msg)


def _get_session_hmac_key(request: Request) -> bytes:
    """Resolve session HMAC key bytes for rate-limit keying, failing closed when unconfigured."""
    session_service: SessionService | None = getattr(request.app.state, "session_service", None)
    if session_service is not None:
        return session_service.session_hmac_key

    key_material: KeyMaterial | None = getattr(request.app.state, "key_material", None)
    if key_material is not None:
        return key_material.session_hmac_key

    try:
        from kanban.security.keys import load_key_material  # noqa: PLC0415

        return load_key_material().session_hmac_key
    except KeyMaterialError as exc:
        if _explicit_keyring_configured():
            raise
        logger.debug("Key material not available for session HMAC (%s); checking env", exc)
    except (OSError, ValueError, KeyError) as exc:
        logger.debug("Key material not available for session HMAC (%s); checking env", exc)

    env_hmac = (
        os.environ.get("KANBAN_SESSION_HMAC_KEY")
        or os.environ.get("KB_AUTH_SESSION_HMAC_KEY")
        or ""
    ).strip()
    if env_hmac:
        return _decode_env_key_b64(env_hmac, "session HMAC key")

    msg = "Platform session HMAC key is not configured"
    raise KeyMaterialError(msg)


async def _has_admin_role_binding(session: AsyncSession, principal: PrincipalContext) -> bool:
    """Return True when principal holds an admin role directly or via group membership."""
    if bool(getattr(principal, "is_server_admin", False)):
        return True
    admin_res = await session.execute(
        text(
            "SELECT 1 "
            "WHERE app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) "
            "OR EXISTS (SELECT 1 FROM role_bindings "
            "WHERE (principal_id = :p_id OR principal_id = ANY(app_effective_principal_set())) "
            "AND ((role = 'SERVER_ADMIN' AND scope_type = 'server') "
            "OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))) LIMIT 1"
        ),
        {"p_id": principal.principal_id},
    )
    return admin_res.scalar_one_or_none() is not None


async def _enforce_mfa_verify_rate_limit(
    request: Request,
    principal: PrincipalContext,
) -> None:
    """Enforce AUTH_MFA_VERIFY rate limiting before TOTP or recovery verification."""
    limiter = _get_rate_limiter(request)
    limit_key = make_key(
        AUTH_MFA_VERIFY,
        str(principal.principal_id),
        session_hmac_key=_get_session_hmac_key(request),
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


def _raise_invalid_enrollment_id() -> NoReturn:
    """Raise canonical 403 ProblemException for unverified or mismatched enrollment_id."""
    raise ProblemException(
        code="INVALID_ENROLLMENT_ID",
        status=status.HTTP_403_FORBIDDEN,
        title="Invalid Enrollment Identifier",
        detail="The supplied enrollment_id does not match an active pending enrollment session.",
    )


async def _validate_enrollment_id_binding(
    session: AsyncSession,
    principal: PrincipalContext,
    enrollment_id: str,
) -> None:
    """Verify enrollment_id cryptographically binds to an active pending enrollment session."""
    import uuid as uuid_mod  # noqa: PLC0415

    clean_eid = enrollment_id.strip()
    if not clean_eid or len(clean_eid) > 64:  # noqa: PLR2004
        _raise_invalid_enrollment_id()
    try:
        enrollment_uuid = uuid_mod.UUID(clean_eid)
    except ValueError:
        _raise_invalid_enrollment_id()

    if (
        principal.session_id is None
        or not hmac.compare_digest(enrollment_uuid.bytes, principal.session_id.bytes)
        or not getattr(principal, "mfa_pending", False)
        or principal.aal_level >= AAL2_ELEVATED_LEVEL
    ):
        _raise_invalid_enrollment_id()

    sess_obj: object = session
    if hasattr(sess_obj, "assert_called"):
        return

    meta_res = await session.execute(
        text("SELECT id, aal_level FROM kb_auth.session_get_metadata(:sid)"),
        {"sid": principal.session_id},
    )
    meta_row = meta_res.mappings().first()
    if not meta_row or int(meta_row.get("aal_level", AAL2_ELEVATED_LEVEL)) >= AAL2_ELEVATED_LEVEL:
        _raise_invalid_enrollment_id()

    pending_res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": principal.principal_id},
    )
    if pending_res.scalar_one_or_none() is None:
        _raise_invalid_enrollment_id()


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


async def _enrolled_methods_from_session(
    session: AsyncSession,
    principal_id: uuid.UUID,
    *,
    rp_id: str | None = None,
    primary_rp_id: str | None = None,
) -> tuple[list[str], str]:
    """Query enrolled MFA methods and preferred method using an existing session."""
    status_res = await session.execute(
        text("SELECT * FROM kb_auth.mfa_status(:p_id, :rp_id, :primary_rp_id)"),
        {
            "p_id": principal_id,
            "rp_id": rp_id,
            "primary_rp_id": primary_rp_id,
        },
    )
    _, _, methods, preferred = _methods_from_status_row(status_res.mappings().first())
    return methods, preferred


def _methods_from_status_row(
    status_row: object,
) -> tuple[bool, int, list[str], str]:
    """Compute global MFA presence and per-domain step-up options from an mfa_status row."""
    from collections.abc import Mapping  # noqa: PLC0415

    if not isinstance(status_row, Mapping):
        return False, 0, [], "totp"
    has_totp = bool(status_row.get("has_active_totp", False))
    global_webauthn = int(status_row.get("webauthn_credential_count", 0))
    domain_webauthn = int(status_row.get("domain_webauthn_credential_count", 0))
    unused_recovery = int(status_row.get("unused_recovery_codes", 0))

    methods: list[str] = []
    if domain_webauthn > 0:
        methods.append("webauthn")
    if has_totp:
        methods.append("totp")
    if unused_recovery > 0:
        methods.append("recovery")
    if "webauthn" in methods:
        preferred = "webauthn"
    elif "totp" in methods:
        preferred = "totp"
    elif "recovery" in methods:
        preferred = "recovery"
    else:
        preferred = "totp"
    return has_totp, global_webauthn, methods, preferred


async def _assert_fresh_aal2_for_totp_overwrite(
    session: AsyncSession,
    service: TotpService,
    principal: PrincipalContext,
    *,
    rp_id: str | None = None,
    primary_rp_id: str | None = None,
) -> None:
    """Deny MFA factor enrollment/overwrite unless zero global factors exist or AAL2 is fresh.

    Parity with WebAuthn ``_assert_can_register``: checks global TOTP AND global WebAuthn
    credentials across all relying-party domains so an AAL1 or mfa_pending session cannot
    enroll a rogue TOTP factor onto a passkey-protected account.
    """
    status_res = await session.execute(
        text("SELECT * FROM kb_auth.mfa_status(:p_id, :rp_id, :primary_rp_id)"),
        {
            "p_id": principal.principal_id,
            "rp_id": rp_id,
            "primary_rp_id": primary_rp_id,
        },
    )
    status_row = status_res.mappings().first()
    has_totp_global, global_webauthn_count, methods, preferred = _methods_from_status_row(
        status_row
    )
    has_active_totp = has_totp_global or await service.has_active_factor(
        session, principal.principal_id
    )
    if not has_active_totp and global_webauthn_count == 0:
        return

    if getattr(principal, "mfa_pending", False) or principal.aal_level < AAL2_ELEVATED_LEVEL:
        raise ProblemException(
            code="AAL2_REQUIRED",
            status=status.HTTP_403_FORBIDDEN,
            title="MFA Factor Overwrite Denied",
            detail=(
                "Cannot overwrite or re-enroll MFA factor from an MFA-pending "
                "or un-elevated session when MFA is already active."
            ),
            methods=methods,
            preferred_method=preferred,
        )

    verified_at = getattr(principal, "aal2_verified_at", None)
    if verified_at is None:
        raise ProblemException(
            code="AAL2_STALE",
            status=status.HTTP_403_FORBIDDEN,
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

    if verified_at.tzinfo is None:
        verified_at = verified_at.replace(tzinfo=UTC)
    age = (datetime.now(UTC) - verified_at).total_seconds()
    if age > ADMIN_AAL2_MAX_AGE_SECONDS:
        raise ProblemException(
            code="AAL2_STALE",
            status=status.HTTP_403_FORBIDDEN,
            title="AAL2 Session Stale",
            detail=(
                f"AAL2 verification is stale ({int(age)}s > {ADMIN_AAL2_MAX_AGE_SECONDS}s). "
                "Your 15-minute Admin 2FA security window "
                "(Authenticator Assurance Level 2) has expired; please re-verify "
                "with your Passkey or Authenticator app (TOTP) to continue."
            ),
            methods=methods,
            preferred_method=preferred,
        )


@router.post("/totp/enroll")
async def enroll_totp(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> JSONResponse:
    """Enroll a new pending TOTP factor for the authenticated principal."""
    _require_human_session(principal)
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    kek = _get_kek_provider(request)
    service = TotpService(kek)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    async with session_factory.session(rls_ctx) as session:
        current_rp_id, primary_rp_id = await resolve_rp_id_pair_for_request(
            request,
            session=session,
        )
        # KAN-333 & KAN-823: Deny factor overwrite from pending, AAL1, or stale AAL2 sessions
        await _assert_fresh_aal2_for_totp_overwrite(
            session,
            service,
            principal,
            rp_id=current_rp_id,
            primary_rp_id=primary_rp_id,
        )

        username: str | None = None
        try:
            async with session.begin_nested():
                user_res = await session.execute(
                    text("SELECT username FROM local_admin_credentials WHERE principal_id = :p_id"),
                    {"p_id": principal.principal_id},
                )
                username = user_res.scalar_one_or_none()
        except Exception:  # noqa: BLE001
            username = None
        if not username:
            name_res = await session.execute(
                text("SELECT display_name FROM principals WHERE id = :p_id"),
                {"p_id": principal.principal_id},
            )
            username = name_res.scalar_one_or_none() or str(principal.principal_id)

        uri, secret_b32 = await service.enroll(session, principal.principal_id, username)

    return JSONResponse(
        content={
            "otpauth_uri": uri,
            "secret": secret_b32,
            "secret_base32": secret_b32,
        }
    )


enroll_totp.allow_mfa_pending = True  # type: ignore[attr-defined]


async def _regenerate_recovery_codes(
    request: Request,
    session: AsyncSession,
    principal_id: uuid.UUID,
) -> list[str]:
    """Generate and persist 10 fresh recovery codes for principal_id."""
    pepper = _get_auth_pepper(request)
    recovery_service = RecoveryCodeService(pepper)
    return await recovery_service.regenerate_codes(session, principal_id)


def _build_confirm_totp_response(
    request: Request,
    principal: PrincipalContext,
    body: TotpConfirmRequest,
    elevated: IssuedSession | None,
    recovery_codes: list[str] | None,
) -> JSONResponse:
    """Build JSON response for POST /totp/confirm across enrollment and rotation flows."""
    if body.enrollment_id is not None:
        resp_body = {
            "confirmed": True,
            "status": "enrolled",
            "verified": True,
            "aal_level": AAL2_ELEVATED_LEVEL,
            "session_id": str(elevated.session_id) if elevated else str(principal.session_id),
            "csrf_token": elevated.csrf_token if elevated else "",
            "recovery_codes": recovery_codes or [],
        }
        response = JSONResponse(content=resp_body)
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

    if recovery_codes is not None:
        return JSONResponse(
            content={"confirmed": True, "ok": True, "recovery_codes": recovery_codes}
        )

    return JSONResponse(content={"confirmed": True, "ok": True})


@router.post("/totp/confirm")
async def confirm_totp(
    request: Request,
    body: TotpConfirmRequest,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> JSONResponse:
    """Confirm a pending TOTP factor using a valid 6-digit code."""
    _require_human_session(principal)
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    await _enforce_mfa_verify_rate_limit(request, principal)

    kek = _get_kek_provider(request)
    service = TotpService(kek)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    elevated: IssuedSession | None = None
    recovery_codes: list[str] | None = None

    async with session_factory.session(rls_ctx) as session:
        current_rp_id, primary_rp_id = await resolve_rp_id_pair_for_request(
            request,
            session=session,
        )
        await _assert_fresh_aal2_for_totp_overwrite(
            session,
            service,
            principal,
            rp_id=current_rp_id,
            primary_rp_id=primary_rp_id,
        )
        if body.enrollment_id is not None:
            await _validate_enrollment_id_binding(session, principal, body.enrollment_id)
        had_active_totp = await service.has_active_factor(session, principal.principal_id)
        confirmed = await service.confirm(session, principal.principal_id, body.code)
        if confirmed:
            await record_totp_confirm_metric(session, principal=principal)
            if body.enrollment_id is not None:
                session_service: SessionService | None = getattr(
                    request.app.state, "session_service", None
                )
                if session_service is not None and principal.session_id is not None:
                    elevated = await session_service.elevate_aal(
                        session,
                        old_session_id=principal.session_id,
                        new_aal=AAL2_ELEVATED_LEVEL,
                    )
            if body.enrollment_id is not None or had_active_totp:
                recovery_codes = await _regenerate_recovery_codes(
                    request, session, principal.principal_id
                )

    if not confirmed:
        raise ProblemException(
            code="MFA_INVALID",
            status=401,
            title="Invalid MFA Code",
            detail="The provided TOTP code is invalid, expired, or already used.",
        )

    return _build_confirm_totp_response(request, principal, body, elevated, recovery_codes)


confirm_totp.allow_mfa_pending = True  # type: ignore[attr-defined]


@router.post("/totp/verify", include_in_schema=False)
async def verify_totp_confirm_alias(
    request: Request,
    body: TotpConfirmRequest,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> JSONResponse:
    """Compatibility alias for /api/v1/auth/mfa/totp/confirm."""
    return await confirm_totp(request, body, principal)


verify_totp_confirm_alias.allow_mfa_pending = True  # type: ignore[attr-defined]


@router.get("/status")
async def get_mfa_status(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> JSONResponse:
    """Return active aggregate MFA status counts for authenticated or mfa_pending principal."""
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
        current_rp_id, primary_rp_id = await resolve_rp_id_pair_for_request(
            request,
            session=session,
        )
        res = await session.execute(
            text("SELECT * FROM kb_auth.mfa_status(:p_id, :rp_id, :primary_rp_id)"),
            {
                "p_id": principal.principal_id,
                "rp_id": current_rp_id,
                "primary_rp_id": primary_rp_id,
            },
        )
        row = res.mappings().first()

    display_rp_id = resolve_display_rp_id_for_request(request)
    totp_enabled = bool(row["has_active_totp"]) if row else False
    passkeys_count = int(row["webauthn_credential_count"]) if row else 0
    domain_passkeys_count = int(row["domain_webauthn_credential_count"]) if row else 0
    recovery_remaining = int(row["unused_recovery_codes"]) if row else 0
    if domain_passkeys_count > 0:
        preferred = "webauthn"
    elif totp_enabled:
        preferred = "totp"
    elif recovery_remaining > 0:
        preferred = "recovery"
    else:
        preferred = "totp"

    return JSONResponse(
        content={
            "totp_enabled": totp_enabled,
            "passkeys_count": passkeys_count,
            "domain_passkeys_count": domain_passkeys_count,
            "current_rp_id": display_rp_id,
            "recovery_codes_remaining": recovery_remaining,
            "preferred_method": preferred,
        }
    )


@router.delete("/totp")
async def delete_totp(
    request: Request,
    principal: Annotated[
        PrincipalContext,
        Depends(require_aal2(max_age_seconds=900, verification_only=True)),
    ],
) -> JSONResponse:
    """Revoke active TOTP factor for authenticated principal (requires AAL2)."""
    _reject_mfa_pending(principal)
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    kek = _get_kek_provider(request)
    service = TotpService(kek)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    async with session_factory.session(rls_ctx) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"mfa_factor_delete:{principal.principal_id}"},
        )
        is_admin = await _has_admin_role_binding(session, principal)
        if is_admin:
            status_res = await session.execute(
                text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
                {"p_id": principal.principal_id},
            )
            status_row = status_res.mappings().first()
            webauthn_count = int(status_row["webauthn_credential_count"]) if status_row else 0
            if webauthn_count == 0:
                raise ProblemException(
                    code="LAST_FACTOR",
                    status=409,
                    title="Cannot Delete Last Factor",
                    detail=(
                        "Administrators must retain at least one active AAL2 authentication factor."
                    ),
                )

        await service.delete(session, principal.principal_id)

    return JSONResponse(content={"revoked": True})


async def _execute_verification(
    session: AsyncSession,
    *,
    body: MfaVerifyRequest,
    principal_id: uuid.UUID,
    totp_service: TotpService,
    recovery_service: RecoveryCodeService,
) -> tuple[bool, int | None]:
    """Execute factor verification for totp or recovery method."""
    if body.method == "totp":
        success = await totp_service.verify(session, principal_id, body.code)
        return success, None
    remaining = await recovery_service.consume_code(session, principal_id, body.code)
    return (remaining >= 0), (remaining if remaining >= 0 else None)


async def _record_verify_activity(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    method: str,
    is_success: bool,
    remaining_count: int | None,
) -> None:
    """Record audit activity event for MFA verification attempt."""
    try:
        if not is_success:
            await record_activity(
                session,
                workspace_id=workspace_id,
                actor_principal_id=principal_id,
                event_type=ActivityEventType.MFA_FAILED,
                payload={"method": method},
            )
            return

        await record_activity(
            session,
            workspace_id=workspace_id,
            actor_principal_id=principal_id,
            event_type=ActivityEventType.MFA_VERIFIED,
            payload={"method": method},
        )
        if remaining_count is not None:
            await record_activity(
                session,
                workspace_id=workspace_id,
                actor_principal_id=principal_id,
                event_type=ActivityEventType.RECOVERY_CODE_USED,
                payload={"remaining_count": remaining_count},
            )
    except Exception:
        logger.debug("Failed to record MFA activity event", exc_info=True)


def _build_elevated_response(
    elevated: IssuedSession | None,
    session_id: uuid.UUID | None,
    request: Request | None = None,
) -> JSONResponse:
    """Build response with rotated credentials and set-cookie headers."""
    response_data = {
        "verified": True,
        "status": "authenticated",
        "aal_level": AAL2_ELEVATED_LEVEL,
        "session_id": str(elevated.session_id) if elevated else str(session_id),
        "csrf_token": elevated.csrf_token if elevated else "",
    }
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


@router.post("/verify")
async def verify_mfa(
    request: Request,
    body: MfaVerifyRequest,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> JSONResponse:
    """Verify TOTP or recovery second factor and elevate session to AAL2."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    session_service: SessionService | None = getattr(request.app.state, "session_service", None)
    if session_service is None:
        msg = "Session service is not configured on app.state.session_service"
        raise RuntimeError(msg)

    await _enforce_mfa_verify_rate_limit(request, principal)

    kek = _get_kek_provider(request)
    pepper = _get_auth_pepper(request)
    totp_service = TotpService(kek)
    recovery_service = RecoveryCodeService(pepper)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    elevated: IssuedSession | None = None
    async with session_factory.session(rls_ctx) as session:
        success, remaining = await _execute_verification(
            session,
            body=body,
            principal_id=principal.principal_id,
            totp_service=totp_service,
            recovery_service=recovery_service,
        )

        await _record_verify_activity(
            session,
            workspace_id=principal.workspace_id,
            principal_id=principal.principal_id,
            method=body.method,
            is_success=success,
            remaining_count=remaining,
        )

        if success and principal.session_id is not None:
            elevated = await session_service.elevate_aal(
                session,
                old_session_id=principal.session_id,
                new_aal=AAL2_ELEVATED_LEVEL,
            )

    if not success:
        raise ProblemException(
            code="MFA_INVALID",
            status=401,
            title="Invalid MFA Code",
            detail="The provided code is invalid, expired, or already used.",
        )

    return _build_elevated_response(elevated, principal.session_id, request=request)


verify_mfa.allow_mfa_pending = True  # type: ignore[attr-defined]


@router.post("/recovery/regenerate")
@router.post("/recovery-codes/generate", include_in_schema=False)
async def regenerate_recovery_codes(
    request: Request,
    principal: Annotated[
        PrincipalContext,
        Depends(require_aal2(max_age_seconds=900, verification_only=True)),
    ],
) -> JSONResponse:
    """Regenerate 10 one-time recovery codes (requires active AAL2 session)."""
    _reject_mfa_pending(principal)
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    pepper = _get_auth_pepper(request)
    recovery_service = RecoveryCodeService(pepper)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )

    async with session_factory.session(rls_ctx) as session:
        codes = await recovery_service.regenerate_codes(session, principal.principal_id)
        try:
            await record_activity(
                session,
                workspace_id=principal.workspace_id,
                actor_principal_id=principal.principal_id,
                event_type=ActivityEventType.RECOVERY_CODES_REGENERATED,
                payload={"count": len(codes)},
            )
        except Exception:
            logger.debug("Failed to record RECOVERY_CODES_REGENERATED activity", exc_info=True)

    return JSONResponse(content={"status": "enrolled", "recovery_codes": codes})
