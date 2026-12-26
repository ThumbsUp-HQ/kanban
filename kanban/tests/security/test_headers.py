"""Unit tests for security headers middleware, CSP, and standalone.

Validates CSP manifest-src, HSTS, host punycode, and standalone cleartext blocking.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import httpx
import pytest
from fastapi import FastAPI, Response
from starlette.datastructures import Headers

from deploy.standalone.entrypoint import build_uvicorn_command
from kanban.app import create_app
from kanban.security.headers import (
    CSP_POLICY,
    SecurityHeadersMiddleware,
    _extract_host,
    _has_forwarded_https_proto,
    _is_host_allowed,
    _is_https_request,
    _normalize_host_idna,
    _parse_trusted_networks,
    build_csp_policy,
)
from kanban.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.types import Message, Receive, Scope, Send


@pytest.fixture
def dummy_dist(tmp_path: Path) -> Path:
    """Fixture providing minimal dist directory with index.html."""
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
    return dist_dir


@pytest.mark.asyncio
async def test_security_headers_present_and_manifest_src(dummy_dist: Path) -> None:
    """Test all responses carry canonical CSP with manifest-src 'self' and hardening headers."""
    assert "manifest-src 'self';" in CSP_POLICY
    assert "trusted-types kanban-sanitizer kanban-worker dompurify;" in CSP_POLICY
    assert "'allow-duplicates'" not in CSP_POLICY

    settings = Settings(web_dist=dummy_dist, deployment_mode="production")
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        endpoints_to_test = [
            "/api/v1/health",
            "/api/unknown",
            "/sse",
            "/mcp/agent",
        ]
        for ep in endpoints_to_test:
            resp = await client.get(ep)
            csp = resp.headers.get("content-security-policy")
            assert csp == CSP_POLICY
            assert "manifest-src 'self';" in (csp or "")
            assert "img-src 'self' blob: data:;" in (csp or "")
            assert "data:image/" not in (csp or "")
            assert resp.headers.get("x-content-type-options") == "nosniff"
            assert resp.headers.get("referrer-policy") == "no-referrer"
            assert resp.headers.get("x-frame-options") == "DENY"
            assert resp.headers.get("cross-origin-opener-policy") == "same-origin"
            assert resp.headers.get("cross-origin-resource-policy") == "same-origin"
            assert (
                resp.headers.get("permissions-policy") == "camera=(), microphone=(), geolocation=()"
            )
            assert (
                resp.headers.get("strict-transport-security")
                == "max-age=63072000; includeSubDomains"
            )


@pytest.mark.asyncio
async def test_hsts_behavior_production_vs_standalone(dummy_dist: Path) -> None:
    """Test HSTS is present in production mode and strictly omitted in standalone mode."""
    prod_app = create_app(Settings(web_dist=dummy_dist, deployment_mode="production"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=prod_app), base_url="http://localhost"
    ) as prod_client:
        r_prod = await prod_client.get("/api/v1/health")
        assert "strict-transport-security" in r_prod.headers

    standalone_app = create_app(Settings(web_dist=dummy_dist, deployment_mode="standalone"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=standalone_app), base_url="http://localhost"
    ) as standalone_client:
        r_standalone = await standalone_client.get("/api/v1/health")
        assert "strict-transport-security" not in r_standalone.headers


@pytest.mark.asyncio
async def test_inner_app_headers_replaced_never_duplicated() -> None:
    """Test inner application headers are overwritten by security middleware."""
    inner_app = FastAPI()

    @inner_app.get("/custom")
    def custom_endpoint() -> Response:
        resp = Response(content="ok", media_type="text/plain")
        resp.headers["X-Frame-Options"] = "SAMEORIGIN"
        resp.headers["X-Content-Type-Options"] = "sniff-allowed"
        resp.headers["Content-Security-Policy"] = "default-src 'self'"
        return resp

    settings = Settings(deployment_mode="production")
    inner_app.add_middleware(SecurityHeadersMiddleware, settings=settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=inner_app), base_url="http://localhost"
    ) as client:
        resp = await client.get("/custom")
        assert resp.status_code == 200
        assert resp.headers.get("x-frame-options") == "DENY"
        assert (
            resp.headers.get("content-security-policy")
            == "default-src 'self'; frame-ancestors 'none'"
        )


@pytest.mark.asyncio
async def test_standalone_cleartext_blocking_and_allowed_hosts(dummy_dist: Path) -> None:
    """Test standalone cleartext HTTP blocking logic and allowed host overrides."""
    settings = Settings(
        web_dist=dummy_dist,
        deployment_mode="standalone",
        block_cleartext_http=True,
        standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1"}),
    )
    app = create_app(settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        # Localhost allowed
        r_allowed = await client.get("/api/v1/health", headers={"Host": "localhost:8080"})
        assert r_allowed.status_code == 200

        # Disallowed external host blocked with 403 problem json
        r_blocked = await client.get("/api/v1/health", headers={"Host": "public.example.com:8080"})
        assert r_blocked.status_code == 403
        data = r_blocked.json()
        assert data["title"] == "CLEARTEXT_HTTP_BLOCKED"

        # Missing host header returns 400
        r_no_host = await client.get("/api/v1/health", headers={"Host": ""})
        assert r_no_host.status_code == 400


@pytest.mark.asyncio
async def test_non_http_scope_passthrough() -> None:
    """Test non-http scope (lifespan) passes through middleware cleanly."""
    called = False

    async def dummy_app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        nonlocal called
        called = True

    settings = Settings(deployment_mode="production")
    mw = SecurityHeadersMiddleware(dummy_app, settings=settings)

    scope: Scope = {"type": "lifespan"}

    async def receive() -> Message:
        return {"type": "lifespan.startup"}

    async def send(_msg: Message) -> None:
        pass

    await mw(scope, receive, send)
    assert called is True


def test_host_extraction_ipv6_and_ports() -> None:
    """Test _extract_host with IPv4, ports, and IPv6 brackets."""
    assert _extract_host("localhost:8080") == "localhost"
    assert _extract_host("example.com") == "example.com"
    assert _extract_host("[::1]:8080") == "[::1]"
    assert _extract_host("[2001:db8::1]") == "[2001:db8::1]"
    assert _extract_host("[malformed-ipv6:8080") == "[malformed-ipv6"


@pytest.mark.asyncio
async def test_standalone_https_passes_cleartext_block(dummy_dist: Path) -> None:
    """Test HTTPS request via trusted proxy bypasses standalone cleartext blocking."""
    settings = Settings(
        web_dist=dummy_dist,
        deployment_mode="standalone",
        block_cleartext_http=True,
        standalone_cleartext_hosts=frozenset({"localhost"}),
        trusted_proxies="127.0.0.1/32",
    )
    app = create_app(settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        # Request with X-Forwarded-Proto: https from trusted proxy passes for non-whitelisted host
        r_fwd = await client.get(
            "/api/v1/health",
            headers={"Host": "public.example.com:8080", "X-Forwarded-Proto": "https"},
        )
        assert r_fwd.status_code == 200


def test_forwarded_https_proto_parsing() -> None:
    """Test RFC 7239 Forwarded header parsing."""
    assert _has_forwarded_https_proto("for=192.0.2.1;proto=https;by=203.0.113.43") is True
    assert _has_forwarded_https_proto('for=192.0.2.1;proto="https"') is True
    assert _has_forwarded_https_proto("for=192.0.2.1;proto=http") is False
    assert _has_forwarded_https_proto("for=192.0.2.1") is False


def test_is_https_request_helpers() -> None:
    """Test _is_https_request with scheme and trusted-proxy forwarding headers."""
    trusted_scope = {"type": "http", "scheme": "http", "client": ("127.0.0.1", 12345)}

    headers_https = Headers({"x-forwarded-proto": "https"})
    assert _is_https_request(trusted_scope, headers_https, trusted_proxies="127.0.0.1/32") is True
    assert _is_https_request({"type": "http", "scheme": "http"}, headers_https) is False

    headers_scheme = Headers({"x-forwarded-scheme": "https"})
    assert _is_https_request(trusted_scope, headers_scheme, trusted_proxies="127.0.0.1/32") is True

    headers_fwd = Headers({"forwarded": "proto=https"})
    assert _is_https_request(trusted_scope, headers_fwd, trusted_proxies="127.0.0.1/32") is True

    headers_direct = Headers()
    assert _is_https_request({"type": "http", "scheme": "https"}, headers_direct) is True
    assert _is_https_request({"type": "http", "scheme": "http"}, headers_direct) is False


def test_idna_punycode_normalization_and_allowed_hosts() -> None:
    """Test IDNA punycode candidates generation and allowed check."""
    hosts = _normalize_host_idna("👍kanban.hackedyour.info")
    assert any("xn--" in h for h in hosts)

    allowed = frozenset({"xn--kanban-2e54e.hackedyour.info"})
    assert _is_host_allowed("👍kanban.hackedyour.info", allowed) is True
    assert _is_host_allowed("other.example.com", allowed) is False


def test_parse_trusted_networks() -> None:
    """Test _parse_trusted_networks parsing valid and invalid network strings."""
    nets = _parse_trusted_networks("127.0.0.1, 10.0.0.0/8, 192.168.1.0/24, invalid-ip")
    assert len(nets) == 3


def test_uvicorn_command_building(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test build_uvicorn_command with environment overrides."""
    monkeypatch.delenv("KB_FORWARDED_ALLOW_IPS", raising=False)
    monkeypatch.delenv("KB_TRUSTED_PROXIES", raising=False)
    monkeypatch.delenv("KANBAN_TRUSTED_PROXIES", raising=False)
    cmd = build_uvicorn_command()
    assert "--forwarded-allow-ips=" in cmd


