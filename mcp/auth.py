# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""MCP authentication middleware, surface prefix validation, and tool scoping (KB-P4-02a)."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response

from kanban.api.request_id import (
    format_log_actor,
    register_mcp_key_revocation_listener,
    reset_log_user,
    set_log_user,
)
from kanban.security.lemmas.primitives import CredentialBoundary
from mcp.errors import KbMcpError, McpErrorCode
from mcp.jwks_cache import JwksKeyCache
from mcp.metadata import (
    DEV_LOOPBACK_HOSTS,
    UntrustedHostError,
    extract_validated_request_origin,
    is_authority_allowlisted,
    is_production_mode,
    is_trusted_proxy_scope,
    parse_allowed_hosts,
)
from mcp.registry import Surface
from mcp.settings import McpSettings

if TYPE_CHECKING:
    from collections.abc import Callable

    from joserfc.jwk import ECKey
    from starlette.types import ASGIApp, Receive, Scope, Send

    from mcp.internal_client import KanbanApiClient
    from mcp.scoping import ConnectionScope

__all__ = [
    "DEFAULT_CACHE_TTL_S",
    "MAX_CACHE_ENTRIES",
    "RESERVED_EPHEMERAL_PREFIX",
    "RESERVED_VALIDATION_PREFIX",
    "SCOPE_REQUIREMENTS",
    "SURFACE_PREFIXES",
    "IntrospectionCache",
    "McpAuthContext",
    "McpAuthMiddleware",
    "hash_mcp_api_key",
    "resolve_introspect_path",
    "set_tool_scope_requirements",
]

_logger: Final[logging.Logger] = logging.getLogger(__name__)

SURFACE_PREFIXES: Final[dict[Surface, str]] = {
    Surface.AGENT: "kb_agt_",
    Surface.DOCS: "kb_doc_",
    Surface.ADMIN: "kb_adm_",
}

RESERVED_EPHEMERAL_PREFIX: Final[str] = "kb_agt_eph_"
RESERVED_VALIDATION_PREFIX: Final[str] = "kb_agt_val_"

DEFAULT_CACHE_TTL_S: Final[float] = 15.0
MAX_CACHE_ENTRIES: Final[int] = 5000
_MIN_AAL_LEVEL: Final[int] = 1
_MAX_AAL_LEVEL: Final[int] = 3
_UNTRUSTED_CLIENT_AUTH_HEADERS: Final[frozenset[bytes]] = frozenset(
    {b"x-kb-subject-token", b"x-kb-aal-level", b"x-kb-scopes"}
)

SCOPE_REQUIREMENTS: Final[dict[str, frozenset[str]]] = {
    # Agent surface tools
    "ping_agent": frozenset({"agent:read"}),
    "kanban_validation_ping": frozenset({"agent:read"}),
    "search_tickets": frozenset({"agent:read"}),
    "read_ticket": frozenset({"agent:read"}),
    "create_ticket": frozenset({"agent:write"}),
    "update_ticket": frozenset({"agent:write"}),
    "begin_work": frozenset({"agent:write"}),
    "transition_ticket": frozenset({"agent:write"}),
    "complete_work": frozenset({"agent:write"}),
    "add_comment": frozenset({"agent:write"}),
    "link_objects": frozenset({"agent:write"}),
    "update_workpad": frozenset({"agent:write"}),
    "test_agent_write": frozenset({"agent:write"}),
    # Docs surface tools
    "search": frozenset({"docs:read"}),
    "create": frozenset({"docs:write"}),
    "update": frozenset({"docs:write"}),
    "ping_docs": frozenset({"docs:read"}),
    "search_docs": frozenset({"docs:read"}),
    "search_knowledge": frozenset({"docs:read"}),
    "read_doc": frozenset({"docs:read"}),
    "create_doc": frozenset({"docs:write"}),
    "update_doc": frozenset({"docs:write"}),
    "upsert_doc": frozenset({"docs:write"}),
    "manage_stickies": frozenset({"docs:write"}),
    "promote_sticky_to_doc": frozenset({"docs:write"}),
    "link_knowledge": frozenset({"docs:write"}),
    # Admin surface tools
    "configure_workspace": frozenset({"admin:read"}),
    "manage_auth_cards": frozenset({"admin:read"}),
    "manage_principals_and_groups": frozenset({"admin:read"}),
    "manage_access_policies": frozenset({"admin:read"}),
    "architect_project": frozenset({"admin:read"}),
    "manage_cycles_and_modules": frozenset({"admin:read"}),
    "manage_custom_fields_and_scripts": frozenset({"admin:read"}),
    "manage_workflow_interceptors": frozenset({"admin:read"}),
    "audit_links": frozenset({"admin:read"}),
    "override_ticket_provenance": frozenset({"admin:write"}),
    "audit_and_purge_object_links": frozenset({"admin:read"}),
    "manage_ai_and_agent_runners": frozenset({"admin:read"}),
    "destructive_lifecycle": frozenset({"admin:destructive"}),
    "test_admin_destructive": frozenset({"admin:destructive"}),
}


