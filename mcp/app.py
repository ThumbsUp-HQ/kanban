# Copyright 2026 Kanban Platform Contributors
"""Starlette ASGI application factory mounting isolated MCP surfaces."""

from __future__ import annotations

import time
from collections import OrderedDict, deque
from typing import TYPE_CHECKING, Final

from starlette.applications import Starlette
from starlette.routing import Mount, Route

from kanban.logging import configure_logging
from kanban.security.ratelimit.base import RateLimitDecision, RateLimiter, RateLimitPolicy
from mcp.auth import McpAuthMiddleware
from mcp.internal_client import KanbanApiClient
from mcp.metadata import protected_resource_metadata_endpoint
from mcp.protocol import InMemorySessionStore, McpProtocolHandler
from mcp.registry import Surface, ToolRegistry
from mcp.settings import McpSettings
from mcp.surfaces.admin import build_admin_registry
from mcp.surfaces.agent import create_agent_registry
from mcp.surfaces.docs import build_docs_registry

if TYPE_CHECKING:
    import httpx
    from starlette.types import ASGIApp

__all__ = [
    "InMemorySlidingWindowRateLimiter",
    "create_mcp_app",
]


class InMemorySlidingWindowRateLimiter:
    """Bounded in-memory sliding-window RateLimiter for standalone MCP deployments."""

    def __init__(self, *, max_keys: int = 10_000) -> None:
        """Initialize sliding-window hit map with bounded key capacity."""
        self._max_keys: Final[int] = max_keys
        self._hits: OrderedDict[tuple[str, bytes], deque[float]] = OrderedDict()

    async def hit(self, policy: RateLimitPolicy, key: bytes) -> RateLimitDecision:
        """Record a hit for `(policy.name, key)` and enforce `policy.limit` per window."""
        now = time.monotonic()
        cutoff = now - float(policy.window_seconds)
        bucket_key = (policy.name, key)
        bucket = self._hits.get(bucket_key)
        if bucket is None:
            if len(self._hits) >= self._max_keys:
                self._hits.popitem(last=False)
            bucket = deque()
            self._hits[bucket_key] = bucket
        else:
            self._hits.move_to_end(bucket_key)

        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= policy.limit:
            if bucket:
                oldest = bucket[0]
                retry_after = max(1, int((oldest + float(policy.window_seconds)) - now) + 1)
            else:
                retry_after = max(1, int(policy.window_seconds))
            return RateLimitDecision(allowed=False, remaining=0, retry_after_seconds=retry_after)

        bucket.append(now)
        remaining = max(0, policy.limit - len(bucket))
        return RateLimitDecision(allowed=True, remaining=remaining, retry_after_seconds=0)

    async def reset(self, policy: RateLimitPolicy, key: bytes) -> None:
        """Clear sliding-window bucket state for `(policy.name, key)`."""
        self._hits.pop((policy.name, key), None)


def _resolve_default_rate_limiter(
    kanban_app: ASGIApp | None,
    override: RateLimiter | None,
) -> RateLimiter:
    """Resolve RateLimiter from explicit override, kanban_app state/backends, or memory."""
    if override is not None:
        return override

    kb_state = getattr(kanban_app, "state", None)
    if kb_state is not None:
        existing = getattr(kb_state, "rate_limiter", None)
        if existing is not None:
            return existing  # type: ignore[no-any-return]
        sf_obj = getattr(kb_state, "session_factory", None)
        engine = (
            (getattr(sf_obj, "engine", None) or getattr(sf_obj, "_engine", None))
            if sf_obj is not None
            else None
        )
        valkey_client = getattr(kb_state, "valkey_client", None)
        if engine is not None or valkey_client is not None:
            from kanban.security.ratelimit.decorator import build_rate_limiter  # noqa: PLC0415

            return build_rate_limiter(kb_state, engine=engine, valkey_client=valkey_client)

    return InMemorySlidingWindowRateLimiter()