def test_build_csp_policy_variants_and_idna() -> None:
    """Verify build_csp_policy pins wss/ws authority and normalizes IDNA/IPv6 hosts."""
    # 1. None or default production placeholder -> exact CSP_POLICY
    assert build_csp_policy(None) == CSP_POLICY
    assert build_csp_policy(Settings(deployment_mode="production")) == CSP_POLICY

    # 2. Explicit HTTPS public_origin
    https_csp = build_csp_policy(
        Settings(deployment_mode="production", public_origin="https://kanban.example.com:8443")
    )
    assert "connect-src 'self' wss://kanban.example.com:8443;" in https_csp
    assert "ws://" not in https_csp

    # 3. Explicit HTTP standalone public_origin emits both wss:// and ws://
    http_csp = build_csp_policy(
        Settings(deployment_mode="standalone", public_origin="http://localhost:8080")
    )
    assert "connect-src 'self' wss://localhost:8080 ws://localhost:8080;" in http_csp

    # 4. IPv6 authority support
    ipv6_csp = build_csp_policy(
        Settings(
            deployment_mode="standalone",
            block_cleartext_http=False,
            public_origin="http://[::1]:8443",
        )
    )
    assert "connect-src 'self' wss://[::1]:8443 ws://[::1]:8443;" in ipv6_csp

    # 5. IDNA/Punycode normalization
    idna_csp = build_csp_policy(
        Settings(deployment_mode="production", public_origin="https://👍kanban.example.com")
    )
    assert "connect-src 'self' wss://xn--kanban-2e54e.example.com;" in idna_csp

    # 6. Non-placeholder public_base_url fallback
    base_url_csp = build_csp_policy(
        Settings(deployment_mode="production", public_base_url="https://board.corp.internal")
    )
    assert "connect-src 'self' wss://board.corp.internal;" in base_url_csp