_DEFAULT_INTROSPECT_PATH: Final[str] = "/internal/v1/mcp/introspect"
_HMAC_INTROSPECT_PATH: Final[str] = "/api/v1/internal/mcp/introspect"


def resolve_introspect_path(client: object) -> str:
    """Return the allowlisted introspection path for the client's transport mode.

    ``internal_hmac`` clients reach kanban-api over app_net at the /api/v1-mounted internal
    route; every other mode keeps the dispatcher-routed /internal/v1 path.
    """
    candidate = getattr(client, "introspect_path", None)
    if candidate == _HMAC_INTROSPECT_PATH:
        return _HMAC_INTROSPECT_PATH
    return _DEFAULT_INTROSPECT_PATH


def set_tool_scope_requirements(tool_name: str, scopes: frozenset[str] | set[str]) -> None:
    """Register or update required scopes for an MCP tool."""
    SCOPE_REQUIREMENTS[tool_name] = frozenset(scopes)


def hash_mcp_api_key(token: str) -> bytes:
    """Compute SHA-256 digest of plaintext token."""
    return hashlib.sha256(token.encode("ascii")).digest()


@dataclass(frozen=True, slots=True)
class McpAuthContext:
    """Authenticated MCP identity context stored in request state."""

    token: str
    token_sha256: bytes
    surface: Surface
    scopes: frozenset[str]
    principal_id: str | None = None
    workspace_id: str | None = None
    token_kind: str | None = "api_key"  # noqa: S105
    agent_principal_id: str | None = None
    project_id: str | None = None
    execution_id: str | None = None
    allowed_tools: frozenset[str] | None = None
    calls_used: int | None = None
    max_calls: int | None = None
    workspace_slug: str | None = None
    scope_tier: str | None = None
    owner_kind: str | None = None
    allowed_projects: list[str] | None = None
    allowed_project_keys: list[str] | None = None
    allowed_workspace_ids: list[str] | None = None
    allowed_project_ids: list[str] | None = None
    capability_mask: int = 255
    allowed_cidrs: list[str] | None = None
    disabled_tools: frozenset[str] | None = None
    aal_level: int = 1
    read_only: bool = False
    credential_boundary: Any | None = None


class IntrospectionCache:
    """Thread-safe LRU cache for positive token introspection results (15s TTL)."""

    def __init__(
        self,
        *,
        max_entries: int = MAX_CACHE_ENTRIES,
        default_ttl_s: float = DEFAULT_CACHE_TTL_S,
        time_provider: Callable[[], float] = time.time,
    ) -> None:
        """Initialize positive introspection cache."""
        self._max_entries: Final[int] = max_entries
        self._default_ttl_s: Final[float] = default_ttl_s
        self._time_provider: Final[Callable[[], float]] = time_provider
        self._entries: OrderedDict[tuple[str, bytes], tuple[float, dict[str, Any]]] = OrderedDict()

    def get(self, surface: str, digest: bytes) -> dict[str, Any] | None:
        """Retrieve active cached introspection dictionary if unexpired."""
        key = (surface, digest)
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, result = entry
        now = self._time_provider()
        if now > expires_at:
            self._entries.pop(key, None)
            return None
        self._entries.move_to_end(key)
        return result

    def set(
        self,
        surface: str,
        digest: bytes,
        result: dict[str, Any],
        ttl_s: float | None = None,
    ) -> None:
        """Cache positive active introspection result for TTL seconds (default 15s)."""
        key = (surface, digest)
        ttl = ttl_s if ttl_s is not None else self._default_ttl_s
        now = self._time_provider()
        expires_at = now + ttl

        if len(self._entries) >= self._max_entries and key not in self._entries:
            self._entries.popitem(last=False)

        self._entries[key] = (expires_at, result)

    def invalidate(self, surface: str, digest: bytes) -> None:
        """Evict a specific entry from the cache."""
        self._entries.pop((surface, digest), None)

    def evict_by_key_id(self, key_id: str | uuid.UUID) -> int:
        """Immediately evict all cached introspection entries matching key_id."""
        target_str = str(key_id)
        to_evict = [
            k
            for k, (_, res) in self._entries.items()
            if str(res.get("key_id", "")) == target_str or str(res.get("id", "")) == target_str
        ]
        for k in to_evict:
            self._entries.pop(k, None)
        return len(to_evict)

    def clear(self) -> None:
        """Clear all cached introspection entries."""
        self._entries.clear()


_global_cache: IntrospectionCache | None = None