def _build_surface_sub_app(
    handler: McpProtocolHandler,
) -> Starlette:
    """Build an independent sub-app for a single MCP surface."""
    sub_app = Starlette(
        routes=[
            Route("/", handler.handle_request, methods=["GET", "POST", "DELETE", "HEAD"]),
            Route(
                "/w/{workspace_slug}",
                handler.handle_request,
                methods=["GET", "POST", "DELETE", "HEAD"],
            ),
            Route(
                "/w/{workspace_slug}/p/{project_key}",
                handler.handle_request,
                methods=["GET", "POST", "DELETE", "HEAD"],
            ),
        ],
    )
    sub_app.router.redirect_slashes = False
    return sub_app


class _TrailingSlashNormalizeMiddleware:
    """Normalize trailing slashes on /mcp* and /.well-known/* without 307 redirects."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: object, receive: object, send: object) -> None:
        if isinstance(scope, dict) and scope.get("type") == "http":
            path = scope.get("path", "")
            if (path.startswith("/mcp/") and len(path) > len("/mcp") and path.endswith("/")) or (
                path.startswith("/.well-known/oauth-protected-resource/") and path.endswith("/")
            ):
                scope = dict(scope)
                scope["path"] = path.rstrip("/")
        await self.app(scope, receive, send)  # type: ignore[arg-type]


def create_mcp_app(  # noqa: PLR0913
    settings: McpSettings | None = None,
    *,
    kanban_app: ASGIApp | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    internal_client: KanbanApiClient | None = None,
    agent_registry: ToolRegistry | None = None,
    docs_registry: ToolRegistry | None = None,
    admin_registry: ToolRegistry | None = None,
    rate_limiter: RateLimiter | None = None,
) -> Starlette:
    """Construct Starlette application mounting exactly 3 isolated MCP surfaces.

    Mounts:
        - /mcp/agent (Global, /w/{workspace_slug}, and /w/{workspace_slug}/p/{project_key})
        - /mcp/docs (Global, /w/{workspace_slug}, and /w/{workspace_slug}/p/{project_key})
        - /mcp/admin (Global, /w/{workspace_slug}, and /w/{workspace_slug}/p/{project_key})
    """
    configure_logging()
    active_settings: Final[McpSettings] = settings or McpSettings()

    # Shared session store across mounts
    session_store: Final[InMemorySessionStore] = InMemorySessionStore(
        ttl_s=active_settings.session_ttl_s,
        max_sessions=active_settings.max_sessions,
    )

    # Internal API client
    active_kanban_app = kanban_app
    in_process = active_settings.mode == "standalone_inprocess"
    if active_kanban_app is None and in_process and transport is None:
        active_kanban_app = Starlette()

    active_internal_client = internal_client
    if active_internal_client is None:
        active_internal_client = KanbanApiClient(
            active_settings,
            kanban_app=active_kanban_app,
            transport=transport,
        )

    # Construct 3 independent registries
    active_agent_reg = agent_registry
    if active_agent_reg is None:
        active_agent_reg = create_agent_registry()
    if not active_agent_reg.is_frozen:
        active_agent_reg.freeze()

    active_docs_reg = docs_registry
    if active_docs_reg is None:
        active_docs_reg = build_docs_registry(active_internal_client)
    elif not active_docs_reg.is_frozen:
        active_docs_reg.freeze()

    active_admin_reg = admin_registry
    if active_admin_reg is None:
        active_admin_reg = build_admin_registry(active_internal_client)
    if not active_admin_reg.is_frozen:
        active_admin_reg.freeze()

    # Protocol handlers
    agent_handler: Final[McpProtocolHandler] = McpProtocolHandler(
        Surface.AGENT,
        active_agent_reg,
        session_store,
        active_settings,
        internal_client=active_internal_client,
    )
    docs_handler: Final[McpProtocolHandler] = McpProtocolHandler(
        Surface.DOCS,
        active_docs_reg,
        session_store,
        active_settings,
        internal_client=active_internal_client,
    )
    admin_handler: Final[McpProtocolHandler] = McpProtocolHandler(
        Surface.ADMIN,
        active_admin_reg,
        session_store,
        active_settings,
        internal_client=active_internal_client,
    )

    # Sub-apps
    agent_app = _build_surface_sub_app(agent_handler)
    docs_app = _build_surface_sub_app(docs_handler)
    admin_app = _build_surface_sub_app(admin_handler)

    routes = [
        # RFC 9728 Protected-Resource Metadata
        Route(
            "/.well-known/oauth-protected-resource",
            protected_resource_metadata_endpoint,
            methods=["GET", "OPTIONS"],
        ),
        Route(
            "/.well-known/oauth-protected-resource/mcp",
            protected_resource_metadata_endpoint,
            methods=["GET", "OPTIONS"],
        ),
        Route(
            "/.well-known/oauth-protected-resource/mcp/w/{workspace_slug}",
            protected_resource_metadata_endpoint,
            methods=["GET", "OPTIONS"],
        ),
        Route(
            "/.well-known/oauth-protected-resource/mcp/w/{workspace_slug}/p/{project_key}",
            protected_resource_metadata_endpoint,
            methods=["GET", "OPTIONS"],
        ),
        Route(
            "/.well-known/oauth-protected-resource/w/{workspace_slug}",
            protected_resource_metadata_endpoint,
            methods=["GET", "OPTIONS"],
        ),
        Route(
            "/.well-known/oauth-protected-resource/w/{workspace_slug}/p/{project_key}",
            protected_resource_metadata_endpoint,
            methods=["GET", "OPTIONS"],
        ),
        Route(
            "/.well-known/oauth-protected-resource/mcp/{surface}",
            protected_resource_metadata_endpoint,
            methods=["GET", "OPTIONS"],
        ),
        Route(
            "/.well-known/oauth-protected-resource/mcp/{surface}/w/{workspace_slug}",
            protected_resource_metadata_endpoint,
            methods=["GET", "OPTIONS"],
        ),
        Route(
            "/.well-known/oauth-protected-resource/mcp/{surface}/w/{workspace_slug}/p/{project_key}",
            protected_resource_metadata_endpoint,
            methods=["GET", "OPTIONS"],
        ),
        # Bare /mcp routes (default to agent surface)
        Route("/mcp", agent_handler.handle_request, methods=["GET", "POST", "DELETE", "HEAD"]),
        Route(
            "/mcp/w/{workspace_slug}",
            agent_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        Route(
            "/mcp/w/{workspace_slug}/p/{project_key}",
            agent_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        # Explicit direct routes for /mcp/<surface>
        Route(
            "/mcp/agent",
            agent_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        Route(
            "/mcp/docs",
            docs_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        Route(
            "/mcp/admin",
            admin_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        # Workspace-scoped routes
        Route(
            "/mcp/agent/w/{workspace_slug}",
            agent_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        Route(
            "/mcp/docs/w/{workspace_slug}",
            docs_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        Route(
            "/mcp/admin/w/{workspace_slug}",
            admin_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        # Project-scoped routes
        Route(
            "/mcp/agent/w/{workspace_slug}/p/{project_key}",
            agent_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        Route(
            "/mcp/docs/w/{workspace_slug}/p/{project_key}",
            docs_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        Route(
            "/mcp/admin/w/{workspace_slug}/p/{project_key}",
            admin_handler.handle_request,
            methods=["GET", "POST", "DELETE", "HEAD"],
        ),
        # Mounts for sub-path routing
        Mount("/mcp/agent", app=agent_app),
        Mount("/mcp/docs", app=docs_app),
        Mount("/mcp/admin", app=admin_app),
    ]

    app = Starlette(routes=routes)
    app.router.redirect_slashes = False

    # Attach references to app state
    active_rate_limiter = _resolve_default_rate_limiter(active_kanban_app, rate_limiter)
    app.state.settings = active_settings
    app.state.session_store = session_store
    app.state.internal_client = active_internal_client
    app.state.rate_limiter = active_rate_limiter
    agent_app.state.rate_limiter = active_rate_limiter
    docs_app.state.rate_limiter = active_rate_limiter
    admin_app.state.rate_limiter = active_rate_limiter
    app.state.agent_registry = active_agent_reg
    app.state.docs_registry = active_docs_reg
    app.state.admin_registry = active_admin_reg

    if active_settings.auth_enabled:
        app.add_middleware(
            McpAuthMiddleware,
            internal_client=active_internal_client,
            settings=active_settings,
        )

    app.add_middleware(_TrailingSlashNormalizeMiddleware)

    return app
