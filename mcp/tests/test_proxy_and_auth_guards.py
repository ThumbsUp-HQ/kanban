# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Proxy trust, unconditional header stripping, and prod auth guards (KAN-969)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from kanban.security.client_ip import resolve_client_ip
from mcp.auth import McpAuthMiddleware
from mcp.metadata import UntrustedHostError, is_trusted_proxy_scope, resolve_public_base_url
from mcp.protocol import InMemorySessionStore, McpProtocolHandler
from mcp.registry import Surface, ToolRegistry
from mcp.settings import McpSettings


async def _echo_headers(request: Request) -> JSONResponse:
    return JSONResponse({k.lower(): v for k, v in request.headers.items()})


@pytest.mark.asyncio
async def test_untrusted_auth_headers_stripped_before_noauth_and_surface_none() -> None:
    """Strip x-kb-subject-token, x-kb-aal-level, and x-kb-scopes on every exit path."""
    inner = Starlette(
        routes=[
            Route("/mcp/admin", _echo_headers, methods=["GET", "POST"]),
            Route("/.well-known/oauth-protected-resource", _echo_headers, methods=["GET"]),
            Route("/health", _echo_headers, methods=["GET"]),
        ]
    )
    spoofed = {
        "X-KB-Subject-Token": "spoofed_token",
        "X-KB-AAL-Level": "2",
        "X-KB-Scopes": "admin:destructive",
        "X-Custom-Ok": "keep-me",
    }

    # 1. auth_enabled=False path (non-prod)
    app_noauth = McpAuthMiddleware(
        inner,
        settings=McpSettings(mode="standalone_inprocess", auth_enabled=False),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_noauth), base_url="http://test"
    ) as client:
        r = await client.get("/mcp/admin", headers=spoofed)
        assert r.status_code == 200
        hdrs = r.json()
        assert "x-kb-subject-token" not in hdrs
        assert "x-kb-aal-level" not in hdrs
        assert "x-kb-scopes" not in hdrs
        assert hdrs["x-custom-ok"] == "keep-me"

    # 2. surface is None paths (auth_enabled=True)
    app_auth = McpAuthMiddleware(
        inner,
        settings=McpSettings(mode="standalone_inprocess", auth_enabled=True),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_auth), base_url="http://test"
    ) as client:
        for path in ("/.well-known/oauth-protected-resource", "/health"):
            r = await client.get(path, headers=spoofed)
            assert r.status_code == 200
            hdrs = r.json()
            assert "x-kb-subject-token" not in hdrs
            assert "x-kb-aal-level" not in hdrs
            assert "x-kb-scopes" not in hdrs
            assert hdrs["x-custom-ok"] == "keep-me"


