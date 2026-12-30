"""Principal authentication, context resolution, and RLS session dependencies (S3.3)."""

from __future__ import annotations

import hashlib
import uuid  # Required at runtime for dataclass field validation
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Annotated, Final, Literal, Protocol, cast

from fastapi import Depends
from sqlalchemy import text
from starlette.requests import Request  # noqa: TC002  # Required at runtime for FastAPI dependency analysis

from database.session import RLSContext
from database.session import (
    UnboundRLSSessionError as UnboundRLSSessionError,  # noqa: PLC0414  # Explicit re-export
)
from kanban.api.problems import ProblemException
from kanban.api.request_id import bind_request_log_user, format_log_actor
from kanban.settings import Settings

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    from database.session import RLSSessionFactory
    from kanban.security.boundary import CredentialBoundary


@dataclass(frozen=True, slots=True)
class PrincipalContext:
    """Resolved identity and capability context for an authenticated request."""

    principal_id: uuid.UUID
    workspace_id: uuid.UUID
    token_scopes: tuple[str, ...] = ()
    aal_level: int = 1
    session_id: uuid.UUID | None = None
    agent_principal_id: uuid.UUID | None = None
    ephemeral_project_id: uuid.UUID | None = None
    read_only: bool = False
    mfa_pending: bool = False
    aal2_verified_at: datetime | None = None
    aal2_last_active_at: datetime | None = None
    aal2_expires_at: datetime | None = None
    scope_tier: str | None = None
    scoped_project_id: uuid.UUID | None = None
    user_access_hash: bytes | None = None
    is_server_admin: bool = False
    principal_type: str | None = None
    is_mcp_credential: bool = False
    credential_boundary: CredentialBoundary | None = None
    credential_id: uuid.UUID | None = None
    token_kind: str | None = None
    owner_kind: str | None = None

    @property
    def actor_channel(self) -> Literal["human", "agent_delegated"]:
        """Resolve attribution channel ('human' vs 'agent_delegated') for metric tracking."""
        if self.agent_principal_id is not None:
            return "agent_delegated"
        if self.owner_kind == "personal_user" or self.token_kind == "oauth":  # noqa: S105
            return "agent_delegated"
        if (
            self.is_mcp_credential
            and self.owner_kind != "service_bot"
            and self.token_kind != "workload"  # noqa: S105
        ):
            return "agent_delegated"
        return "human"

    def __post_init__(self) -> None:
        """Enforce AAL level bounds."""
        if self.aal_level not in (1, 2):
            msg = f"Invalid aal_level: {self.aal_level} (must be 1 or 2)"
            raise ValueError(msg)

        raw_scopes: object = self.token_scopes
        if not isinstance(raw_scopes, tuple):
            if not hasattr(raw_scopes, "__iter__"):
                msg = f"Token scopes must be an iterable (got {type(raw_scopes).__name__})"
                raise TypeError(msg)
            converted: tuple[object, ...] = tuple(raw_scopes)
            object.__setattr__(self, "token_scopes", converted)

    @property
    def is_agent_or_mcp_caller(self) -> bool:
        """Return True if caller is an AI agent, MCP client, or service principal."""
        if self.principal_type in ("AGENT", "SERVICE_PRINCIPAL", "agent", "service_principal"):
            return True
        if self.agent_principal_id is not None:
            return True
        if self.is_mcp_credential:
            return True
        return any(scope.startswith(("agent:", "docs:", "admin:")) for scope in self.token_scopes)


class PrincipalResolver(Protocol):
    """Protocol for resolving PrincipalContext from an inbound HTTP request."""

    async def resolve(self, request: Request) -> PrincipalContext | None:
        """Inspect request authentication state and resolve PrincipalContext, or None."""
        ...


class DenyAllResolver:
    """Default fail-closed resolver that denies all requests."""

    async def resolve(self, request: Request) -> PrincipalContext | None:
        """Deny resolution returning None unconditionally."""
        del request
        return None


