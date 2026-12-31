# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""AAL2 session enforcement and admin route security policies (KB-P2-05a)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Final, Literal, cast

from fastapi import Depends
from sqlalchemy import text
from starlette.requests import Request  # noqa: TC002  # Required at runtime for FastAPI dependency analysis

from database.session import RLSContext
from kanban.api.deps import PrincipalContext, get_principal, resolve_scoped_workspace_id
from kanban.api.problems import ProblemException
from kanban.auth.origin_policy import resolve_rp_id_pair_for_request

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

    from database.session import RLSSessionFactory

AAL2_LEVEL: Final[int] = 2
ADMIN_AAL2_MAX_AGE_SECONDS: Final[int] = 900

__all__ = [
    "AAL2_LEVEL",
    "assert_admin_routes_protected",
    "has_read_only_admin_role",
    "require_aal2",
    "require_aal2_freshness",
    "require_admin_aal2",
    "require_server_admin_aal2",
    "require_workspace_or_server_admin_aal2",
]


async def _get_enrolled_methods(
    request: Request,
    principal: PrincipalContext,
) -> list[str]:
    """Query enrolled confirmed MFA methods for the principal."""
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        return []
    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
    )
    async with session_factory.session(rls_ctx) as db_session:
        current_rp_id, primary_rp_id = await resolve_rp_id_pair_for_request(
            request,
            session=db_session,
        )
        status_res = await db_session.execute(
            text("SELECT * FROM kb_auth.mfa_status(:p_id, :rp_id, :primary_rp_id)"),
            {
                "p_id": principal.principal_id,
                "rp_id": current_rp_id,
                "primary_rp_id": primary_rp_id,
            },
        )
        status_row = status_res.mappings().first()
        if not status_row:
            return []
        methods: list[str] = []
        if int(status_row.get("domain_webauthn_credential_count", 0)) > 0:
            methods.append("webauthn")
        if bool(status_row.get("has_active_totp")):
            methods.append("totp")
        if int(status_row.get("unused_recovery_codes", 0)) > 0:
            methods.append("recovery")
        return methods


