# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for KAN-715 (SEC-MCP-010, CWE-644).

Validates that:
1. Canonical KB_PUBLIC_ORIGIN / KANBAN_PUBLIC_* origins override Host and X-Forwarded-Host
   headers and allow Cache-Control: public, max-age=3600 on RFC 9728 metadata responses,
   while request-derived local dev/test hosts emit Cache-Control: no-store.
2. Untrusted Host and X-Forwarded-Host headers (including missing/None/empty/testclient/
   unconfigured 127.0.0.1 ASGI peers) are NEVER reflected into RFC 9728 metadata JSON,
   401 WWW-Authenticate headers, or JWT expected origin checks.
3. Environment & mode compatibility parity holds across trusted reverse proxies with
   KB_TRUSTED_PROXIES + KB_ALLOWED_HOSTS, standalone localhost, and fail-closed
   production mode.
4. Boundary & concurrency limits reject CR/LF, userinfo/path smuggling, multi-Host headers,
   invalid ports, oversized authorities, and excessive forwarded hop chains cleanly.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from starlette.datastructures import Headers
from starlette.requests import Request

from kanban.settings import Settings as KanbanSettings
from mcp.app import create_mcp_app
from mcp.auth import McpAuthMiddleware
from mcp.internal_client import KanbanApiClient
from mcp.metadata import (
    UntrustedHostError,
    _extract_header_values,
    _is_trusted_proxy_peer,
    _parse_metadata_path,
    build_protected_resource_metadata,
    is_production_mode,
    is_trusted_proxy_scope,
    parse_allowed_hosts,
    parse_and_validate_authority,
    resolve_public_base_url,
    resolve_public_base_url_with_source,
)
from mcp.registry import Surface
from mcp.scoping import ConnectionScope, ScopeMode
from mcp.settings import McpSettings

_PUBLIC_ORIGIN_KEYS = (
    "KB_PUBLIC_ORIGIN",
    "KANBAN_PUBLIC_ORIGIN",
    "KB_PUBLIC_BASE_URL",
    "KANBAN_PUBLIC_BASE_URL",
)
_PROXY_AND_HOST_KEYS = (
    "KB_TRUSTED_PROXIES",
    "KANBAN_TRUSTED_PROXIES",
    "KB_FORWARDED_ALLOW_IPS",
    "KB_ALLOWED_HOSTS",
    "KANBAN_ALLOWED_HOSTS",
    "KB_DEPLOYMENT_MODE",
    "KANBAN_DEPLOYMENT_MODE",
    "KB_ENV",
    "KANBAN_ENV",
    "ENVIRONMENT",
)