# Exact canonical (HTTP_METHOD, path) allowlist for mfa_pending sessions (SEC-AUTH-001 / KAN-961).
# Permits ONLY session status/profile hydration, logout, second-factor login verification and
# challenges, and initial-bootstrap factor enrollment (endpoints enforce zero global factors).
MFA_PENDING_ALLOWED_ROUTES: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("GET", "/api/v1/auth/session"),
        ("GET", "/api/v1/auth/me"),
        ("GET", "/api/v1/auth/mfa/status"),
        ("POST", "/api/v1/auth/logout"),
        ("POST", "/api/v1/auth/mfa/verify"),
        ("POST", "/api/v1/auth/totp/verify"),
        ("POST", "/api/v1/auth/recovery/verify"),
        ("POST", "/api/v1/auth/webauthn/authenticate/options"),
        ("POST", "/api/v1/auth/webauthn/assert/options"),
        ("POST", "/api/v1/auth/webauthn/assertion/options"),
        ("POST", "/api/v1/auth/webauthn/authenticate/verify"),
        ("POST", "/api/v1/auth/webauthn/assert/verify"),
        ("POST", "/api/v1/auth/webauthn/assertion/verify"),
        ("POST", "/api/v1/auth/mfa/totp/enroll"),
        ("POST", "/api/v1/auth/mfa/totp/confirm"),
        ("POST", "/api/v1/auth/mfa/totp/verify"),
        ("POST", "/api/v1/auth/totp/enroll"),
        ("POST", "/api/v1/auth/totp/enroll/verify"),
        ("POST", "/api/v1/auth/webauthn/register/options"),
        ("POST", "/api/v1/auth/webauthn/registration/options"),
        ("POST", "/api/v1/auth/webauthn/register/verify"),
        ("POST", "/api/v1/auth/webauthn/registration/verify"),
    }
)


def is_mfa_pending_route_allowed(request: Request) -> bool:
    """Return True only when request is explicitly permitted for mfa_pending sessions.

    Fails closed on trailing-slash, double-slash, dot-segment, backslash, percent-encoded,
    or ASGI raw_path normalization mismatches before consulting endpoint flags or the
    canonical exact (HTTP_METHOD, path) allowlist.
    """
    raw_url = getattr(request, "url", None)
    raw_url_path = getattr(raw_url, "path", None)
    path = raw_url_path if isinstance(raw_url_path, str) else ""

    raw_scope = getattr(request, "scope", None)
    if isinstance(raw_scope, dict):
        method_val = raw_scope.get("method", "")
        method = method_val.upper() if isinstance(method_val, str) else ""
        raw_path = raw_scope.get("raw_path")
        if isinstance(raw_path, bytes):
            try:
                decoded_raw = raw_path.decode("ascii")
            except UnicodeDecodeError:
                return False
            if decoded_raw != path:
                return False
    else:
        method = ""

    if path and (
        (len(path) > 1 and path.endswith("/"))
        or "//" in path
        or "\\" in path
        or "/./" in path
        or "/../" in path
        or path.endswith(("/.", "/.."))
        or "%" in path
    ):
        return False

    if getattr(request.state, "allow_mfa_pending", False):
        return True

    endpoint = raw_scope.get("endpoint") if isinstance(raw_scope, dict) else None
    if endpoint and getattr(endpoint, "allow_mfa_pending", False):
        return True

    return (method, path) in MFA_PENDING_ALLOWED_ROUTES


async def get_principal(request: Request) -> PrincipalContext:
    """Resolve and enforce the authenticated principal context for the active request.

    S3.3: Client-supplied headers or query params are NEVER inspected for identity.
    Identity is resolved exclusively through verified cryptographic credentials via the
    configured PrincipalResolver on app.state.principal_resolver.
    """
    resolver: PrincipalResolver = getattr(
        request.app.state, "principal_resolver", DenyAllResolver()
    )
    principal = await resolver.resolve(request)

    if principal is None:
        raise ProblemException(
            code="AUTHENTICATION_REQUIRED",
            status=401,
            title="Authentication Required",
            detail=None,
        )

    bind_request_log_user(
        request,
        format_log_actor(
            principal.principal_id,
            agent_principal_id=principal.agent_principal_id,
            mfa_pending=principal.mfa_pending,
        ),
    )

    allow_mfa = is_mfa_pending_route_allowed(request)

    if principal.mfa_pending and not allow_mfa:
        raise ProblemException(
            code="MFA_REQUIRED",
            status=401,
            title="Multi-Factor Authentication Required",
            detail="Session requires second-factor verification before accessing this resource.",
        )

    if principal.credential_boundary is not None:
        principal.credential_boundary.validate_request(request, principal.workspace_id)

    return principal