class _RequireAal2:
    """Callable dependency enforcing AAL2 status and maximum age freshness."""

    def __init__(
        self,
        max_age_seconds: int | None = None,
        verification_only: bool = False,  # noqa: FBT001, FBT002
    ) -> None:
        """Initialize dependency with optional max age freshness in seconds."""
        self.max_age_seconds = max_age_seconds
        self.verification_only = verification_only

    async def __call__(  # noqa: C901, PLR0912, PLR0915
        self,
        request: Request,
        principal: Annotated[PrincipalContext, Depends(get_principal)],
    ) -> PrincipalContext:
        """Verify principal has AAL2 credentials and verification is fresh."""
        if principal.aal_level < AAL2_LEVEL:
            methods = await _get_enrolled_methods(request, principal)
            preferred = "webauthn" if "webauthn" in methods else "totp"
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=403,
                title="AAL2 Authentication Required",
                detail="This operation requires multi-factor authentication (AAL2).",
                methods=methods,
                preferred_method=preferred,
            )

        if self.verification_only:
            verified_at = principal.aal2_verified_at
            if verified_at is None:
                methods = await _get_enrolled_methods(request, principal)
                preferred = methods[0] if methods else "totp"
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
            max_age = self.max_age_seconds or ADMIN_AAL2_MAX_AGE_SECONDS
            if age > max_age:
                methods = await _get_enrolled_methods(request, principal)
                preferred = methods[0] if methods else "totp"
                detail_msg = (
                    f"AAL2 verification is stale ({int(age)}s > {max_age}s). "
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
            return principal

        # Standard sliding-window check via session_touch_aal2
        if principal.session_id is not None:
            session_factory = getattr(request.app.state, "session_factory", None)
            if session_factory is not None:
                aal_val = cast(
                    "Literal[1, 2]",
                    principal.aal_level if principal.aal_level in (1, 2) else 1,
                )
                touch_ctx = RLSContext(
                    principal_id=principal.principal_id,
                    workspace_id=principal.workspace_id,
                    token_scopes=("session",),
                    aal_level=aal_val,
                )
                idle_sec = self.max_age_seconds or ADMIN_AAL2_MAX_AGE_SECONDS
                async with session_factory.session(touch_ctx) as session:
                    res = await session.execute(
                        text(
                            "SELECT aal2_active, aal2_expires_at FROM kb_auth.session_touch_aal2("
                            "  :sid, :idle, 14400, FALSE"
                            ")"
                        ),
                        {"sid": principal.session_id, "idle": idle_sec},
                    )
                    row = res.mappings().first()
                    is_active = bool(row["aal2_active"]) if row else False
                    exp_dt = row["aal2_expires_at"] if row else None

                if not is_active:
                    methods = await _get_enrolled_methods(request, principal)
                    preferred = methods[0] if methods else "totp"
                    raise ProblemException(
                        code="AAL2_STALE",
                        status=403,
                        title="AAL2 Session Stale",
                        detail=(
                            "Your 15-minute Admin 2FA security window "
                            "(Authenticator Assurance Level 2) has expired; please re-verify "
                            "with your Passkey or Authenticator app (TOTP) to continue."
                        ),
                        methods=methods,
                        preferred_method=preferred,
                    )
                if exp_dt is not None:
                    principal = replace(principal, aal2_expires_at=exp_dt)
                request.state.aal2_expires_at = exp_dt
        elif self.max_age_seconds is not None:
            verified_at = principal.aal2_verified_at
            if verified_at is None:
                methods = await _get_enrolled_methods(request, principal)
                preferred = methods[0] if methods else "totp"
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
            if age > self.max_age_seconds:
                methods = await _get_enrolled_methods(request, principal)
                preferred = methods[0] if methods else "totp"
                detail_msg = (
                    f"AAL2 verification is stale ({int(age)}s > {self.max_age_seconds}s). "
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

        return principal


def require_aal2(
    max_age_seconds: int | None = None,
    verification_only: bool = False,  # noqa: FBT001, FBT002
) -> _RequireAal2:
    """Return dependency requiring AAL2 elevation with optional max age freshness."""
    return _RequireAal2(max_age_seconds=max_age_seconds, verification_only=verification_only)


def _validate_aal2_timestamps(
    caller: PrincipalContext,
    *,
    max_age_seconds: int,
    allow_missing_verified_at: bool = False,
) -> None:
    """Validate non-session AAL2 verification and expiry timestamps."""
    now = datetime.now(UTC)
    verified_at = caller.aal2_verified_at
    if verified_at is None:
        if not allow_missing_verified_at:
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
            )
    else:
        if verified_at.tzinfo is None:
            verified_at = verified_at.replace(tzinfo=UTC)
        age_seconds = (now - verified_at).total_seconds()
        if age_seconds > max_age_seconds:
            raise ProblemException(
                code="AAL2_STALE",
                status=403,
                title="AAL2 Session Stale",
                detail=(
                    f"AAL2 verification is stale ({int(age_seconds)}s > {max_age_seconds}s). "
                    "Your 15-minute Admin 2FA security window "
                    "(Authenticator Assurance Level 2) has expired; please re-verify "
                    "with your Passkey or Authenticator app (TOTP) to continue."
                ),
            )

    if caller.aal2_expires_at is not None:
        expires_at = caller.aal2_expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if now >= expires_at:
            raise ProblemException(
                code="AAL2_STALE",
                status=403,
                title="AAL2 Session Stale",
                detail=(
                    "Your 15-minute Admin 2FA security window "
                    "(Authenticator Assurance Level 2) has expired; please re-verify "
                    "with your Passkey or Authenticator app (TOTP) to continue."
                ),
            )


async def require_aal2_freshness(
    session: AsyncSession,
    caller: PrincipalContext,
    *,
    max_age_seconds: int = ADMIN_AAL2_MAX_AGE_SECONDS,
    aal2_required_detail: str = "This operation requires multi-factor authentication (AAL2).",
) -> None:
    """Enforce AAL2 level, credential provenance, and session/timestamp freshness.

    Centralized service-layer enforcement mirroring ``require_admin_aal2`` and
    ``require_aal2`` for service helpers that hold an RLS ``AsyncSession`` and
    ``PrincipalContext`` without a FastAPI ``Request``.
    """
    is_verified_admin_credential = False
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
                detail=aal2_required_detail,
            )
        is_verified_admin_credential = True

    if caller.aal_level < AAL2_LEVEL:
        raise ProblemException(
            code="AAL2_REQUIRED",
            status=403,
            title="AAL2 Authentication Required",
            detail=aal2_required_detail,
        )

    if caller.session_id is not None:
        touch_res = await session.execute(
            text(
                "SELECT aal2_active, aal2_expires_at FROM kb_auth.session_touch_aal2("
                "  :sid, :idle, 14400, FALSE"
                ")"
            ),
            {"sid": caller.session_id, "idle": max_age_seconds},
        )
        row = touch_res.mappings().first()
        is_active = bool(row["aal2_active"]) if row else False
        if not is_active:
            raise ProblemException(
                code="AAL2_STALE",
                status=403,
                title="AAL2 Session Stale",
                detail=(
                    "Your 15-minute Admin 2FA security window "
                    "(Authenticator Assurance Level 2) has expired; please re-verify "
                    "with your Passkey or Authenticator app (TOTP) to continue."
                ),
            )
        return

    _validate_aal2_timestamps(
        caller,
        max_age_seconds=max_age_seconds,
        allow_missing_verified_at=is_verified_admin_credential,
    )