@pytest.fixture(autouse=True)
def _clean_origin_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear origin, proxy, allowed-host, and deployment-mode env vars between tests."""
    for key in (*_PUBLIC_ORIGIN_KEYS, *_PROXY_AND_HOST_KEYS):
        monkeypatch.delenv(key, raising=False)


def _build_auth_app(
    *,
    settings: McpSettings | None = None,
    surface: Surface | None = None,
) -> McpAuthMiddleware:
    """Construct an in-process McpAuthMiddleware wrapping create_mcp_app."""
    eff_settings = settings or McpSettings(mode="standalone_inprocess", auth_enabled=True)
    mock_transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"active": False}))
    internal_client = KanbanApiClient(eff_settings, transport=mock_transport)
    inner_app = create_mcp_app(
        eff_settings,
        internal_client=internal_client,
    )
    return McpAuthMiddleware(
        inner_app,
        surface=surface,
        internal_client=internal_client,
        settings=eff_settings,
    )


_OMIT_CLIENT = object()


def _make_request(
    *,
    headers: list[tuple[bytes, bytes]] | None = None,
    client: object = ("127.0.0.1", 50000),
    scheme: str = "http",
    path: str = "/.well-known/oauth-protected-resource",
    app_settings: object | None = None,
) -> Request:
    """Build a Starlette Request with configurable ASGI scope."""
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "scheme": scheme,
        "server": ("127.0.0.1", 8000),
        "path": path,
        "headers": headers if headers is not None else [],
    }
    if client is not _OMIT_CLIENT:
        scope["client"] = client
    if app_settings is not None:
        scope["app"] = SimpleNamespace(state=SimpleNamespace(settings=app_settings))
    return Request(scope)


# ==============================================================================
# Category 1: Authorized Happy-Path Non-Regression
# ==============================================================================


@pytest.mark.asyncio
async def test_case_1_configured_public_origin_and_local_dev_happy_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Configured KB_PUBLIC_ORIGIN is canonical and cacheable; local dev emits no-store."""
    # 1. Configured KB_PUBLIC_ORIGIN ignores attacker Host and X-Forwarded-Host completely
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://mcp.kanban.example/")
    auth_app = _build_auth_app()
    transport_pub = httpx.ASGITransport(app=auth_app, client=("198.51.100.10", 44444))
    async with httpx.AsyncClient(
        transport=transport_pub, base_url="https://evil.attacker.com"
    ) as client:
        meta_resp = await client.get(
            "/.well-known/oauth-protected-resource/mcp/agent/w/acme/p/KAN",
            headers={
                "Host": "evil.attacker.com",
                "X-Forwarded-Host": "evil2.attacker.com",
                "X-Forwarded-Proto": "http",
            },
        )
        assert meta_resp.status_code == 200
        assert meta_resp.headers["cache-control"] == "public, max-age=3600"
        body = meta_resp.json()
        assert body["resource"] == "https://mcp.kanban.example/mcp/agent/w/acme/p/KAN"
        assert body["authorization_servers"] == ["https://mcp.kanban.example"]
        assert "evil.attacker.com" not in meta_resp.text

        unauth_resp = await client.post(
            "/mcp/agent/w/acme/p/KAN",
            headers={
                "Host": "evil.attacker.com",
                "X-Forwarded-Host": "evil2.attacker.com",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert unauth_resp.status_code == 401
        www_auth = unauth_resp.headers["www-authenticate"]
        assert (
            'resource_metadata="https://mcp.kanban.example/'
            '.well-known/oauth-protected-resource/mcp/agent/w/acme/p/KAN"' in www_auth
        )
        assert "evil.attacker.com" not in www_auth

        # OPTIONS preflight + 404 unknown surface both succeed cleanly
        opt_resp = await client.options("/.well-known/oauth-protected-resource")
        assert opt_resp.status_code == 204
        assert opt_resp.headers["access-control-allow-origin"] == "*"

        not_found = await client.get("/.well-known/oauth-protected-resource/mcp/unknown")
        assert not_found.status_code == 404
        assert not_found.headers["cache-control"] == "no-store"

    # 2. Unset KB_PUBLIC_ORIGIN: local dev / ASGI testserver works with Cache-Control: no-store
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    for local_base in ("http://localhost:8000", "http://127.0.0.1:8000", "http://testserver"):
        transport_dev = httpx.ASGITransport(app=auth_app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport_dev, base_url=local_base) as dev_client:
            dev_meta = await dev_client.get("/.well-known/oauth-protected-resource")
            assert dev_meta.status_code == 200
            assert dev_meta.headers["cache-control"] == "no-store"
            assert dev_meta.json()["resource"] == f"{local_base}/mcp/agent"
            assert dev_meta.json()["authorization_servers"] == [local_base]

            dev_401 = await dev_client.post(
                "/mcp/agent",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert dev_401.status_code == 401
            assert "resource_metadata=" in dev_401.headers["www-authenticate"]
            assert "evil" not in dev_401.headers["www-authenticate"]


# ==============================================================================
# Category 2: Exploit / Bypass Closure (SEC-MCP-010 Negative Security Invariant)
# ==============================================================================


@pytest.mark.asyncio
async def test_case_2_host_and_xfh_reflection_blocked_across_untrusted_peers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Attacker Host and X-Forwarded-Host never reflect into metadata JSON or WWW-Authenticate."""
    auth_app = _build_auth_app()

    # Probe across missing client, None client, testclient, and unconfigured 127.0.0.1
    peer_variants: list[tuple[str, Any]] = [
        ("none_client", None),
        ("testclient_peer", ("testclient", 50000)),
        ("loopback_no_trusted_proxies", ("127.0.0.1", 50000)),
        ("external_peer", ("203.0.113.42", 50000)),
    ]

    for label, client_tuple in peer_variants:
        transport = httpx.ASGITransport(app=auth_app, client=client_tuple)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://evil.attacker.com"
        ) as client:
            # 1. Host: evil.attacker.com on metadata endpoint -> rejected, no reflection, no-store
            r_meta_host = await client.get(
                "/.well-known/oauth-protected-resource",
                headers={"Host": "evil.attacker.com"},
            )
            assert r_meta_host.status_code == 421, f"{label}: expected 421, got {r_meta_host.text}"
            assert r_meta_host.headers["cache-control"] == "no-store"
            assert "public" not in r_meta_host.headers["cache-control"]
            assert "evil.attacker.com" not in r_meta_host.text

            # 2. Host: localhost + spoofed X-Forwarded-Host: evil.attacker.com -> XFH ignored!
            r_meta_xfh = await client.get(
                "/.well-known/oauth-protected-resource/mcp/agent",
                headers={
                    "Host": "localhost:8000",
                    "X-Forwarded-Host": "evil.attacker.com",
                    "X-Forwarded-Proto": "https",
                },
            )
            assert r_meta_xfh.status_code == 200
            assert r_meta_xfh.headers["cache-control"] == "no-store"
            assert r_meta_xfh.json()["resource"] == "http://localhost:8000/mcp/agent"
            assert "evil.attacker.com" not in r_meta_xfh.text

            # 3. Unauthenticated POST /mcp/agent with Host: evil.attacker.com -> 401 omits attacker
            r_401_host = await client.post(
                "/mcp/agent",
                headers={"Host": "evil.attacker.com"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert r_401_host.status_code == 401
            assert r_401_host.headers["www-authenticate"] == 'Bearer realm="kanban-mcp"'
            assert "evil.attacker.com" not in r_401_host.headers["www-authenticate"]

            # 4. Unauthenticated POST /mcp/docs with X-Forwarded-Host: evil.attacker.com
            r_401_xfh = await client.post(
                "/mcp/docs",
                headers={
                    "Host": "evil.attacker.com",
                    "X-Forwarded-Host": "evil.attacker.com",
                    "X-Forwarded-Proto": "https",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert r_401_xfh.status_code == 401
            assert "evil.attacker.com" not in r_401_xfh.headers["www-authenticate"]

    # Even when KB_ALLOWED_HOSTS contains api.example.com, an UNTRUSTED peer cannot spoof XFH
    monkeypatch.setenv("KB_ALLOWED_HOSTS", "api.example.com")
    req_untrusted_xfh = _make_request(
        client=_OMIT_CLIENT,
        headers=[
            (b"host", b"localhost:8000"),
            (b"x-forwarded-host", b"api.example.com"),
            (b"x-forwarded-proto", b"https"),
        ],
    )
    assert _is_trusted_proxy_peer(req_untrusted_xfh) is False
    assert resolve_public_base_url(req_untrusted_xfh) == "http://localhost:8000"

    # Even when peer IS a trusted proxy, an un-allowlisted X-Forwarded-Host MUST be rejected
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "127.0.0.1/32")
    req_trusted_evil_xfh = _make_request(
        client=("127.0.0.1", 50000),
        headers=[
            (b"host", b"localhost:8000"),
            (b"x-forwarded-host", b"evil.attacker.com"),
            (b"x-forwarded-proto", b"https"),
        ],
    )
    assert _is_trusted_proxy_peer(req_trusted_evil_xfh) is True
    with pytest.raises(UntrustedHostError) as exc_untrusted:
        resolve_public_base_url(req_trusted_evil_xfh)
    assert exc_untrusted.value.status_code == 421

    # Leftmost spoofing in X-Forwarded-Host cannot win when rightmost is evil
    req_rightmost_evil = _make_request(
        client=("127.0.0.1", 50000),
        headers=[
            (b"host", b"localhost:8000"),
            (b"x-forwarded-host", b"api.example.com, evil.attacker.com"),
            (b"x-forwarded-proto", b"https, https"),
        ],
    )
    with pytest.raises(UntrustedHostError):
        resolve_public_base_url(req_rightmost_evil)

    # Conflicting multi-value XFH / XFP headers are rejected fail-closed (KAN-969)
    req_conflict_xfh = _make_request(
        client=("127.0.0.1", 50000),
        headers=[
            (b"host", b"localhost:8000"),
            (b"x-forwarded-host", b"evil.attacker.com"),
            (b"x-forwarded-host", b"api.example.com"),
            (b"x-forwarded-proto", b"https"),
        ],
    )
    with pytest.raises(UntrustedHostError) as exc_conflict_xfh:
        resolve_public_base_url(req_conflict_xfh)
    assert exc_conflict_xfh.value.status_code == 400

    req_conflict_xfp = _make_request(
        client=("127.0.0.1", 50000),
        headers=[
            (b"host", b"localhost:8000"),
            (b"x-forwarded-host", b"api.example.com"),
            (b"x-forwarded-proto", b"http, https"),
        ],
    )
    with pytest.raises(UntrustedHostError) as exc_conflict_xfp:
        resolve_public_base_url(req_conflict_xfp)
    assert exc_conflict_xfp.value.status_code == 400

    # Consistent repeated forwarded header values remain accepted
    req_consistent_xfh = _make_request(
        client=("127.0.0.1", 50000),
        headers=[
            (b"host", b"localhost:8000"),
            (b"x-forwarded-host", b"api.example.com, API.EXAMPLE.COM"),
            (b"x-forwarded-proto", b"https, https"),
        ],
    )
    assert resolve_public_base_url(req_consistent_xfh) == "https://api.example.com"

    # _resolve_jwt_expected_origin never accepts evil.attacker.com (trusted or untrusted peer)
    assert (
        auth_app._resolve_jwt_expected_origin(  # noqa: SLF001
            headers=Headers({"host": "evil.attacker.com", "x-forwarded-host": "evil.attacker.com"}),
            scope={"type": "http", "client": ("127.0.0.1", 50000), "scheme": "https"},
        )
        == "https://127.0.0.1:8443"
    )


# ==============================================================================
# Category 3: Environment & Mode Compatibility Parity
# ==============================================================================


@pytest.mark.asyncio
async def test_case_3_environment_mode_and_allowlist_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify trusted-proxy allowlist, production fail-closed mode, and settings parity."""
    # 1. Trusted reverse proxy + explicit KB_ALLOWED_HOSTS (including port-pinned entry)
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "invalid-cidr, , 10.0.0.0/8, ::ffff:127.0.0.1/128")
    monkeypatch.setenv("KB_ALLOWED_HOSTS", "mcp.corp.internal, edge.corp.internal:8443, *")

    auth_app = _build_auth_app()
    transport_proxy = httpx.ASGITransport(app=auth_app, client=("10.1.2.3", 44321))
    async with httpx.AsyncClient(
        transport=transport_proxy, base_url="https://mcp.corp.internal"
    ) as proxy_client:
        ok_meta = await proxy_client.get(
            "/.well-known/oauth-protected-resource/mcp/docs",
            headers={
                "Host": "internal-upstream:8000",
                "X-Forwarded-Host": "mcp.corp.internal",
                "X-Forwarded-Proto": "https",
            },
        )
        assert ok_meta.status_code == 200
        assert ok_meta.headers["cache-control"] == "no-store"
        assert ok_meta.json()["resource"] == "https://mcp.corp.internal/mcp/docs"

        ok_port = await proxy_client.post(
            "/mcp/admin/w/corp/p/SEC",
            headers={
                "Host": "internal-upstream:8000",
                "X-Forwarded-Host": "edge.corp.internal:8443",
                "X-Forwarded-Proto": "https",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert ok_port.status_code == 401
        assert (
            'resource_metadata="https://edge.corp.internal:8443/'
            '.well-known/oauth-protected-resource/mcp/admin/w/corp/p/SEC"'
            in ok_port.headers["www-authenticate"]
        )

        # Port mismatch against edge.corp.internal:8443 fails closed
        bad_port = await proxy_client.get(
            "/.well-known/oauth-protected-resource",
            headers={
                "Host": "internal-upstream:8000",
                "X-Forwarded-Host": "edge.corp.internal:9999",
                "X-Forwarded-Proto": "https",
            },
        )
        assert bad_port.status_code == 421
        assert bad_port.headers["cache-control"] == "no-store"

    # 2. Production mode without KB_PUBLIC_ORIGIN or matching KB_ALLOWED_HOSTS fails closed
    monkeypatch.delenv("KB_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("KB_TRUSTED_PROXIES", raising=False)
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "production")

    prod_app = _build_auth_app(settings=McpSettings(mode="mtls", auth_enabled=True))
    transport_prod = httpx.ASGITransport(app=prod_app, client=("127.0.0.1", 50000))
    async with httpx.AsyncClient(transport=transport_prod, base_url="http://localhost:8000") as pc:
        # Even localhost is rejected in production mode when unconfigured
        r_prod_local = await pc.get(
            "/.well-known/oauth-protected-resource",
            headers={"Host": "localhost:8000"},
        )
        assert r_prod_local.status_code == 421
        assert r_prod_local.headers["cache-control"] == "no-store"

        r_prod_evil = await pc.post(
            "/mcp/agent",
            headers={"Host": "evil.attacker.com"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert r_prod_evil.status_code == 401
        assert r_prod_evil.headers["www-authenticate"] == 'Bearer realm="kanban-mcp"'

        # Adding KB_ALLOWED_HOSTS allows only that host in production (no-store)
        monkeypatch.setenv("KB_ALLOWED_HOSTS", "prod.kanban.internal")
        r_prod_allowed = await pc.get(
            "/.well-known/oauth-protected-resource",
            headers={"Host": "prod.kanban.internal"},
        )
        assert r_prod_allowed.status_code == 200
        assert r_prod_allowed.headers["cache-control"] == "no-store"
        assert r_prod_allowed.json()["resource"] == "http://prod.kanban.internal/mcp/agent"

    # Production response omits resource_metadata even when headers=None
    prod_resp_no_hdr = prod_app._unauthorized_response(Surface.AGENT, headers=None)  # noqa: SLF001
    assert prod_resp_no_hdr.headers["www-authenticate"] == 'Bearer realm="kanban-mcp"'


def test_case_3b_settings_and_deployment_mode_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify KanbanSettings default behavior, custom settings origin, and mode detection."""
    kb_default_settings = KanbanSettings(deployment_mode="standalone")
    req_kb_default = _make_request(
        headers=[(b"host", b"localhost:8000")],
        app_settings=kb_default_settings,
    )
    url_kb, is_static_kb = resolve_public_base_url_with_source(req_kb_default)
    assert url_kb == "http://localhost:8000"
    assert is_static_kb is False

    custom_settings = SimpleNamespace(
        public_origin="https://custom.settings.local/",
        allowed_hosts=["ignored.local"],
        trusted_proxies="10.0.0.0/8",
        deployment_mode="production",
    )
    assert (
        resolve_public_base_url(None, settings=custom_settings) == "https://custom.settings.local"
    )

    custom_base_settings = SimpleNamespace(
        public_base_url="https://custom-base.settings.local/",
        deployment_mode="production",
    )
    assert (
        resolve_public_base_url(None, settings=custom_base_settings)
        == "https://custom-base.settings.local"
    )

    req_settings_proxies = _make_request(
        client=("10.0.0.5", 50000),
        headers=[
            (b"host", b"internal:8000"),
            (b"x-forwarded-host", b"proxy.settings.local"),
            (b"x-forwarded-proto", b"https"),
        ],
        app_settings=SimpleNamespace(
            trusted_proxies="10.0.0.0/8",
            allowed_hosts="proxy.settings.local",
            deployment_mode="production",
        ),
    )
    assert resolve_public_base_url(req_settings_proxies) == "https://proxy.settings.local"

    settings_allowed_str = SimpleNamespace(
        allowed_hosts="svc.internal",
        deployment_mode="production",
    )
    assert parse_allowed_hosts(settings_allowed_str) == {("svc.internal", None)}
    settings_allowed_iter = SimpleNamespace(
        allowed_hosts=["svc2.internal:8443", "*"],
        deployment_mode="production",
    )
    assert parse_allowed_hosts(settings_allowed_iter) == {("svc2.internal", 8443)}
    assert is_production_mode(SimpleNamespace(deployment_mode="production")) is True
    assert is_production_mode(SimpleNamespace(deployment_mode="standalone")) is False
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert is_production_mode() is True
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert is_production_mode() is False
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert is_production_mode(SimpleNamespace(mode="mtls")) is True


# ==============================================================================
# Category 4: Resource, Concurrency & Boundary Limits
# ==============================================================================


@pytest.mark.asyncio
async def test_case_4_boundary_limits_and_header_smuggling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject CR/LF, multi-Host, invalid ports, IPv6 smuggling, and oversized headers."""
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "127.0.0.1/32")

    # 1. Authority parser boundary checks (valid ports 1 and 65535, IPv6 [::1]:8000)
    assert parse_and_validate_authority("localhost:1") == ("localhost", 1, "localhost:1")
    assert parse_and_validate_authority("localhost:65535") == (
        "localhost",
        65535,
        "localhost:65535",
    )
    assert parse_and_validate_authority("[::1]:8000") == ("[::1]", 8000, "[::1]:8000")
    assert parse_and_validate_authority("127.0.0.1") == ("127.0.0.1", None, "127.0.0.1")

    malformed_authorities = [
        "",
        "localhost:0",
        "localhost:65536",
        "localhost:",
        "localhost:abc",
        "localhost:-1",
        "evil.com@localhost",
        "localhost/evil",
        "localhost\\evil",
        "localhost?x=1",
        "localhost#frag",
        "localhost;x",
        "localhost,evil.com",
        "local host",
        "localhost\r\nX-Injected: 1",
        "localhost\n",
        "localhost\x00",
        "localhost\x7f",
        "[::1",
        "[::1%eth0]",
        "[not-ipv6]",
        "[::1]extra",
        "::1",
        "bad]host",
        "a..b",
        "-bad.local",
        "a" * 254,
        "a" * 260 + ":8000",
    ]
    for bad in malformed_authorities:
        with pytest.raises(UntrustedHostError) as exc_info:
            parse_and_validate_authority(bad)
        assert exc_info.value.status_code == 400

    # 2. Scope, header extraction, & proxy edge cases
    assert _extract_header_values(None, "host") == []
    assert _extract_header_values({"Host": "localhost"}, "host") == ["localhost"]
    assert _extract_header_values(object(), "host") == []
    assert _parse_metadata_path("/other/path") == ("agent", None, None)
    assert _parse_metadata_path("/.well-known/oauth-protected-resource/w/acme/p/KAN") == (
        "agent",
        "acme",
        "KAN",
    )
    assert _parse_metadata_path("/.well-known/oauth-protected-resource/mcp/w/acme/extra") == (
        "agent",
        "acme",
        None,
    )
    assert is_trusted_proxy_scope(None) is False
    assert is_trusted_proxy_scope({"client": ()}) is False
    assert is_trusted_proxy_scope({"client": ("", 1)}) is False
    assert is_trusted_proxy_scope({"client": ("::ffff:127.0.0.1", 1)}) is True
    assert is_trusted_proxy_scope({"client": ("127.0.0.1", 1)}, trusted_proxies="*") is False
    assert (
        is_trusted_proxy_scope({"client": ("127.0.0.1", 1)}, trusted_proxies="0.0.0.0/0") is False
    )
    assert is_trusted_proxy_scope({"client": ("::1", 1)}, trusted_proxies="::/0") is False
    assert is_trusted_proxy_scope({"client": ("127.0.0.1", 1)}, trusted_proxies="") is False
    assert is_trusted_proxy_scope({"client": ("127.0.0.1", 1)}, trusted_proxies="bad") is False
    assert _parse_metadata_path("/.well-known/oauth-protected-resource/mcp") == (
        "agent",
        None,
        None,
    )


@pytest.mark.asyncio
async def test_case_4b_multi_header_hop_limits_and_concurrency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject multi-Host, oversized headers, bad XFP, hop overflows, and isolate concurrency."""
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "127.0.0.1/32")
    auth_app = _build_auth_app()

    multi_host_req = _make_request(
        headers=[(b"host", b"localhost"), (b"host", b"evil.attacker.com")]
    )
    with pytest.raises(UntrustedHostError) as exc_multi:
        resolve_public_base_url(multi_host_req)
    assert exc_multi.value.status_code == 400

    missing_host_req = _make_request(headers=[])
    with pytest.raises(UntrustedHostError) as exc_missing:
        resolve_public_base_url(missing_host_req)
    assert exc_missing.value.status_code == 400

    oversized_host_req = _make_request(headers=[(b"host", b"a" * 513)])
    with pytest.raises(UntrustedHostError) as exc_over:
        resolve_public_base_url(oversized_host_req)
    assert exc_over.value.status_code == 400

    bad_proto_req = _make_request(
        client=("127.0.0.1", 50000),
        headers=[(b"host", b"localhost"), (b"x-forwarded-proto", b"javascript")],
    )
    with pytest.raises(UntrustedHostError) as exc_proto:
        resolve_public_base_url(bad_proto_req)
    assert exc_proto.value.status_code == 400

    too_many_hops = ", ".join(["localhost"] * 17)
    hops_req = _make_request(
        client=("127.0.0.1", 50000),
        headers=[(b"host", b"localhost"), (b"x-forwarded-host", too_many_hops.encode("ascii"))],
    )
    with pytest.raises(UntrustedHostError) as exc_hops:
        resolve_public_base_url(hops_req)
    assert exc_hops.value.status_code == 400

    req_empty_xfh = _make_request(
        client=("127.0.0.1", 50000),
        headers=[(b"host", b"localhost"), (b"x-forwarded-host", b" , ")],
    )
    with pytest.raises(UntrustedHostError) as exc_empty_xfh:
        resolve_public_base_url(req_empty_xfh)
    assert exc_empty_xfh.value.status_code == 400

    req_crlf_xfh = _make_request(
        client=("127.0.0.1", 50000),
        headers=[(b"host", b"localhost"), (b"x-forwarded-host", b"evil\r\n.local")],
    )
    with pytest.raises(UntrustedHostError) as exc_crlf_xfh:
        resolve_public_base_url(req_crlf_xfh)
    assert exc_crlf_xfh.value.status_code == 400

    req_none_client_get = _make_request(client=_OMIT_CLIENT, headers=[(b"host", b"localhost")])
    assert _is_trusted_proxy_peer(req_none_client_get) is False

    resp_crlf_401 = auth_app._unauthorized_response(  # noqa: SLF001
        Surface.AGENT,
        req_scope=ConnectionScope(ScopeMode.WORKSPACE, workspace_slug="acme"),
        headers=Headers({"host": "localhost:0"}),
        scope={"type": "http", "client": ("127.0.0.1", 50000), "scheme": "http"},
    )
    assert resp_crlf_401.headers["www-authenticate"] == 'Bearer realm="kanban-mcp"'


@pytest.mark.asyncio
async def test_case_4c_concurrent_host_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify concurrent mixed valid and hostile requests have zero cross-request leakage."""
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "127.0.0.1/32")
    monkeypatch.setenv("KB_ALLOWED_HOSTS", "tenant.kanban.local")
    auth_app = _build_auth_app()

    async def _probe_valid(idx: int) -> tuple[int, str, str]:
        t = httpx.ASGITransport(app=auth_app, client=("127.0.0.1", 51000 + idx))
        async with httpx.AsyncClient(transport=t, base_url="https://tenant.kanban.local") as c:
            r = await c.get(
                "/.well-known/oauth-protected-resource/mcp/agent",
                headers={"Host": "tenant.kanban.local"},
            )
            return r.status_code, r.headers["cache-control"], r.json()["resource"]

    async def _probe_evil(idx: int) -> tuple[int, str, str]:
        t = httpx.ASGITransport(app=auth_app, client=("198.51.100.1", 52000 + idx))
        async with httpx.AsyncClient(transport=t, base_url="http://evil.attacker.com") as c:
            r = await c.get(
                "/.well-known/oauth-protected-resource/mcp/agent",
                headers={"Host": "evil.attacker.com"},
            )
            return r.status_code, r.headers["cache-control"], r.text

    valid_tasks = [_probe_valid(i) for i in range(10)]
    evil_tasks = [_probe_evil(i) for i in range(10)]
    results = await asyncio.gather(*valid_tasks, *evil_tasks)

    for status, cc, resource in results[:10]:
        assert status == 200
        assert cc == "no-store"
        assert resource == "https://tenant.kanban.local/mcp/agent"
    for status, cc, body_text in results[10:]:
        assert status == 421
        assert cc == "no-store"
        assert "evil.attacker.com" not in body_text

    root_meta = build_protected_resource_metadata(
        "mcp", "https://tenant.kanban.local/", exact_mcp_root=True
    )
    assert root_meta is not None
    assert root_meta["resource"] == "https://tenant.kanban.local/mcp"