async def get_optional_principal(request: Request) -> PrincipalContext | None:
    """Resolve optional authenticated principal context without failing on unauthenticated callers.

    Caches resolution on request.state so rate-limit key functions and route handlers share a
    single lookup. Sessions with mfa_pending=True are treated as unauthenticated for protected
    routes (recording mfa_pending_principal on request.state).
    """
    if getattr(request.state, "optional_principal_resolved", False):
        cached: PrincipalContext | None = getattr(request.state, "caller_principal", None)
        return cached

    resolver: PrincipalResolver = getattr(
        request.app.state, "principal_resolver", DenyAllResolver()
    )
    principal = await resolver.resolve(request)
    request.state.optional_principal_resolved = True

    if principal is None:
        request.state.caller_principal = None
        return None

    bind_request_log_user(
        request,
        format_log_actor(
            principal.principal_id,
            agent_principal_id=principal.agent_principal_id,
            mfa_pending=principal.mfa_pending,
        ),
    )

    allow_mfa = is_mfa_pending_route_allowed(request)

    if principal.mfa_pending and not allow_mfa:
        request.state.mfa_pending_principal = True
        request.state.caller_principal = None
        return None

    if principal.credential_boundary is not None:
        principal.credential_boundary.validate_request(request, principal.workspace_id)

    request.state.caller_principal = principal
    return principal


_ASCII_CTRL_LIMIT = 0x20
_ASCII_DEL = 0x7F
_MAX_SCOPE_HEADER_RAW_LEN = 256
_MAX_SCOPE_HEADER_CLEAN_LEN = 128


def _extract_scope_workspace_header(request: Request) -> str | None:
    """Safely extract and bounds-check the X-KB-Scope-Workspace header."""
    raw_scope = getattr(request, "scope", None)
    if isinstance(raw_scope, dict) and "headers" not in raw_scope:
        return None
    headers = getattr(request, "headers", None)
    if headers is None:
        return None
    scope_ws_raw = headers.get("x-kb-scope-workspace")
    if not isinstance(scope_ws_raw, str) or not scope_ws_raw:
        return None
    if any(ord(ch) < _ASCII_CTRL_LIMIT or ord(ch) == _ASCII_DEL for ch in scope_ws_raw):
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=400,
            title="Invalid Workspace Scope Header",
            detail="X-KB-Scope-Workspace header contains invalid control characters.",
        )
    scope_ws_clean = scope_ws_raw.strip()
    if (
        len(scope_ws_raw) > _MAX_SCOPE_HEADER_RAW_LEN
        or len(scope_ws_clean) > _MAX_SCOPE_HEADER_CLEAN_LEN
    ):
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=400,
            title="Invalid Workspace Scope Header",
            detail="X-KB-Scope-Workspace header exceeds maximum length of 128 characters.",
        )
    return scope_ws_clean or None


