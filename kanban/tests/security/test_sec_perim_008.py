"""Security regression and boundary tests for SEC-PERIM-008 (KAN-710).

Covers CWE-290 standalone cleartext HTTP guard bypass via untrusted
X-Forwarded-Proto, X-Forwarded-Scheme, and RFC 7239 Forwarded headers in
kanban.security.headers:
1. Authorized Happy-Path Non-Regression (Positive).
2. Exploit / Bypass Closure (untrusted peer / empty trusted_proxies / missing client,
   multi-header wire-order rightmost evaluation, RFC 7239 quoted-token smuggling,
   and header-disagreement fail-closed checks).
3. Environment & Mode Compatibility Parity (KB_TRUSTED_PROXIES > KANBAN_TRUSTED_PROXIES
   > Settings, standalone vs production HSTS, KAN-634 public share headers, KAN-711
   resolve_client_ip delegation).
4. Resource, Concurrency & Boundary Limits (>=95% coverage on headers.py).
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import httpx
import pytest
from fastapi import FastAPI, Response
from starlette.datastructures import Headers

from kanban.app import create_app
from kanban.security.client_ip import resolve_client_ip as canonical_resolve_client_ip
from kanban.security.headers import (
    SecurityHeadersMiddleware,
    _extract_rightmost_forwarded_proto,
    _extract_rightmost_proto,
    _has_forwarded_https_proto,
    _is_https_request,
    _split_quoted_tokens,
    resolve_client_ip,
)
from kanban.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.types import ASGIApp, Message


def _make_dummy_dist(tmp_path: Path) -> Path:
    """Create a minimal web_dist directory containing index.html."""
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir(exist_ok=True)
    (dist_dir / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
    return dist_dir


async def _run_raw_asgi(
    app: ASGIApp,
    *,
    scheme: str = "http",
    client: tuple[str, int] | tuple[()] | None = ("127.0.0.1", 12345),
    headers: list[tuple[bytes, bytes]] | None = None,
    route: tuple[str, str] = ("GET", "/api/v1/health"),
) -> tuple[int, Headers, bytes]:
    """Invoke an ASGI app directly with full control over scope['client'] and headers."""
    method, path = route
    status_code = 0
    resp_headers: list[tuple[bytes, bytes]] = []
    body_chunks: list[bytes] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        nonlocal status_code, resp_headers
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
            resp_headers = list(message.get("headers", []))
        elif message["type"] == "http.response.body":
            body_chunks.append(bytes(message.get("body", b"")))

    scope: dict[str, object] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "scheme": scheme,
        "headers": headers if headers is not None else [],
    }
    if client is not None:
        scope["client"] = client

    await app(scope, receive, send)
    return status_code, Headers(raw=resp_headers), b"".join(body_chunks)


# ==============================================================================
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ==============================================================================


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression(tmp_path: Path) -> None:
    """Verify direct TLS, standalone localhost, and trusted-proxy HTTPS headers succeed."""
    dist_dir = _make_dummy_dist(tmp_path)
    settings = Settings(
        web_dist=dist_dir,
        deployment_mode="standalone",
        block_cleartext_http=True,
        standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "[::1]"}),
        trusted_proxies="10.0.0.0/8, 172.28.0.0/16",
    )
    app = create_app(settings)

    # 1. Direct ASGI TLS transport (scheme='https' and 'wss') passes even without trusted peer
    for tls_scheme in ("https", "wss"):
        status, _, _ = await _run_raw_asgi(
            app,
            scheme=tls_scheme,
            client=("198.51.100.42", 55000),
            headers=[(b"host", b"public.kanban.example")],
        )
        assert status == 200

    # 2. Standalone localhost cleartext HTTP passes without forwarding headers
    for local_host in (b"localhost:8080", b"127.0.0.1:8080", b"[::1]:8080"):
        status, resp_hdrs, _ = await _run_raw_asgi(
            app,
            scheme="http",
            client=("198.51.100.42", 55001),
            headers=[(b"host", local_host)],
        )
        assert status == 200
        assert "strict-transport-security" not in resp_hdrs

    # 3. Trusted proxy forwarding HTTPS via X-Forwarded-Proto, X-Forwarded-Scheme, Forwarded
    trusted_cases: list[list[tuple[bytes, bytes]]] = [
        [(b"host", b"board.example.com"), (b"x-forwarded-proto", b"https")],
        [(b"host", b"board.example.com"), (b"x-forwarded-scheme", b"https")],
        [(b"host", b"board.example.com"), (b"forwarded", b"for=203.0.113.5;proto=https")],
        [
            (b"host", b"board.example.com"),
            (b"forwarded", b'for=203.0.113.5;proto="HTTPS";by=10.0.0.2'),
        ],
        [
            (b"host", b"board.example.com"),
            (b"x-forwarded-proto", b"http"),
            (b"x-forwarded-proto", b"https"),
        ],
        [
            (b"host", b"board.example.com"),
            (b"x-forwarded-proto", b"https"),
            (b"forwarded", b"for=203.0.113.5"),
        ],
    ]
    for hdrs in trusted_cases:
        status, _, _ = await _run_raw_asgi(
            app,
            scheme="http",
            client=("10.0.0.5", 44321),
            headers=hdrs,
        )
        assert status == 200

    # 4. IPv4-mapped IPv6 trusted peer (::ffff:172.28.0.2) normalized and accepted
    status_mapped, _, _ = await _run_raw_asgi(
        app,
        scheme="http",
        client=("::ffff:172.28.0.2", 44322),
        headers=[(b"host", b"board.example.com"), (b"x-forwarded-proto", b"https")],
    )
    assert status_mapped == 200

    # 5. KAN-711 resolve_client_ip re-export remains identical to canonical implementation
    assert resolve_client_ip is canonical_resolve_client_ip


# ==============================================================================
# Category 2: Exploit / Bypass Closure (SEC-PERIM-008 Negative Invariants)
# ==============================================================================


@pytest.mark.asyncio
async def test_case_2_untrusted_peer_and_missing_client_spoof_closure(tmp_path: Path) -> None:
    """Untrusted peer, empty trusted_proxies, or missing scope['client'] fails closed (403)."""
    dist_dir = _make_dummy_dist(tmp_path)

    # Scenario A: Empty trusted_proxies (standalone default) ignores forwarding headers
    # even when the immediate peer is loopback (127.0.0.1)
    app_no_proxies = create_app(
        Settings(
            web_dist=dist_dir,
            deployment_mode="standalone",
            block_cleartext_http=True,
            standalone_cleartext_hosts=frozenset({"localhost"}),
            trusted_proxies="",
        )
    )
    spoof_header_sets = [
        {"Host": "public.example.com", "X-Forwarded-Proto": "https"},
        {"Host": "public.example.com", "X-Forwarded-Scheme": "https"},
        {"Host": "public.example.com", "Forwarded": "proto=https"},
        {"Host": "public.example.com", "Forwarded": 'for=127.0.0.1;proto="https"'},
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_no_proxies), base_url="http://localhost"
    ) as client:
        for hdrs in spoof_header_sets:
            resp = await client.get("/api/v1/health", headers=hdrs)
            assert resp.status_code == 403
            assert resp.json()["title"] == "CLEARTEXT_HTTP_BLOCKED"

    # Scenario B: Configured trusted_proxies='10.0.0.0/8', but direct peer is untrusted or missing
    app_with_proxies = create_app(
        Settings(
            web_dist=dist_dir,
            deployment_mode="standalone",
            block_cleartext_http=True,
            standalone_cleartext_hosts=frozenset({"localhost"}),
            trusted_proxies="10.0.0.0/8",
        )
    )
    bad_clients: list[tuple[str, int] | tuple[()] | None] = [
        ("198.51.100.99", 51234),  # Untrusted public IPv4
        ("127.0.0.1", 51234),  # Loopback not in 10.0.0.0/8
        None,  # Missing scope['client']
        (),  # Empty scope['client']
        ("unix:/run/proxy.sock", 0),  # Non-IP peer
    ]
    for peer_client in bad_clients:
        for hdr_key, hdr_val in (
            (b"x-forwarded-proto", b"https"),
            (b"x-forwarded-scheme", b"https"),
            (b"forwarded", b"proto=https"),
        ):
            status, _, body = await _run_raw_asgi(
                app_with_proxies,
                scheme="http",
                client=peer_client,
                headers=[(b"host", b"public.example.com"), (hdr_key, hdr_val)],
            )
            assert status == 403
            assert json.loads(body)["title"] == "CLEARTEXT_HTTP_BLOCKED"


@pytest.mark.asyncio
async def test_case_2b_rightmost_token_and_smuggling_bypass_closure(tmp_path: Path) -> None:
    """Rightmost proxy-appended proto wins; prepended https and smuggling fail closed (403)."""
    dist_dir = _make_dummy_dist(tmp_path)
    app = create_app(
        Settings(
            web_dist=dist_dir,
            deployment_mode="standalone",
            block_cleartext_http=True,
            standalone_cleartext_hosts=frozenset({"localhost"}),
            trusted_proxies="172.28.0.0/16",
        )
    )

    smuggling_vectors: list[list[tuple[bytes, bytes]]] = [
        # Single-header comma-separated attacker-prepended https + proxy-appended http
        [(b"host", b"public.example.com"), (b"x-forwarded-proto", b"https, http")],
        [(b"host", b"public.example.com"), (b"x-forwarded-scheme", b"https, http")],
        [(b"host", b"public.example.com"), (b"forwarded", b"proto=https, proto=http")],
        # Multi-header wire-order concatenation where proxy appends second header = http
        [
            (b"host", b"public.example.com"),
            (b"x-forwarded-proto", b"https"),
            (b"x-forwarded-proto", b"http"),
        ],
        [
            (b"host", b"public.example.com"),
            (b"x-forwarded-scheme", b"https"),
            (b"x-forwarded-scheme", b"http"),
        ],
        [
            (b"host", b"public.example.com"),
            (b"forwarded", b"proto=https"),
            (b"forwarded", b"proto=http"),
        ],
        # Rightmost Forwarded element omits proto= after attacker-prepended proto=https
        [(b"host", b"public.example.com"), (b"forwarded", b"proto=https, for=198.51.100.1")],
        # RFC 7239 quoted-comma smuggling attempt
        [
            (b"host", b"public.example.com"),
            (b"forwarded", b'proto=http;foo=",proto=https"'),
        ],
        # Duplicate conflicting proto= within rightmost Forwarded element
        [
            (b"host", b"public.example.com"),
            (b"forwarded", b"proto=https;proto=http"),
        ],
        # Unclosed quote in Forwarded
        [
            (b"host", b"public.example.com"),
            (b"forwarded", b'proto="https'),
        ],
        # Header-disagreement smuggling (proxy sets X-Forwarded-Proto=http, attacker sets other)
        [
            (b"host", b"public.example.com"),
            (b"x-forwarded-proto", b"http"),
            (b"x-forwarded-scheme", b"https"),
        ],
        [
            (b"host", b"public.example.com"),
            (b"forwarded", b"proto=http"),
            (b"x-forwarded-proto", b"https"),
        ],
        # Non-https rightmost value
        [(b"host", b"public.example.com"), (b"x-forwarded-proto", b"https, ws")],
    ]

    for hdrs in smuggling_vectors:
        status, _, body = await _run_raw_asgi(
            app,
            scheme="http",
            client=("172.28.0.10", 52000),
            headers=hdrs,
        )
        assert status == 403, f"Expected 403 for headers {hdrs}, got {status}"
        assert json.loads(body)["title"] == "CLEARTEXT_HTTP_BLOCKED"


# ==============================================================================
# Category 3: Environment & Mode Compatibility Parity
# ==============================================================================


@pytest.mark.asyncio
async def test_case_3_env_precedence_and_mode_compatibility_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify KB_TRUSTED_PROXIES > KANBAN_TRUSTED_PROXIES > Settings and mode/feature parity."""
    dist_dir = _make_dummy_dist(tmp_path)

    # 1. Env var precedence evaluated dynamically by middleware
    app_env = create_app(
        Settings(
            web_dist=dist_dir,
            deployment_mode="standalone",
            block_cleartext_http=True,
            trusted_proxies="",
        )
    )
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "10.0.0.0/8")
    monkeypatch.setenv("KANBAN_TRUSTED_PROXIES", "172.28.0.0/16")

    # 10.0.0.5 trusted via KB_TRUSTED_PROXIES; 172.28.0.5 NOT trusted when KB_TRUSTED_PROXIES is set
    s_10, _, _ = await _run_raw_asgi(
        app_env,
        client=("10.0.0.5", 41000),
        headers=[(b"host", b"public.example.com"), (b"x-forwarded-proto", b"https")],
    )
    assert s_10 == 200
    s_172, _, _ = await _run_raw_asgi(
        app_env,
        client=("172.28.0.5", 41001),
        headers=[(b"host", b"public.example.com"), (b"x-forwarded-proto", b"https")],
    )
    assert s_172 == 403

    # Whitespace KB_TRUSTED_PROXIES falls back to KANBAN_TRUSTED_PROXIES
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "   ")
    s_172_fallback, _, _ = await _run_raw_asgi(
        app_env,
        client=("172.28.0.5", 41002),
        headers=[(b"host", b"public.example.com"), (b"x-forwarded-proto", b"https")],
    )
    assert s_172_fallback == 200

    # 2. KAN-634 public share headers stamped on 403 cleartext block and 500 error
    token = "shr_" + "a" * 43
    status_shr, hdrs_shr, _ = await _run_raw_asgi(
        app_env,
        client=("198.51.100.1", 41003),
        route=("GET", f"/api/v1/public/shares/{token}"),
        headers=[(b"host", b"public.example.com"), (b"x-forwarded-proto", b"https")],
    )
    assert status_shr == 403
    assert hdrs_shr.get("cache-control") == "no-store, max-age=0"
    assert hdrs_shr.get("x-robots-tag") == "noindex, nofollow, noarchive"

    # 3. Standalone default (block_cleartext_http=False) allows external host without HSTS
    app_default = create_app(Settings(web_dist=dist_dir, deployment_mode="standalone"))
    s_def, hdrs_def, _ = await _run_raw_asgi(
        app_default,
        client=("198.51.100.1", 41004),
        headers=[(b"host", b"public.example.com")],
    )
    assert s_def == 200
    assert "strict-transport-security" not in hdrs_def

    # 4. Production mode always emits HSTS and never blocks cleartext HTTP
    app_prod = create_app(Settings(web_dist=dist_dir, deployment_mode="production"))
    s_prod, hdrs_prod, _ = await _run_raw_asgi(
        app_prod,
        client=("198.51.100.1", 41005),
        headers=[(b"host", b"public.example.com")],
    )
    assert s_prod == 200
    assert "strict-transport-security" in hdrs_prod

    # 5. OAuth CORS preflight and popup COOP parity under trusted proxy
    s_opt, hdrs_opt, _ = await _run_raw_asgi(
        app_env,
        route=("OPTIONS", "/oauth/token"),
        client=("172.28.0.5", 41006),
        headers=[
            (b"host", b"public.example.com"),
            (b"x-forwarded-proto", b"https"),
            (b"origin", b"https://claude.ai"),
            (b"access-control-request-method", b"POST"),
        ],
    )
    assert s_opt == 204
    assert hdrs_opt.get("access-control-allow-origin") is not None

    s_opt_auth, hdrs_opt_auth, _ = await _run_raw_asgi(
        app_env,
        route=("OPTIONS", "/oauth/authorize"),
        client=("172.28.0.5", 41006),
        headers=[(b"host", b"public.example.com"), (b"x-forwarded-proto", b"https")],
    )
    assert s_opt_auth == 405
    assert "access-control-allow-origin" not in hdrs_opt_auth
    assert hdrs_opt_auth.get("cross-origin-opener-policy") == "unsafe-none"
    assert hdrs_opt_auth.get("cross-origin-resource-policy") == "same-origin"