def _compute_admin_mfa_methods(
    *,
    has_domain_webauthn: bool,
    has_active_totp: bool,
    unused_codes: int,
) -> tuple[list[str], str]:
    """Return usable per-domain MFA methods and preferred method for admin step-up."""
    admin_methods: list[str] = []
    if has_domain_webauthn:
        admin_methods.append("webauthn")
    if has_active_totp:
        admin_methods.append("totp")
    if unused_codes > 0:
        admin_methods.append("recovery")

    if has_domain_webauthn:
        preferred = "webauthn"
    elif has_active_totp:
        preferred = "totp"
    elif unused_codes > 0:
        preferred = "recovery"
    else:
        preferred = "totp"
    return admin_methods, preferred


async def require_admin_aal2(  # noqa: C901
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> PrincipalContext:
    """Enforce AAL2 MFA policy on administrative routes (KB-P2-05a, KB-SEC-04).

    - Headless API key / ephemeral Bearer requests without surface == "admin" and verified
      AAL2 provenance: raises 403 AAL2_REQUIRED.
    - Principal with SERVER_ADMIN or PROJECT_ADMIN and no enrolled confirmed factor:
      raises 403 MFA_ENROLLMENT_REQUIRED.
    - Principal with factor enrolled but AAL1 session:
      raises 403 AAL2_REQUIRED.
    - Non-admin principal:
      raises 403 FORBIDDEN.
    """
    # Enforce Action 4: Reject headless API key / ephemeral Bearer requests unless
    # credential boundary explicitly carries surface == "admin" AND verified AAL2 provenance
    if principal.is_mcp_credential or principal.credential_boundary is not None:
        boundary = principal.credential_boundary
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

    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    target_ws_id = await resolve_scoped_workspace_id(request, principal, session_factory)

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=target_ws_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
        agent_principal_id=principal.agent_principal_id,
        ephemeral_project_id=principal.ephemeral_project_id,
        credential_boundary=getattr(principal, "credential_boundary", None),
    )

    async with session_factory.session(rls_ctx) as db_session:
        admin_res = await db_session.execute(
            text(
                "SELECT 1 "
                "WHERE app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) "
                "OR EXISTS (SELECT 1 FROM role_bindings "
                "WHERE (principal_id = :p_id "
                "OR principal_id = ANY(app_effective_principal_set())) "
                "AND ((role = 'SERVER_ADMIN' AND scope_type = 'server') "
                "OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))) "
                "LIMIT 1"
            ),
            {"p_id": principal.principal_id},
        )
        is_admin = admin_res.scalar_one_or_none() is not None
        if not is_admin:
            raise ProblemException(
                code="FORBIDDEN",
                status=403,
                title="Forbidden",
                detail="Principal does not possess an administrative role.",
            )

        current_rp_id, primary_rp_id = await resolve_rp_id_pair_for_request(
            request,
            session=db_session,
        )
        status_res = await db_session.execute(
            text("SELECT * FROM kb_auth.mfa_status(:p_id, :rp_id, :primary_rp_id)"),
            {
                "p_id": principal.principal_id,
                "rp_id": current_rp_id,
                "primary_rp_id": primary_rp_id,
            },
        )
        status_row = status_res.mappings().first()
        has_active_totp = bool(status_row["has_active_totp"]) if status_row else False
        unused_codes = int(status_row["unused_recovery_codes"]) if status_row else 0
        has_global_webauthn = (
            int(status_row["webauthn_credential_count"]) > 0
            if status_row and "webauthn_credential_count" in status_row
            else False
        )
        has_domain_webauthn = (
            int(status_row["domain_webauthn_credential_count"]) > 0
            if status_row and "domain_webauthn_credential_count" in status_row
            else has_global_webauthn
        )

        if not has_active_totp and unused_codes == 0 and not has_global_webauthn:
            # Headless admin credentials with verified AAL2 provenance bypass interactive TOTP
            is_verified_admin_key = bool(
                principal.is_mcp_credential
                and principal.credential_boundary is not None
                and principal.credential_boundary.surface == "admin"
                and getattr(principal.credential_boundary, "has_aal2_provenance", False)
            )
            if not is_verified_admin_key:
                raise ProblemException(
                    code="MFA_ENROLLMENT_REQUIRED",
                    status=403,
                    title="MFA Enrollment Required",
                    detail="Administrators must enroll and confirm a second authentication factor.",
                )

    admin_methods, preferred = _compute_admin_mfa_methods(
        has_domain_webauthn=has_domain_webauthn,
        has_active_totp=has_active_totp,
        unused_codes=unused_codes,
    )

    if principal.aal_level < AAL2_LEVEL:
        raise ProblemException(
            code="AAL2_REQUIRED",
            status=403,
            title="AAL2 Authentication Required",
            detail="Administrative routes require multi-factor authentication (AAL2).",
            methods=admin_methods,
            preferred_method=preferred,
        )

    if principal.session_id is not None:
        aal_val = cast(
            "Literal[1, 2]",
            principal.aal_level if principal.aal_level in (1, 2) else 1,
        )
        touch_ctx = RLSContext(
            principal_id=principal.principal_id,
            workspace_id=target_ws_id,
            token_scopes=("session",),
            aal_level=aal_val,
        )
        async with session_factory.session(touch_ctx) as session:
            touch_res = await session.execute(
                text(
                    "SELECT aal2_active, aal2_expires_at FROM kb_auth.session_touch_aal2("
                    "  :sid, :idle, 14400, FALSE"
                    ")"
                ),
                {"sid": principal.session_id, "idle": ADMIN_AAL2_MAX_AGE_SECONDS},
            )
            row = touch_res.mappings().first()
            is_active = bool(row["aal2_active"]) if row else False
            exp_dt = row["aal2_expires_at"] if row else None

        if not is_active:
            raise ProblemException(
                code="AAL2_STALE",
                status=403,
                title="AAL2 Session Stale",
                detail=(
                    "Your 15-minute Admin 2FA security window "
                    "(Authenticator Assurance Level 2) has expired; please re-verify "
                    "with your Passkey or Authenticator app (TOTP) to continue."
                ),
                methods=admin_methods,
                preferred_method=preferred,
            )

        if exp_dt is not None:
            principal = replace(principal, aal2_expires_at=exp_dt)
        request.state.aal2_expires_at = exp_dt

    return principal


