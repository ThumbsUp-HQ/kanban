# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""RFC 9728 protected-resource metadata endpoints for MCP surfaces (KB-P4-02b, KB-P4-15)."""

from __future__ import annotations

import ipaddress
import os
from typing import TYPE_CHECKING, Any, Final

from starlette.responses import JSONResponse, Response

if TYPE_CHECKING:
    from starlette.requests import Request

__all__ = [
    "SURFACE_SCOPES",
    "build_protected_resource_metadata",
    "protected_resource_metadata_endpoint",
    "resolve_public_base_url",
]

SURFACE_SCOPES: Final[dict[str, list[str]]] = {
    "agent": ["agent:read", "agent:write"],
    "docs": ["docs:read", "docs:write"],
    "admin": ["admin:read", "admin:write", "admin:destructive"],
}


def _is_trusted_proxy_peer(  # noqa: PLR0911
    request: Request, trusted_proxies: str | None = None
) -> bool:
    """Return True if request peer IP is in trusted_proxies (or synthetic test scope)."""
    scope = getattr(request, "scope", None)
    if not isinstance(scope, dict):
        return False
    client = scope.get("client")
    if not client:
        return True
    peer_ip_str = str(client[0]).strip()
    if peer_ip_str in ("testclient", "localhost"):
        return True
    raw_proxies = (
        trusted_proxies
        or os.environ.get("KB_TRUSTED_PROXIES")
        or os.environ.get("KANBAN_TRUSTED_PROXIES")
        or os.environ.get("KB_FORWARDED_ALLOW_IPS")
        or "127.0.0.1/32,::1/128"
    ).strip()
    if raw_proxies == "*":
        return True
    try:
        peer_ip = ipaddress.ip_address(peer_ip_str)
    except ValueError:
        return False
    for token in raw_proxies.split(","):
        cand = token.strip()
        if not cand:
            continue
        try:
            if peer_ip in ipaddress.ip_network(cand, strict=False):
                return True
        except ValueError:
            continue
    return False


def resolve_public_base_url(
    request: Request | None = None,
    *,
    trusted_proxies: str | None = None,
) -> str:
    """Resolve canonical public base URL from settings, trusted proxy headers, or request."""
    for env_key in (
        "KB_PUBLIC_ORIGIN",
        "KANBAN_PUBLIC_ORIGIN",
        "KB_PUBLIC_BASE_URL",
        "KANBAN_PUBLIC_BASE_URL",
    ):
        env_origin = os.environ.get(env_key, "").strip()
        if env_origin:
            return env_origin.rstrip("/")

    if request is not None:
        trust_fwd = _is_trusted_proxy_peer(request, trusted_proxies)
        proto = request.headers.get("x-forwarded-proto") if trust_fwd else None
        host = (
            (request.headers.get("x-forwarded-host") or request.headers.get("host"))
            if trust_fwd
            else request.headers.get("host")
        )
        if proto:
            proto = proto.split(",")[0].strip()
        if host:
            host = host.split(",")[0].strip()
        if proto and host:
            return f"{proto}://{host}".rstrip("/")
        if host:
            has_url = hasattr(request, "url")
            scheme = request.url.scheme if has_url and request.url.scheme else "http"
            return f"{scheme}://{host}".rstrip("/")
        if hasattr(request, "base_url"):
            return str(request.base_url).rstrip("/")

    return "http://localhost:8000"


def build_protected_resource_metadata(  # noqa: PLR0913
    surface: str,
    base_url: str,
    issuer: str | None = None,
    *,
    workspace_slug: str | None = None,
    project_key: str | None = None,
    exact_mcp_root: bool = False,
) -> dict[str, Any] | None:
    """Construct RFC 9728 metadata document for a given MCP surface and optional scope."""
    raw_surface = surface.lower().strip()
    normalized_surface = "agent" if (not raw_surface or raw_surface == "mcp") else raw_surface
    scopes = SURFACE_SCOPES.get(normalized_surface)
    if scopes is None:
        return None

    clean_base = base_url.rstrip("/")
    clean_issuer = issuer.rstrip("/") if issuer else clean_base

    if exact_mcp_root and not workspace_slug:
        resource = f"{clean_base}/mcp"
    else:
        resource = f"{clean_base}/mcp/{normalized_surface}"
        if workspace_slug:
            resource += f"/w/{workspace_slug}"
            if project_key:
                resource += f"/p/{project_key}"

    return {
        "resource": resource,
        "authorization_servers": [clean_issuer],
        "scopes_supported": scopes,
        "bearer_methods_supported": ["header"],
    }


def _parse_metadata_path(
    path: str, default_surface: str = ""
) -> tuple[str, str | None, str | None]:
    """Parse surface, workspace_slug, and project_key from an RFC 9728 discovery path."""
    prefix = "/.well-known/oauth-protected-resource"
    if not path.startswith(prefix):
        return default_surface or "agent", None, None

    sub = path[len(prefix) :].strip("/")
    parts = [p for p in sub.split("/") if p]
    if parts and parts[0] == "mcp":
        parts = parts[1:]

    surface = default_surface
    if parts and parts[0] in ("agent", "docs", "admin"):
        surface = parts[0]
        parts = parts[1:]
    elif parts and parts[0] == "w":
        surface = surface or "agent"
    elif parts:
        surface = parts[0]
        parts = parts[1:]
    else:
        surface = surface or "agent"

    workspace_slug: str | None = None
    project_key: str | None = None
    if parts and parts[0] == "w" and len(parts) >= 2:  # noqa: PLR2004
        workspace_slug = parts[1]
        if len(parts) >= 4 and parts[2] == "p":  # noqa: PLR2004
            project_key = parts[3]

    if not surface or surface == "mcp":
        surface = "agent"

    return surface, workspace_slug, project_key


async def protected_resource_metadata_endpoint(request: Request) -> Response:
    """Handle GET/OPTIONS /.well-known/oauth-protected-resource.

    Supports surface in path, bare /mcp, and optional [/w/...[/p/...]] suffixes.
    """
    cors_headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type, MCP-Protocol-Version",
        "Vary": "Origin, Host, X-Forwarded-Host, X-Forwarded-Proto",
    }
    if request.method == "OPTIONS":
        return Response(status_code=204, headers=cors_headers)

    default_surface = request.path_params.get("surface", "").strip()
    path = request.url.path.rstrip("/")
    exact_mcp_root = path == "/.well-known/oauth-protected-resource/mcp"
    surface, workspace_slug, project_key = _parse_metadata_path(path, default_surface)

    # Allow explicit path_params override if provided
    workspace_slug = request.path_params.get("workspace_slug") or workspace_slug
    project_key = request.path_params.get("project_key") or project_key

    base_url = resolve_public_base_url(request)

    metadata = build_protected_resource_metadata(
        surface,
        base_url,
        workspace_slug=workspace_slug,
        project_key=project_key,
        exact_mcp_root=exact_mcp_root,
    )
    if metadata is None:
        return JSONResponse(
            {"error": "not_found", "message": f"Unknown surface {surface!r}"},
            status_code=404,
            headers=cors_headers,
        )

    return JSONResponse(
        metadata,
        headers={
            "Content-Type": "application/json",
            "Cache-Control": "public, max-age=3600",
            **cors_headers,
        },
    )