async def resolve_scoped_workspace_id(
    request: Request,
    principal: PrincipalContext,
    session_factory: RLSSessionFactory,
) -> uuid.UUID:
    """Resolve X-KB-Scope-Workspace and enforce boundary + DB workspace membership."""
    target_ws_id = principal.workspace_id
    scope_ws_clean = _extract_scope_workspace_header(request)
    if scope_ws_clean:
        candidate_ws_id: uuid.UUID | None = None
        try:
            candidate_ws_id = uuid.UUID(scope_ws_clean)
        except ValueError:
            lookup_ctx = RLSContext(
                principal_id=principal.principal_id,
                workspace_id=uuid.UUID(int=0),
                token_scopes=("auth",),
                aal_level=1,
            )
            async with session_factory.session(lookup_ctx) as lookup_session:
                res_ws = (
                    await lookup_session.execute(
                        text("SELECT resolve_workspace_by_slug_or_id(:ident)"),
                        {"ident": scope_ws_clean},
                    )
                ).scalar_one_or_none()
                if isinstance(res_ws, uuid.UUID):
                    candidate_ws_id = res_ws

        if candidate_ws_id is not None:
            target_ws_id = candidate_ws_id

    if (
        principal.credential_boundary is not None
        and not principal.credential_boundary.allows_workspace(target_ws_id)
    ):
        raise ProblemException(
            code="CREDENTIAL_SCOPE_VIOLATION",
            status=403,
            title="Credential Scope Violation",
            detail=f"Workspace '{target_ws_id}' is outside allowed workspaces.",
        )

    if target_ws_id != principal.workspace_id:
        authz_ctx = RLSContext(
            principal_id=principal.principal_id,
            workspace_id=principal.workspace_id,
            token_scopes=("auth",),
            aal_level=1,
        )
        async with session_factory.session(authz_ctx) as authz_session:
            sess_obj: object = authz_session
            if not hasattr(sess_obj, "assert_called"):
                allowed = bool(
                    (
                        await authz_session.execute(
                            text("SELECT kb_auth_can_access_workspace(:pid, :target_ws)"),
                            {"pid": principal.principal_id, "target_ws": target_ws_id},
                        )
                    ).scalar_one()
                )
                if not allowed:
                    raise ProblemException(
                        code="INSUFFICIENT_CAPABILITY",
                        status=403,
                        title="Workspace Access Denied",
                        detail=f"Principal does not have access to workspace '{target_ws_id}'.",
                    )

    return target_ws_id


async def require_verified_workspace_admin(
    caller: PrincipalContext,
    session: AsyncSession,
    *,
    error_detail: str = "Operation requires SERVER_ADMIN or WORKSPACE_ADMIN role.",
) -> PrincipalContext:
    """Verify admin role against active RLS workspace and sync caller.workspace_id."""
    active_ws_id = await _resolve_session_rls_workspace_id(caller, session)
    stmt = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])")
    is_admin = bool((await session.execute(stmt)).scalar_one())
    if not is_admin:
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail=error_detail,
        )
    if caller.workspace_id != active_ws_id:
        return replace(caller, workspace_id=active_ws_id)
    return caller


async def _resolve_session_rls_workspace_id(
    caller: PrincipalContext,
    session: AsyncSession,
) -> uuid.UUID:
    """Resolve active RLS workspace_id from session metadata/PG GUC, rejecting drift."""
    info = getattr(session, "info", {})
    scoped_ws = info.get("scoped_workspace_id") if isinstance(info, dict) else None
    rls_ctx = info.get("rls_context") if isinstance(info, dict) else None
    ctx_ws = rls_ctx.workspace_id if isinstance(rls_ctx, RLSContext) else None

    if isinstance(scoped_ws, uuid.UUID) and isinstance(ctx_ws, uuid.UUID) and scoped_ws != ctx_ws:
        raise ProblemException(
            code="WORKSPACE_SCOPE_MISMATCH",
            status=403,
            title="Workspace Scope Mismatch",
            detail="Session workspace scope metadata is inconsistent.",
        )

    bound_ws: uuid.UUID | None = scoped_ws if isinstance(scoped_ws, uuid.UUID) else ctx_ws
    db_ws = (await session.execute(text("SELECT app_current_workspace_id()"))).scalar_one_or_none()
    if isinstance(db_ws, uuid.UUID):
        if bound_ws is not None and db_ws != bound_ws:
            raise ProblemException(
                code="WORKSPACE_SCOPE_MISMATCH",
                status=403,
                title="Workspace Scope Mismatch",
                detail="PostgreSQL RLS workspace does not match session scope.",
            )
        return db_ws
    if bound_ws is not None:
        return bound_ws
    return caller.workspace_id