async def _resolve_admin_target_workspace(
    request: Request,
    principal: PrincipalContext,
    session_factory: RLSSessionFactory,
) -> uuid.UUID:
    """Resolve target workspace from X-KB-Scope-Workspace via shared membership check."""
    return await resolve_scoped_workspace_id(request, principal, session_factory)


_ADMIN_CAPABILITY_BIT: Final[int] = 64


def build_read_only_admin_rls_context(
    request: Request,
    principal: PrincipalContext,
    *,
    target_workspace_id: uuid.UUID,
) -> RLSContext | None:
    """Build an isolated read-only RLSContext for GET/HEAD ``admin:read`` queries.

    Returns ``None`` unless the request is ``GET``/``HEAD``, ``admin:read`` is in
    ``token_scopes``, the principal is neither an agent nor ephemeral, and any
    ``credential_boundary`` is bound to ``surface == 'admin'``.
    """
    if request.method not in ("GET", "HEAD"):
        return None
    if "admin:read" not in principal.token_scopes:
        return None
    if principal.agent_principal_id is not None or principal.ephemeral_project_id is not None:
        return None
    boundary = getattr(principal, "credential_boundary", None)
    if boundary is not None and boundary.surface != "admin":
        return None

    elevated_scopes = (
        principal.token_scopes
        if "admin:write" in principal.token_scopes
        else (*principal.token_scopes, "admin:write")
    )
    elevated_boundary = (
        replace(boundary, capability_mask=boundary.capability_mask | _ADMIN_CAPABILITY_BIT)
        if boundary is not None
        else None
    )
    return RLSContext(
        principal_id=principal.principal_id,
        workspace_id=target_workspace_id,
        token_scopes=elevated_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
        agent_principal_id=None,
        ephemeral_project_id=None,
        credential_boundary=elevated_boundary,
    )