@pytest.mark.parametrize(
    "bad_origin",
    [
        "ftp://kanban.example.com",
        "https://user@kanban.example.com",
        "https://kanban.example.com:99999",
        "https://kanban.example.com:0",
        "https://kanban.example.com;script-src",
        "https://kanban.example.com/subpath",
        "https://kanban.example.com?query=1",
        "https://kanban.example.com#frag",
        "https://kanban.example.com/;script-src",
        "https://kanban.example.com/path with spaces",
        "https://kanban.example.com\nX-Inject: 1",
        "https://*",
        "https://",
        "https://:8443",
        "https://invalid..idna",
    ],
)
def test_build_csp_policy_rejects_malformed_origins(bad_origin: str) -> None:
    """Verify build_csp_policy rejects unsafe characters, schemes, and invalid ports."""
    fake_settings = SimpleNamespace(
        public_origin=bad_origin, public_base_url="https://kanban.example"
    )
    with pytest.raises(ValueError, match=r".+"):
        build_csp_policy(fake_settings)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_middleware_emits_dynamic_csp_on_ok_and_problem(dummy_dist: Path) -> None:
    """Verify SecurityHeadersMiddleware emits built CSP on normal and _send_problem responses."""
    settings = Settings(
        web_dist=dummy_dist,
        deployment_mode="standalone",
        block_cleartext_http=True,
        public_origin="http://localhost:8080",
    )
    app = create_app(settings)
    expected_csp = build_csp_policy(settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8080"
    ) as client:
        ok_resp = await client.get("/api/v1/health", headers={"Host": "localhost:8080"})
        assert ok_resp.status_code == 200
        assert ok_resp.headers.get("content-security-policy") == expected_csp

        err_resp = await client.get("/api/v1/health", headers={"Host": "public.example.com"})
        assert err_resp.status_code == 403
        assert err_resp.headers.get("content-security-policy") == expected_csp