@pytest.mark.parametrize(
    "prod_mode",
    ["production", "prod", "production_multi_container", "multi_container"],
)
def test_auth_disabled_fails_closed_in_all_prod_modes(
    prod_mode: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """McpSettings, McpAuthMiddleware, and McpProtocolHandler refuse auth_enabled=False in prod."""
    with pytest.raises(ValueError, match="auth_enabled=False"):
        McpSettings(deployment_mode=prod_mode, auth_enabled=False)

    # Pre-construct in non-prod test mode, then flip env var to prod mode
    monkeypatch.delenv("KB_DEPLOYMENT_MODE", raising=False)
    pre_built = McpSettings(mode="standalone_inprocess", auth_enabled=False)
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", prod_mode)

    with pytest.raises(ValueError, match="auth_enabled=False"):
        McpSettings(auth_enabled=False)

    dummy_app: Any = Starlette()
    with pytest.raises(ValueError, match="auth_enabled=False"):
        McpAuthMiddleware(dummy_app, settings=pre_built)

    reg = ToolRegistry(Surface.ADMIN)
    reg.freeze()
    with pytest.raises(ValueError, match="auth_enabled=False"):
        McpProtocolHandler(Surface.ADMIN, reg, InMemorySessionStore(), pre_built)


def test_trusted_proxies_rejects_wildcards_and_zero_prefix_cidrs() -> None:
    """is_trusted_proxy_scope reuses strict client_ip CIDR parsing."""
    scope_v4: dict[str, Any] = {"client": ("10.2.3.4", 12345)}
    scope_v6: dict[str, Any] = {"client": ("2001:db8::1", 12345)}

    for bad_proxy in ("*", "0.0.0.0/0", "::/0"):
        assert is_trusted_proxy_scope(scope_v4, trusted_proxies=bad_proxy) is False
        assert is_trusted_proxy_scope(scope_v6, trusted_proxies=bad_proxy) is False

    # Wildcard ignored while valid CIDR still applies
    mixed = "*, 0.0.0.0/0, 10.0.0.0/8"
    assert is_trusted_proxy_scope(scope_v4, trusted_proxies=mixed) is True
    assert (
        is_trusted_proxy_scope({"client": ("192.168.1.5", 12345)}, trusted_proxies=mixed) is False
    )


def test_public_origin_preferred_and_conflicting_forwarded_headers_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KB_PUBLIC_ORIGIN wins in prod; conflicting XFH/XFP raise UntrustedHostError(400)."""
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "production")
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://kanban.prod.example")
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "10.0.0.0/8")

    spoofed_req = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "client": ("10.0.0.2", 4444),
            "path": "/.well-known/oauth-protected-resource",
            "headers": [
                (b"host", b"evil.example"),
                (b"x-forwarded-host", b"evil.example"),
                (b"x-forwarded-proto", b"http"),
            ],
        }
    )
    assert resolve_public_base_url(spoofed_req) == "https://kanban.prod.example"

    # Without KB_PUBLIC_ORIGIN, conflicting multi-value XFH or XFP fail closed with 400
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.setenv("KB_ALLOWED_HOSTS", "api.prod.example")

    req_xfh_conflict = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "https",
            "client": ("10.0.0.2", 4444),
            "path": "/",
            "headers": [
                (b"host", b"internal:8000"),
                (b"x-forwarded-host", b"evil.example, api.prod.example"),
                (b"x-forwarded-proto", b"https"),
            ],
        }
    )
    with pytest.raises(UntrustedHostError) as exc_xfh:
        resolve_public_base_url(req_xfh_conflict)
    assert exc_xfh.value.status_code == 400

    req_xfp_conflict = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "https",
            "client": ("10.0.0.2", 4444),
            "path": "/",
            "headers": [
                (b"host", b"internal:8000"),
                (b"x-forwarded-host", b"api.prod.example"),
                (b"x-forwarded-proto", b"http"),
                (b"x-forwarded-proto", b"https"),
            ],
        }
    )
    with pytest.raises(UntrustedHostError) as exc_xfp:
        resolve_public_base_url(req_xfp_conflict)
    assert exc_xfp.value.status_code == 400


def test_right_to_left_xff_client_ip_behind_trusted_proxies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protocol client IP resolution walks XFF right-to-left only from trusted proxies."""
    monkeypatch.delenv("KB_TRUSTED_PROXIES", raising=False)
    monkeypatch.delenv("KANBAN_TRUSTED_PROXIES", raising=False)

    # Positive: trusted proxy chain (10.0.0.2 -> 10.0.0.3), spoofed leftmost ignored
    trusted_req = Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "https",
            "client": ("10.0.0.2", 51000),
            "path": "/mcp/agent",
            "headers": [
                (b"x-forwarded-for", b"198.51.100.99, 203.0.113.42, 10.0.0.3"),
            ],
        }
    )
    assert (
        resolve_client_ip(trusted_req.scope, trusted_proxies="10.0.0.0/8", bucket_ipv6=False)
        == "203.0.113.42"
    )
    assert (
        McpProtocolHandler._resolve_initialize_principal_key(  # noqa: SLF001
            trusted_req, None, trusted_proxies="10.0.0.0/8"
        )
        == "ip:203.0.113.42"
    )

    # Negative: untrusted direct peer cannot spoof X-Forwarded-For
    untrusted_req = Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "https",
            "client": ("198.51.100.7", 51000),
            "path": "/mcp/agent",
            "headers": [
                (b"x-forwarded-for", b"203.0.113.42"),
            ],
        }
    )
    assert (
        McpProtocolHandler._resolve_initialize_principal_key(  # noqa: SLF001
            untrusted_req, None, trusted_proxies="10.0.0.0/8"
        )
        == "ip:198.51.100.7"
    )

    # Negative: wildcard or /0 trusted_proxies ignored, returns direct peer IP
    assert (
        McpProtocolHandler._resolve_client_ip_for_request(  # noqa: SLF001
            untrusted_req, trusted_proxies="*, 0.0.0.0/0"
        )
        == "198.51.100.7"
    )

    # Fallback: missing client scope returns unknown (and None principal key)
    no_client_req = Request({"type": "http", "method": "POST", "path": "/mcp/agent", "headers": []})
    assert McpProtocolHandler._resolve_initialize_principal_key(no_client_req, None) is None  # noqa: SLF001