async def has_read_only_admin_role(
    request: Request,
    principal: PrincipalContext,
    *,
    allowed_roles: tuple[str, ...],
    project_id: uuid.UUID | None = None,
    target_workspace_id: uuid.UUID | None = None,
) -> bool:
    """Check admin role membership for GET/HEAD ``admin:read`` callers in an isolated session.

    ``p6_71`` intentionally keeps ``app_principal_has_role()`` fail-closed for ``admin:read``
    so mutations and table RLS never widen. For read-only ``GET``/``HEAD`` admin routes, this
    helper executes ONLY ``SELECT app_principal_has_role(:project_id, CAST(:roles AS text[]))``
    in a separate short-lived ``RLSSessionFactory`` session with ``admin:write`` and capability
    bit 64 added strictly to that isolated context. The caller's request ``AsyncSession`` keeps
    ``app.token_scopes = 'admin:read'`` untouched.
    """
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        return False

    ws_id = (
        target_workspace_id
        if target_workspace_id is not None
        else await _resolve_admin_target_workspace(request, principal, session_factory)
    )
    role_ctx = build_read_only_admin_rls_context(
        request,
        principal,
        target_workspace_id=ws_id,
    )
    if role_ctx is None:
        return False
    async with session_factory.session(role_ctx) as role_session:
        stmt = text("SELECT app_principal_has_role(:project_id, CAST(:roles AS text[]))")
        return bool(
            (
                await role_session.execute(
                    stmt, {"project_id": project_id, "roles": list(allowed_roles)}
                )
            ).scalar_one()
        )


async def _require_admin_roles_aal2(
    request: Request,
    principal: PrincipalContext,
    *,
    allowed_roles: tuple[str, ...],
    detail: str,
) -> PrincipalContext:
    """Enforce that an AAL2-verified admin holds one of the allowed roles in target workspace."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "Session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    target_ws_id = await _resolve_admin_target_workspace(request, principal, session_factory)
    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=target_ws_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
        agent_principal_id=principal.agent_principal_id,
        ephemeral_project_id=principal.ephemeral_project_id,
        credential_boundary=getattr(principal, "credential_boundary", None),
    )

    async with session_factory.session(rls_ctx) as db_session:
        stmt = text("SELECT app_principal_has_role(NULL, CAST(:roles AS text[]))")
        has_role = bool(
            (await db_session.execute(stmt, {"roles": list(allowed_roles)})).scalar_one()
        )
    if not has_role and request.method in ("GET", "HEAD"):
        has_role = await has_read_only_admin_role(
            request,
            principal,
            allowed_roles=allowed_roles,
            target_workspace_id=target_ws_id,
        )
    if not has_role:
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail=detail,
        )
    return principal


async def require_workspace_or_server_admin_aal2(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(require_admin_aal2)],
) -> PrincipalContext:
    """Enforce AAL2 plus SERVER_ADMIN or WORKSPACE_ADMIN role in the target workspace."""
    return await _require_admin_roles_aal2(
        request,
        principal,
        allowed_roles=("SERVER_ADMIN", "WORKSPACE_ADMIN"),
        detail="Operation requires SERVER_ADMIN or WORKSPACE_ADMIN role.",
    )


async def require_server_admin_aal2(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(require_admin_aal2)],
) -> PrincipalContext:
    """Enforce AAL2 plus SERVER_ADMIN role."""
    return await _require_admin_roles_aal2(
        request,
        principal,
        allowed_roles=("SERVER_ADMIN",),
        detail="Operation requires SERVER_ADMIN role.",
    )


def _has_dependency(dependant: object, target: object) -> bool:
    """Recursively check whether target callable is present in dependant tree."""
    if getattr(dependant, "call", None) == target:
        return True
    sub_deps = getattr(dependant, "dependencies", [])
    return any(_has_dependency(sub, target) for sub in sub_deps)


def assert_admin_routes_protected(app: object) -> list[str]:
    """Audit route table for admin routes lacking require_admin_aal2.

    Returns a list of route paths matching '/api/v1/admin*' that lack require_admin_aal2.
    """
    unprotected: list[str] = []
    routes = getattr(app, "routes", [])
    for route in routes:
        if hasattr(route, "effective_route_contexts") and callable(route.effective_route_contexts):
            for ctx in route.effective_route_contexts():
                path = getattr(ctx, "path", "")
                if path.startswith("/api/v1/admin"):
                    dependant = getattr(ctx, "dependant", None)
                    if dependant is None or not _has_dependency(dependant, require_admin_aal2):
                        unprotected.append(path)
        else:
            path = getattr(route, "path", "")
            if path.startswith("/api/v1/admin"):
                dependant = getattr(route, "dependant", None)
                if dependant is None or not _has_dependency(dependant, require_admin_aal2):
                    unprotected.append(path)
    return unprotected