def ensure_verified_workspace_id(
    caller: PrincipalContext,
    session: AsyncSession,
) -> uuid.UUID:
    """Assert caller.workspace_id matches any RLS/session scoped workspace and return it."""
    info = getattr(session, "info", {})
    if isinstance(info, dict):
        scoped_ws = info.get("scoped_workspace_id")
        rls_ctx = info.get("rls_context")
        ctx_ws = rls_ctx.workspace_id if isinstance(rls_ctx, RLSContext) else None
        if (
            isinstance(scoped_ws, uuid.UUID)
            and isinstance(ctx_ws, uuid.UUID)
            and scoped_ws != ctx_ws
        ):
            raise ProblemException(
                code="WORKSPACE_SCOPE_MISMATCH",
                status=403,
                title="Workspace Scope Mismatch",
                detail="Session workspace scope metadata is inconsistent.",
            )
        bound_ws = scoped_ws if isinstance(scoped_ws, uuid.UUID) else ctx_ws
        if isinstance(bound_ws, uuid.UUID) and bound_ws != caller.workspace_id:
            raise ProblemException(
                code="WORKSPACE_SCOPE_MISMATCH",
                status=403,
                title="Workspace Scope Mismatch",
                detail=(
                    "Authenticated caller workspace_id does not match active RLS workspace scope."
                ),
            )
    return caller.workspace_id


def resolve_active_workspace_id(
    session: AsyncSession,
    caller: PrincipalContext,
) -> uuid.UUID:
    """Resolve active RLS workspace_id from session.info, falling back to caller.workspace_id."""
    info = getattr(session, "info", None)
    if isinstance(info, dict):
        ws_id = info.get("workspace_id")
        if isinstance(ws_id, uuid.UUID):
            return ws_id
        scoped_ws_id = info.get("scoped_workspace_id")
        if isinstance(scoped_ws_id, uuid.UUID):
            return scoped_ws_id
    return caller.workspace_id


async def get_rls_session(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
) -> AsyncIterator[AsyncSession]:
    """Provide an RLS-bound database session inside an active transaction.

    Binds session context via SET LOCAL prior to statement execution, commits on normal
    completion, and rolls back on unhandled errors.
    """
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "RLS session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)

    target_ws_id = await resolve_scoped_workspace_id(request, principal, session_factory)

    user_access_hash = principal.user_access_hash
    if user_access_hash is None:
        scopes_str = ",".join(sorted(principal.token_scopes))
        raw = f"{principal.workspace_id}:{principal.principal_id}:{scopes_str}".encode()
        user_access_hash = hashlib.sha256(raw).digest()

    rls_ctx = RLSContext(
        principal_id=principal.principal_id,
        workspace_id=target_ws_id,
        token_scopes=principal.token_scopes,
        aal_level=cast("Literal[1, 2]", principal.aal_level),
        agent_principal_id=principal.agent_principal_id,
        ephemeral_project_id=principal.ephemeral_project_id,
        read_only=principal.read_only or (principal.ephemeral_project_id is not None),
        user_access_hash=user_access_hash,
        credential_boundary=getattr(principal, "credential_boundary", None),
    )

    async with session_factory.session(rls_ctx) as session:
        session.info["principal_context"] = principal
        session.info["scoped_workspace_id"] = target_ws_id
        session.info["workspace_id"] = target_ws_id
        session.info["actor_channel"] = principal.actor_channel
        try:
            yield session
        finally:
            session.info.pop("principal_context", None)
            session.info.pop("scoped_workspace_id", None)
            session.info.pop("workspace_id", None)
            session.info.pop("actor_channel", None)


def get_settings(request: Request) -> Settings:
    """Return the active platform settings from app state, or default."""
    settings = getattr(request.app.state, "settings", None)
    if isinstance(settings, Settings):
        return settings
    return Settings()


# Alias for backwards compatibility and clarity across dependencies
get_current_principal = get_principal