def get_default_cache() -> IntrospectionCache:
    """Retrieve or construct the process-level introspection cache."""
    global _global_cache  # noqa: PLW0603
    if _global_cache is None:
        _global_cache = IntrospectionCache()
    return _global_cache


register_mcp_key_revocation_listener(lambda key_id: get_default_cache().evict_by_key_id(key_id))


def _non_uuid_upper_keys(values: list[str] | None) -> frozenset[str]:
    """Extract canonical uppercase non-UUID project keys from a list of project refs."""
    if not values:
        return frozenset()
    out: set[str] = set()
    for val in values:
        cleaned = str(val).strip()
        if not cleaned:
            continue
        try:
            uuid.UUID(cleaned)
        except ValueError:
            out.add(cleaned.upper())
    return frozenset(out)


class McpAuthMiddleware:
    """ASGI middleware enforcing Bearer tokens, surface prefixes, and introspection."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        surface: Surface | None = None,
        internal_client: KanbanApiClient | None = None,
        settings: McpSettings | None = None,
        cache: IntrospectionCache | None = None,
    ) -> None:
        """Initialize middleware with target surface and internal API client."""
        self.app: Final[ASGIApp] = app
        self.surface: Final[Surface | None] = surface
        self.internal_client: Final[KanbanApiClient | None] = internal_client
        self.settings: Final[McpSettings] = settings or McpSettings()
        if not self.settings.auth_enabled and is_production_mode(self.settings):
            msg = "auth_enabled=False is forbidden in production deployment modes"
            raise ValueError(msg)
        self.cache: Final[IntrospectionCache] = cache if cache is not None else get_default_cache()
        self._jwks_cache: JwksKeyCache | None = None

    def _resolve_internal_client(self, scope: Scope) -> KanbanApiClient | None:
        """Return configured internal client or the one published on app state."""
        if self.internal_client is not None:
            return self.internal_client
        app_state = scope.get("app", getattr(self.app, "state", None))
        client: KanbanApiClient | None = getattr(app_state, "internal_client", None)
        return client

    def _get_jwks_cache(self, client: KanbanApiClient | None) -> JwksKeyCache | None:
        """Return lazily-built kid-keyed JWKS cache when running zero-MASTER_KEK (internal_hmac)."""
        if self.settings.mode != "internal_hmac":
            return None
        if self._jwks_cache is None:
            if client is None:
                return None
            self._jwks_cache = JwksKeyCache(client.fetch_jwks)
        return self._jwks_cache

    async def _resolve_jwks_verification_key(
        self,
        token: str,
        client: KanbanApiClient | None,
    ) -> tuple[ECKey | None, bool]:
        """Resolve the ES256 public key for ``token`` via JWKS (``(key, jwks_mode_active)``).

        In internal_hmac mode the key MUST come from kanban-api's JWKS by ``kid``; any
        failure yields ``(None, True)`` which the caller treats as 401 (fail closed).
        """
        cache = self._get_jwks_cache(client)
        if cache is None:
            return None, self.settings.mode == "internal_hmac"
        from kanban.oauth.jwt import OAuthTokenError, peek_unverified_jwt_kid  # noqa: PLC0415

        try:
            kid = peek_unverified_jwt_kid(token)
        except OAuthTokenError:
            return None, True
        return await cache.get_key(kid), True

    def _resolve_surface(self, scope: Scope) -> Surface | None:
        """Resolve surface from explicit configuration or URL path."""
        path = scope.get("path", "")
        if path.startswith("/.well-known/"):
            return None

        if self.surface is not None:
            return self.surface

        if "/mcp/docs" in path:
            return Surface.DOCS
        if "/mcp/admin" in path:
            return Surface.ADMIN
        if "/mcp/agent" in path or path == "/mcp" or path.startswith("/mcp/"):
            return Surface.AGENT
        return None

    def _is_trusted_proxy_peer(self, scope: Scope | None) -> bool:
        """Return True only when ASGI peer IP matches explicitly configured trusted proxies."""
        return is_trusted_proxy_scope(scope, settings=self.settings)

    def _resolve_jwt_expected_origin(
        self,
        *,
        headers: Headers | None = None,
        scope: Scope | None = None,
    ) -> str:
        """Resolve canonical non-empty origin for JWT issuer and audience validation."""
        from mcp.metadata import resolve_configured_origin_for_request  # noqa: PLC0415

        default_scheme = str(scope.get("scheme", "https")) if scope else "https"
        configured_origin, _ = resolve_configured_origin_for_request(
            headers=headers,
            scope=scope,
            settings=self.settings,
            default_scheme=default_scheme,
        )
        if configured_origin is not None:
            return configured_origin

        fallback = self.settings.kanban_api_base_url.strip().rstrip("/") or "https://127.0.0.1:8443"
        if headers is None:
            return fallback

        trust_fwd = self._is_trusted_proxy_peer(scope)
        default_scheme = str(scope.get("scheme", "http")) if scope else "http"
        try:
            origin, canonical_host, port, authority, _ = extract_validated_request_origin(
                headers=headers,
                default_scheme=default_scheme,
                trust_fwd=trust_fwd,
            )
        except UntrustedHostError:
            return fallback

        allowed_hosts = parse_allowed_hosts(self.settings)
        is_prod = is_production_mode(self.settings)
        configured_origins = {o.strip().rstrip("/").lower() for o in self.settings.allowed_origins}
        api_netloc = urlsplit(fallback).netloc.lower()

        if (
            is_authority_allowlisted(
                canonical_host,
                port,
                allowed_hosts=allowed_hosts,
                is_production=is_prod,
            )
            or origin.lower() in configured_origins
            or (api_netloc and authority.lower() == api_netloc)
        ):
            return origin
        return fallback

    @staticmethod
    def _extract_surface_from_resource_url(resource_url: str) -> str | None:
        """Extract surface ('agent', 'docs', 'admin') from an OAuth audience URL."""
        path = (urlsplit(resource_url.strip().rstrip("/")).path or "").rstrip("/")
        if not path.startswith("/"):
            path = "/" + path
        idx = path.find("/mcp")
        if idx == -1:
            return None
        subpath = path[idx + len("/mcp") :].strip("/")
        segments = [s for s in subpath.split("/") if s]
        if not segments:
            return "agent"
        if segments[0] in ("agent", "docs", "admin"):
            surf = segments[0]
            rest = segments[1:]
        else:
            surf = "agent"
            rest = segments
        if rest and not (rest[0] == "w" and len(rest) >= 2):  # noqa: PLR2004
            return None
        return surf

    def _validate_bearer_jwt(  # noqa: PLR0911, PLR0913
        self,
        token: str,
        surface: Surface,
        *,
        req_scope: ConnectionScope | None,
        headers: Headers | None,
        scope: Scope | None,
        verification_key: ECKey | None = None,
    ) -> tuple[dict[str, Any] | None, Response | None]:
        """Validate JWT signature, non-empty issuer, audience URL, surface, and workload JTI."""
        from kanban.oauth.jwt import OAuthTokenError, verify_access_token  # noqa: PLC0415

        expected_origin = self._resolve_jwt_expected_origin(headers=headers, scope=scope)
        try:
            jwt_claims = verify_access_token(
                token,
                expected_issuer=expected_origin,
                require_issuer=True,
                require_audience=True,
                verification_key=verification_key,
            )
        except OAuthTokenError as exc:
            if exc.code == "SURFACE_KEY_MISMATCH":
                return None, JSONResponse({"error": "SURFACE_KEY_MISMATCH"}, status_code=403)
            return None, self._unauthorized_response(
                surface, req_scope=req_scope, headers=headers, scope=scope
            )

        token_surf = jwt_claims.get("surface")
        if token_surf != surface.value:
            return None, JSONResponse({"error": "SURFACE_KEY_MISMATCH"}, status_code=403)

        if jwt_claims.get("token_kind") == "workload":
            if token_surf not in ("agent", "docs"):
                return None, JSONResponse({"error": "SURFACE_KEY_MISMATCH"}, status_code=403)
            expected_surface_url = f"{expected_origin}/mcp/{surface.value}"
            aud_val = str(jwt_claims.get("aud") or "").strip().rstrip("/")
            if aud_val != expected_surface_url:
                return None, JSONResponse({"error": "SURFACE_KEY_MISMATCH"}, status_code=403)
            jti_raw = jwt_claims.get("jti")
            try:
                uuid.UUID(str(jti_raw or ""))
            except ValueError:
                return None, self._unauthorized_response(
                    surface, req_scope=req_scope, headers=headers, scope=scope
                )
            return jwt_claims, None

        aud_val = str(jwt_claims.get("aud") or "").strip().rstrip("/")
        aud_surface = self._extract_surface_from_resource_url(aud_val)

        if aud_surface != surface.value:
            return None, JSONResponse({"error": "SURFACE_KEY_MISMATCH"}, status_code=403)

        return jwt_claims, None

    def _resolve_unauthorized_base_url(
        self,
        headers: Headers | None,
        scope: Scope | None,
    ) -> str | None:
        """Resolve safe resource_metadata base URL for 401 challenges (None if untrusted)."""
        from mcp.metadata import resolve_configured_origin_for_request  # noqa: PLC0415

        default_scheme = str(scope.get("scheme", "https")) if scope else "https"
        configured, _ = resolve_configured_origin_for_request(
            headers=headers,
            scope=scope,
            settings=self.settings,
            default_scheme=default_scheme,
        )
        if configured is not None:
            return configured

        is_prod = is_production_mode(self.settings)
        if headers is None or len(headers) == 0:
            return None if is_prod else (self.settings.kanban_api_base_url.rstrip("/") or None)

        trust_fwd = self._is_trusted_proxy_peer(scope)
        default_scheme = str(scope.get("scheme", "https")) if scope else "https"
        try:
            origin, canonical_host, port, _, used_xfh = extract_validated_request_origin(
                headers=headers,
                default_scheme=default_scheme,
                trust_fwd=trust_fwd,
            )
        except UntrustedHostError:
            return None

        allowed_hosts = parse_allowed_hosts(self.settings)
        if (canonical_host, port) in allowed_hosts or (canonical_host, None) in allowed_hosts:
            return origin
        if not is_prod and canonical_host in DEV_LOOPBACK_HOSTS:
            return (
                origin
                if (used_xfh and trust_fwd)
                else (self.settings.kanban_api_base_url.rstrip("/") or origin)
            )
        return None

    def _unauthorized_response(
        self,
        surface: Surface,
        req_scope: ConnectionScope | None = None,
        headers: Headers | None = None,
        scope: Scope | None = None,
    ) -> Response:
        """Return 401 with WWW-Authenticate header carrying safe protected-resource metadata."""
        base_url = self._resolve_unauthorized_base_url(headers, scope)
        if base_url is not None:
            metadata_url = f"{base_url}/.well-known/oauth-protected-resource/mcp/{surface.value}"
            if req_scope and getattr(req_scope, "workspace_slug", None):
                metadata_url += f"/w/{req_scope.workspace_slug}"
                if getattr(req_scope, "project_key", None):
                    metadata_url += f"/p/{req_scope.project_key}"
            challenge = f'Bearer realm="kanban-mcp", resource_metadata="{metadata_url}"'
        else:
            metadata_url = "(omitted)"
            challenge = 'Bearer realm="kanban-mcp"'

        method = scope.get("method", "HTTP") if scope else "HTTP"
        path = scope.get("path", "/mcp") if scope else "/mcp"
        _logger.warning(
            "MCP 401 Unauthorized on %s %s (surface=%s, resource_metadata=%s)",
            method,
            path,
            surface.value,
            metadata_url,
        )
        return JSONResponse(
            {"error": "unauthorized", "message": "Bearer authentication required"},
            status_code=401,
            headers={"WWW-Authenticate": challenge},
        )

    async def __call__(  # noqa: C901, PLR0911, PLR0912, PLR0915
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        """Process ASGI request through authentication gate."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Unconditionally strip spoofable internal auth headers before any bypass or exit path.
        initial_headers = scope.get("headers")
        if initial_headers:
            scope["headers"] = [
                (k, v)
                for k, v in initial_headers
                if k.lower() not in _UNTRUSTED_CLIENT_AUTH_HEADERS
            ]

        if not self.settings.auth_enabled:
            await self.app(scope, receive, send)
            return

        surface = self._resolve_surface(scope)
        if surface is None:
            await self.app(scope, receive, send)
            return

        headers = Headers(raw=scope.get("headers", []))

        # Parse connection scope early to validate path and header constraints
        from mcp.scoping import (  # noqa: PLC0415
            intersect_key_and_connection_scope,
            parse_connection_scope,
        )

        try:
            req_scope = parse_connection_scope(scope.get("path", ""), headers)
        except KbMcpError as exc:
            status_code = 400
            err_resp: Response = JSONResponse(
                {"error": exc.code.value, "message": exc.message}, status_code=status_code
            )
            await err_resp(scope, receive, send)
            return

        auth_header = headers.get("authorization", "").strip()
        parts = auth_header.split(maxsplit=1)
        if len(parts) != 2 or parts[0].lower() != "bearer":  # noqa: PLR2004
            resp = self._unauthorized_response(
                surface, req_scope=req_scope, headers=headers, scope=scope
            )
            await resp(scope, receive, send)
            return

        token = parts[1].strip()
        if not token:
            resp = self._unauthorized_response(
                surface, req_scope=req_scope, headers=headers, scope=scope
            )
            await resp(scope, receive, send)
            return

        # Validation canary key reservation and surface check (KAN-556)
        is_validation_token = token.startswith(RESERVED_VALIDATION_PREFIX)
        if is_validation_token:
            if surface != Surface.AGENT:
                resp = JSONResponse({"error": "SURFACE_KEY_MISMATCH"}, status_code=403)
                await resp(scope, receive, send)
                return
        elif token.startswith(RESERVED_EPHEMERAL_PREFIX):
            if surface == Surface.ADMIN:
                resp = JSONResponse({"error": "SURFACE_KEY_MISMATCH"}, status_code=403)
                await resp(scope, receive, send)
                return
            # Allowed on agent and docs surfaces; bypass normal SURFACE_PREFIXES check
        else:
            # Local surface prefix pre-check before network call for kb_* API keys
            is_jwt = token.startswith("eyJ")
            if not is_jwt:
                expected_prefix = SURFACE_PREFIXES[surface]
                if not token.startswith(expected_prefix):
                    resp = JSONResponse({"error": "SURFACE_KEY_MISMATCH"}, status_code=403)
                    await resp(scope, receive, send)
                    return

        try:
            digest = hash_mcp_api_key(token)
        except UnicodeEncodeError:
            resp = self._unauthorized_response(
                surface, req_scope=req_scope, headers=headers, scope=scope
            )
            await resp(scope, receive, send)
            return

        # Validate JWT signature, issuer, audience URL, surface, and workload JTI
        # before cache lookup or /internal/v1/mcp/introspect (SEC-MCP-003).
        jwt_claims: dict[str, Any] | None = None
        if token.startswith("eyJ"):
            jwks_key, jwks_mode = await self._resolve_jwks_verification_key(
                token, self._resolve_internal_client(scope)
            )
            if jwks_mode and jwks_key is None:
                resp = self._unauthorized_response(
                    surface, req_scope=req_scope, headers=headers, scope=scope
                )
                await resp(scope, receive, send)
                return
            jwt_claims, jwt_err_resp = self._validate_bearer_jwt(
                token,
                surface,
                req_scope=req_scope,
                headers=headers,
                scope=scope,
                verification_key=jwks_key,
            )
            if jwt_err_resp is not None:
                await jwt_err_resp(scope, receive, send)
                return

        # Check positive introspection cache (bypassed for ephemeral and validation tokens)
        bypass_cache = token.startswith((RESERVED_EPHEMERAL_PREFIX, RESERVED_VALIDATION_PREFIX))
        intro_result = None if bypass_cache else self.cache.get(surface.value, digest)
        if intro_result is None:
            # Perform introspection call via internal_client
            client = self._resolve_internal_client(scope)

            if client is None:
                _logger.error("KanbanApiClient unavailable for MCP token introspection")
                err_resp = JSONResponse(
                    {
                        "error": "UPSTREAM_UNAVAILABLE",
                        "message": "Introspection client unavailable",
                    },
                    status_code=503,
                )
                await err_resp(scope, receive, send)
                return

            try:
                res_data = await client.internal_request(
                    "POST",
                    resolve_introspect_path(client),
                    json_data={"token": token, "surface": surface.value},
                )
            except KbMcpError as exc:
                if exc.code == McpErrorCode.SURFACE_KEY_MISMATCH:
                    resp = JSONResponse({"error": "SURFACE_KEY_MISMATCH"}, status_code=403)
                    await resp(scope, receive, send)
                    return
                resp = self._unauthorized_response(
                    surface, req_scope=req_scope, headers=headers, scope=scope
                )
                await resp(scope, receive, send)
                return
            except Exception:
                _logger.exception("Introspection request failed")
                resp = self._unauthorized_response(
                    surface, req_scope=req_scope, headers=headers, scope=scope
                )
                await resp(scope, receive, send)
                return

            if not isinstance(res_data, dict):
                resp = self._unauthorized_response(
                    surface, req_scope=req_scope, headers=headers, scope=scope
                )
                await resp(scope, receive, send)
                return

            if not res_data.get("active"):
                reason = res_data.get("reason")
                if reason == "SURFACE_KEY_MISMATCH":
                    resp = JSONResponse({"error": "SURFACE_KEY_MISMATCH"}, status_code=403)
                    await resp(scope, receive, send)
                    return
                if reason in ("EPHEMERAL_CALL_BUDGET_EXCEEDED", "VALIDATION_CALL_CAP_EXCEEDED"):
                    intro_result = res_data
                else:
                    resp = self._unauthorized_response(
                        surface, req_scope=req_scope, headers=headers, scope=scope
                    )
                    await resp(scope, receive, send)
                    return
            else:
                # Cache positive active result for 15s (NEVER cache ephemeral/validation tokens)
                if not bypass_cache:
                    cache_ttl = DEFAULT_CACHE_TTL_S
                    if jwt_claims is not None and "exp" in jwt_claims:
                        remaining = float(jwt_claims["exp"]) - time.time()
                        cache_ttl = max(0.0, min(DEFAULT_CACHE_TTL_S, remaining))
                    if cache_ttl > 0:
                        self.cache.set(surface.value, digest, res_data, ttl_s=cache_ttl)
                intro_result = res_data

        # Check CIDR restriction if configured on token (KB-SEC-05 Action 3, LEM_CIDR_FAIL_CLOSED)
        allowed_cidrs = intro_result.get("allowed_cidrs")
        if allowed_cidrs:
            from kanban.security.client_ip import resolve_client_ip  # noqa: PLC0415

            trusted_proxies = getattr(self.settings, "trusted_proxies", None)
            if not trusted_proxies:
                trusted_proxies = (
                    os.environ.get("KANBAN_TRUSTED_PROXIES")
                    or os.environ.get("KB_TRUSTED_PROXIES")
                    or "127.0.0.1/32,::1/128"
                )

            client_ip = resolve_client_ip(scope, trusted_proxies=trusted_proxies, bucket_ipv6=False)
            cidr_boundary = CredentialBoundary(
                allowed_cidrs=tuple(str(cidr_str) for cidr_str in allowed_cidrs)
            )
            if not cidr_boundary.allows_ip(client_ip):
                resp = JSONResponse(
                    {
                        "error": "KEY_CIDR_DENIED",
                        "message": (f"Client IP '{client_ip}' not allowed by key CIDR restriction"),
                    },
                    status_code=403,
                )
                await resp(scope, receive, send)
                return

        # Populate request state and forward validated token header
        raw_headers = list(scope.get("headers", []))
        # Strip untrusted client headers (X-KB-Subject-Token, X-KB-AAL-Level, X-KB-Scopes)
        # and inject the authenticated X-KB-Subject-Token only.
        token_bytes = token.encode("ascii")
        filtered_headers = [
            (k, v) for k, v in raw_headers if k.lower() not in _UNTRUSTED_CLIENT_AUTH_HEADERS
        ]
        filtered_headers.append((b"x-kb-subject-token", token_bytes))
        scope["headers"] = filtered_headers

        scopes_list = intro_result.get("scopes") or []
        allowed_tools_list = intro_result.get("allowed_tools")
        allowed_tools_set = (
            frozenset(allowed_tools_list) if allowed_tools_list is not None else None
        )
        disabled_tools_list = intro_result.get("disabled_tools")
        disabled_tools_set = frozenset(disabled_tools_list) if disabled_tools_list else frozenset()
        is_val = is_validation_token or intro_result.get("token_kind") == "validation"
        if is_val:
            token_kind = "validation"  # noqa: S105
            scopes_list = ["agent:read"]
            allowed_tools_set = frozenset({"kanban_validation_ping"})
            disabled_tools_set = frozenset()
        else:
            token_kind = (
                "ephemeral"
                if token.startswith(RESERVED_EPHEMERAL_PREFIX)
                else intro_result.get("token_kind", "api_key")
            )
        allowed_projects_raw = intro_result.get("allowed_projects")
        allowed_projects = (
            [str(p) for p in allowed_projects_raw]
            if isinstance(allowed_projects_raw, list)
            else None
        )
        allowed_project_keys_raw = intro_result.get("allowed_project_keys")
        allowed_project_keys = (
            [str(k) for k in allowed_project_keys_raw]
            if isinstance(allowed_project_keys_raw, list)
            else None
        )
        if is_val:
            aal = _MIN_AAL_LEVEL
        else:
            raw_aal = intro_result.get("aal_level", _MIN_AAL_LEVEL)
            aal = (
                raw_aal
                if (
                    isinstance(raw_aal, int)
                    and not isinstance(raw_aal, bool)
                    and _MIN_AAL_LEVEL <= raw_aal <= _MAX_AAL_LEVEL
                )
                else _MIN_AAL_LEVEL
            )
        cap_mask_raw = intro_result.get("capability_mask")
        cap_mask = 1 if is_val else (int(cap_mask_raw) if cap_mask_raw is not None else 255)
        read_only = bool(is_val or token_kind == "ephemeral")  # noqa: S105
        allowed_cidrs_tuple = tuple(str(c) for c in (allowed_cidrs or ()))

        ws_set: set[uuid.UUID] = set()
        if intro_result.get("allowed_workspace_ids"):
            for w in intro_result["allowed_workspace_ids"]:
                with contextlib.suppress(ValueError):
                    ws_set.add(w if isinstance(w, uuid.UUID) else uuid.UUID(str(w)))
        elif intro_result.get("workspace_id") and intro_result.get("scope_tier") in (
            "workspace",
            "project",
        ):
            with contextlib.suppress(ValueError):
                w_val = intro_result["workspace_id"]
                ws_set.add(w_val if isinstance(w_val, uuid.UUID) else uuid.UUID(str(w_val)))

        proj_set: set[uuid.UUID] = set()
        if intro_result.get("allowed_project_ids"):
            for p in intro_result["allowed_project_ids"]:
                with contextlib.suppress(ValueError):
                    proj_set.add(p if isinstance(p, uuid.UUID) else uuid.UUID(str(p)))
        elif intro_result.get("allowed_projects"):
            for p in intro_result["allowed_projects"]:
                with contextlib.suppress(ValueError):
                    proj_set.add(p if isinstance(p, uuid.UUID) else uuid.UUID(str(p)))
        if intro_result.get("project_id"):
            with contextlib.suppress(ValueError):
                p_val = intro_result["project_id"]
                proj_set.add(p_val if isinstance(p_val, uuid.UUID) else uuid.UUID(str(p_val)))

        exec_id_raw = intro_result.get("execution_id")
        exec_id: uuid.UUID | None = None
        if exec_id_raw:
            with contextlib.suppress(ValueError):
                exec_id = (
                    exec_id_raw
                    if isinstance(exec_id_raw, uuid.UUID)
                    else uuid.UUID(str(exec_id_raw))
                )

        is_eph = (
            token.startswith(RESERVED_EPHEMERAL_PREFIX)
            or intro_result.get("token_kind") == "ephemeral"
        )
        resolved_scope_tier = (
            "validation"
            if is_val
            else ("ephemeral" if is_eph else (intro_result.get("scope_tier") or "workspace"))
        )

        proj_key_set = _non_uuid_upper_keys(allowed_project_keys) or _non_uuid_upper_keys(
            allowed_projects
        )
        cred_boundary = CredentialBoundary(
            scope_tier=resolved_scope_tier,
            surface=surface.value,
            workspace_allowlist=frozenset(ws_set),
            project_allowlist=frozenset(proj_set),
            project_key_allowlist=proj_key_set,
            capability_mask=cap_mask,
            allowed_tools=allowed_tools_set,
            allowed_cidrs=allowed_cidrs_tuple,
            execution_id=exec_id,
            has_aal2_provenance=(
                surface == Surface.ADMIN and intro_result.get("token_kind") == "api_key"
            ),
        )

        auth_context = McpAuthContext(
            token=token,
            token_sha256=digest,
            surface=surface,
            scopes=frozenset(str(s) for s in scopes_list),
            principal_id=intro_result.get("principal_id"),
            workspace_id=intro_result.get("workspace_id"),
            token_kind=token_kind,
            aal_level=aal,
            agent_principal_id=intro_result.get("agent_principal_id"),
            project_id=intro_result.get("project_id"),
            execution_id=intro_result.get("execution_id"),
            allowed_tools=allowed_tools_set,
            disabled_tools=disabled_tools_set,
            calls_used=intro_result.get("calls_used"),
            max_calls=intro_result.get("max_calls"),
            workspace_slug=intro_result.get("workspace_slug"),
            scope_tier=intro_result.get("scope_tier"),
            owner_kind=intro_result.get("owner_kind"),
            allowed_projects=allowed_projects,
            allowed_project_keys=allowed_project_keys,
            allowed_workspace_ids=(
                [str(w) for w in intro_result["allowed_workspace_ids"]]
                if intro_result.get("allowed_workspace_ids")
                else None
            ),
            allowed_project_ids=(
                [str(p) for p in intro_result["allowed_project_ids"]]
                if intro_result.get("allowed_project_ids")
                else None
            ),
            capability_mask=cap_mask,
            allowed_cidrs=allowed_cidrs,
            read_only=read_only,
            credential_boundary=cred_boundary,
        )

        mcp_actor = format_log_actor(
            auth_context.principal_id,
            agent_principal_id=auth_context.agent_principal_id,
        )
        user_ctx_token = set_log_user(mcp_actor)
        try:
            try:
                effective_scope = intersect_key_and_connection_scope(auth_context, req_scope)
            except KbMcpError as exc:
                status_code = 403 if exc.code == McpErrorCode.KEY_SCOPE_VIOLATION else 400
                _logger.warning(
                    "MCP %d %s on %s %s (surface=%s, tier=%s, key_ws=%s, req_ws=%s, proj=%s): %s",
                    status_code,
                    exc.code.value,
                    scope.get("method", "HTTP"),
                    scope.get("path", "/mcp"),
                    surface.value,
                    auth_context.scope_tier,
                    auth_context.workspace_slug or auth_context.workspace_id,
                    req_scope.workspace_slug,
                    req_scope.project_key,
                    exc.message,
                )
                payload: dict[str, Any] = {"error": exc.code.value, "message": exc.message}
                if exc.extra:
                    payload.update(exc.extra)
                if exc.hint:
                    payload["hint"] = exc.hint
                resp = JSONResponse(payload, status_code=status_code)
                await resp(scope, receive, send)
                return

            state = scope.setdefault("state", {})
            state["mcp_auth"] = auth_context
            state["mcp_scopes"] = auth_context.scopes
            state["mcp_token_sha256"] = digest
            state["connection_scope"] = effective_scope
            state["log_user"] = mcp_actor

            await self.app(scope, receive, send)
        finally:
            reset_log_user(user_ctx_token)