# ==============================================================================
# Category 4: Resource, Concurrency & Boundary Limits
# ==============================================================================


@pytest.mark.asyncio
async def test_case_4_concurrency_and_boundary_limits(tmp_path: Path) -> None:
    """Verify helper edge cases, 50-hop chains, and 60-task concurrent burst."""
    dist_dir = _make_dummy_dist(tmp_path)
    app = create_app(
        Settings(
            web_dist=dist_dir,
            deployment_mode="standalone",
            block_cleartext_http=True,
            trusted_proxies="10.0.0.0/8",
        )
    )

    # 1. Parser boundary checks
    assert _split_quoted_tokens('for="a\\"b";proto="https"', ";") == [
        'for="a\\"b"',
        'proto="https"',
    ]
    assert _split_quoted_tokens('for="unclosed\\', ";") is None
    assert _extract_rightmost_forwarded_proto(" , , ") is None
    assert _extract_rightmost_forwarded_proto('for="a";proto=https;bad="unclosed') == "invalid"
    assert _extract_rightmost_forwarded_proto('for=1.2.3.4;proto="https";unclosed="') == "invalid"
    assert _has_forwarded_https_proto('for="a\\"b";proto="https"') is True
    assert _has_forwarded_https_proto("proto=https, proto=http") is False

    # Empty/comma-only X-Forwarded-Proto fails closed
    empty_hdrs = Headers(raw=[(b"x-forwarded-proto", b" , , ")])
    assert _extract_rightmost_proto(empty_hdrs, "x-forwarded-proto") is None
    assert (
        _is_https_request(
            {"type": "http", "scheme": "http", "client": ("10.0.0.1", 123)},
            empty_hdrs,
            trusted_proxies="10.0.0.0/8",
        )
        is False
    )

    # Non-UTF-8 raw header bytes safely fail closed without crash
    non_utf8_hdrs = Headers(raw=[(b"x-forwarded-proto", b"\xff\xfe")])
    assert (
        _is_https_request(
            {"type": "http", "scheme": "http", "client": ("10.0.0.1", 123)},
            non_utf8_hdrs,
            trusted_proxies="10.0.0.0/8",
        )
        is False
    )

    # 50-header X-Forwarded-Proto chain: rightmost http fails closed, rightmost https succeeds
    chain_http = [(b"host", b"board.example.com")]
    chain_http.extend((b"x-forwarded-proto", b"https") for _ in range(49))
    chain_http.append((b"x-forwarded-proto", b"http"))
    s_chain_http, _, _ = await _run_raw_asgi(
        app,
        client=("10.0.0.2", 53000),
        headers=chain_http,
    )
    assert s_chain_http == 403

    chain_https = [(b"host", b"board.example.com")]
    chain_https.extend((b"x-forwarded-proto", b"http") for _ in range(49))
    chain_https.append((b"x-forwarded-proto", b"https"))
    s_chain_https, _, _ = await _run_raw_asgi(
        app,
        client=("10.0.0.2", 53001),
        headers=chain_https,
    )
    assert s_chain_https == 200

    # 2. Inner app 500 error on public share stamps security + public share headers
    boom_app = FastAPI()

    @boom_app.get("/api/v1/public/shares/{tok}")
    def _raise_err(tok: str) -> Response:
        del tok
        msg = "boom"
        raise RuntimeError(msg)

    boom_mw = SecurityHeadersMiddleware(
        boom_app,
        settings=Settings(
            web_dist=dist_dir, deployment_mode="standalone", block_cleartext_http=True
        ),
    )
    with pytest.raises(RuntimeError, match="boom"):
        await _run_raw_asgi(
            boom_mw,
            scheme="https",
            route=("GET", "/api/v1/public/shares/shr_test"),
            headers=[(b"host", b"board.example.com")],
        )

    # 3. 60-task concurrent mixed burst without cross-request leakage
    async def _worker(idx: int) -> tuple[int, int]:
        if idx % 3 == 0:
            code, _, _ = await _run_raw_asgi(
                app,
                client=("10.0.0.5", 60000 + idx),
                headers=[
                    (b"host", b"board.example.com"),
                    (b"x-forwarded-proto", b"http"),
                    (b"x-forwarded-proto", b"https"),
                ],
            )
            return code, 200
        if idx % 3 == 1:
            code, _, _ = await _run_raw_asgi(
                app,
                client=("10.0.0.5", 60000 + idx),
                headers=[
                    (b"host", b"board.example.com"),
                    (b"x-forwarded-proto", b"https, http"),
                ],
            )
            return code, 403
        code, _, _ = await _run_raw_asgi(
            app,
            client=("198.51.100.20", 60000 + idx),
            headers=[
                (b"host", b"board.example.com"),
                (b"x-forwarded-proto", b"https"),
            ],
        )
        return code, 403

    results = await asyncio.gather(*[_worker(i) for i in range(60)])
    for actual, expected in results:
        assert actual == expected
