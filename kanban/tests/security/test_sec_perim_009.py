"""Security regression and boundary tests for SEC-PERIM-009 (KAN-711).

Covers CWE-348 client IP spoofing mitigations in kanban.security.client_ip and
kanban.security.headers:
1. Authorized Happy-Path Non-Regression (Positive).
2. Exploit / Bypass Closure (multi-header XFF wire-order joining, X-Real-IP removal,
   fail-closed missing/empty scope['client'], and single canonical resolver parity).
3. Environment & Mode Compatibility Parity (KB_TRUSTED_PROXIES / KANBAN_TRUSTED_PROXIES
   precedence, settings fallback, ASGITransport behavior).
4. Resource, Concurrency & Boundary Limits (>=95% coverage on client_ip.py and headers.py).
"""

from __future__ import annotations

import asyncio
import ipaddress
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi import FastAPI, Request
from starlette.datastructures import Headers

if TYPE_CHECKING:
    from starlette.types import Message

from kanban.security import client_ip as client_ip_mod
from kanban.security import headers as headers_mod
from kanban.security.boundary import CredentialBoundary
from kanban.security.client_ip import resolve_client_ip
from kanban.security.headers import (
    _get_raw_trusted_proxies as headers_get_raw_trusted_proxies,
)
from kanban.security.headers import (
    resolve_client_ip as headers_resolve_client_ip,
)


def _make_scope(
    client: tuple[str | None, int] | tuple[()] | None = ("127.0.0.1", 12345),
    headers: list[tuple[bytes, bytes]] | Headers | None = None,
) -> dict[str, Any]:
    """Build an ASGI HTTP scope for IP resolution tests."""
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": "/api/v1/health",
        "headers": headers if headers is not None else [],
    }
    if client is not None:
        scope["client"] = client
    return scope


# ==============================================================================
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ==============================================================================


def test_case_1_authorized_happy_path_non_regression() -> None:
    """Verify single/multi-hop trusted XFF chains, direct peers, and IPv6 bucketing."""
    trusted = "10.0.0.0/8, 172.28.0.0/16"

    # Direct untrusted IPv4 peer
    direct_v4 = _make_scope(client=("198.51.100.42", 55001))
    assert resolve_client_ip(direct_v4, trusted) == "198.51.100.42"
    assert headers_resolve_client_ip(direct_v4, trusted) == "198.51.100.42"

    # Direct untrusted IPv6 peer bucketed to /64
    direct_v6 = _make_scope(client=("2001:db8:abcd:12::99", 55002))
    assert resolve_client_ip(direct_v6, trusted) == "2001:db8:abcd:12::/64"

    # Single-hop trusted proxy forwarding IPv4 client
    single_hop = _make_scope(
        client=("10.0.0.2", 55003),
        headers=[(b"x-forwarded-for", b"203.0.113.10")],
    )
    assert resolve_client_ip(single_hop, trusted) == "203.0.113.10"
    assert headers_resolve_client_ip(single_hop, trusted) == "203.0.113.10"

    # Multi-hop trusted proxy chain traversed right-to-left
    multi_hop = _make_scope(
        client=("172.28.0.2", 55004),
        headers=[(b"x-forwarded-for", b"198.51.100.77, 10.0.0.5, 172.28.0.10")],
    )
    assert resolve_client_ip(multi_hop, trusted) == "198.51.100.77"
    assert headers_resolve_client_ip(multi_hop, trusted) == "198.51.100.77"

    # Starlette Request wrapper and Headers object with multiple XFF tuples
    raw_headers = Headers(
        raw=[
            (b"host", b"kanban.example"),
            (b"x-forwarded-for", b"198.51.100.88"),
            (b"x-forwarded-for", b"10.0.0.9"),
        ]
    )

    class _RequestWrapper:
        def __init__(self, inner_scope: dict[str, Any]) -> None:
            self.scope = inner_scope

    wrapped = _RequestWrapper(_make_scope(client=("172.28.0.3", 1234), headers=raw_headers))
    assert resolve_client_ip(wrapped, trusted) == "198.51.100.88"  # type: ignore[arg-type]
    assert headers_resolve_client_ip(wrapped, trusted) == "198.51.100.88"  # type: ignore[arg-type]


# ==============================================================================
# Category 2: Exploit / Bypass Closure (SEC-PERIM-009 Negative Invariants)
# ==============================================================================


def test_case_2_multi_header_xff_spoof_closure() -> None:
    """Attacker-prepended early X-Forwarded-For header cannot override proxy-appended XFF."""
    trusted = "10.0.0.0/8, 172.28.0.0/16"

    # Exact exploit vector: early attacker XFF + proxy-appended second XFF
    multi_hdr_scope = _make_scope(
        client=("172.28.0.2", 44444),
        headers=[
            (b"x-forwarded-for", b"1.2.3.4"),
            (b"host", b"kanban.example"),
            (b"x-forwarded-for", b"198.51.100.77"),
        ],
    )
    assert resolve_client_ip(multi_hdr_scope, trusted) == "198.51.100.77"
    assert headers_resolve_client_ip(multi_hdr_scope, trusted) == "198.51.100.77"

    # Multi-header with intermediate trusted hop appended in second header
    multi_hop_split = _make_scope(
        client=("172.28.0.2", 44445),
        headers=[
            (b"X-Forwarded-For", b"1.2.3.4"),
            (b"x-forwarded-for", b"198.51.100.77, 10.0.0.5"),
        ],
    )
    assert resolve_client_ip(multi_hop_split, trusted) == "198.51.100.77"
    assert headers_resolve_client_ip(multi_hop_split, trusted) == "198.51.100.77"

    # Attacker sends malformed XFF ahead of real proxy-appended IP:
    # right-to-left still finds real IP
    malformed_first = _make_scope(
        client=("172.28.0.2", 44446),
        headers=[
            (b"x-forwarded-for", b"not-an-ip"),
            (b"x-forwarded-for", b"198.51.100.77"),
        ],
    )
    assert resolve_client_ip(malformed_first, trusted) == "198.51.100.77"

    # Malformed rightmost entry falls back to direct peer, never attacker's 1.2.3.4
    malformed_last = _make_scope(
        client=("172.28.0.2", 44447),
        headers=[
            (b"x-forwarded-for", b"1.2.3.4"),
            (b"x-forwarded-for", b"not-an-ip"),
        ],
    )
    assert resolve_client_ip(malformed_last, trusted) == "172.28.0.2"


def test_case_2b_x_real_ip_never_trusted() -> None:
    """Spoofed X-Real-IP is ignored when XFF is absent, empty, or malformed."""
    trusted = "10.0.0.0/8, 172.28.0.0/16"

    # Absent XFF + spoofed X-Real-IP from trusted proxy -> direct peer
    absent_xff = _make_scope(
        client=("172.28.0.10", 50000),
        headers=[(b"x-real-ip", b"1.2.3.4")],
    )
    assert resolve_client_ip(absent_xff, trusted) == "172.28.0.10"
    assert headers_resolve_client_ip(absent_xff, trusted) == "172.28.0.10"

    # Malformed XFF + spoofed X-Real-IP from trusted proxy -> direct peer
    malformed_xff = _make_scope(
        client=("172.28.0.10", 50001),
        headers=[
            (b"x-forwarded-for", b"garbage-xff"),
            (b"x-real-ip", b"1.2.3.4"),
        ],
    )
    assert resolve_client_ip(malformed_xff, trusted) == "172.28.0.10"
    assert headers_resolve_client_ip(malformed_xff, trusted) == "172.28.0.10"

    # Non-UTF-8 XFF + spoofed X-Real-IP -> direct peer
    non_utf8_xff = _make_scope(
        client=("172.28.0.10", 50002),
        headers=[
            (b"x-forwarded-for", b"\xff\xfe"),
            (b"x-real-ip", b"1.2.3.4"),
        ],
    )
    assert resolve_client_ip(non_utf8_xff, trusted) == "172.28.0.10"
    assert headers_resolve_client_ip(non_utf8_xff, trusted) == "172.28.0.10"

    # Empty XFF + spoofed X-Real-IP -> direct peer
    empty_xff = _make_scope(
        client=("172.28.0.10", 50003),
        headers=[
            (b"x-forwarded-for", b" ,  "),
            (b"x-real-ip", b"1.2.3.4"),
        ],
    )
    assert resolve_client_ip(empty_xff, trusted) == "172.28.0.10"
    assert headers_resolve_client_ip(empty_xff, trusted) == "172.28.0.10"


def test_case_2c_missing_or_empty_client_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing or empty scope['client'] never falls back to 127.0.0.1 or trusts XFF."""
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "127.0.0.1/32, 0.0.0.0/0")
    monkeypatch.setenv("KANBAN_TRUSTED_PROXIES", "127.0.0.1/32, 0.0.0.0/0")

    spoof_headers = [
        (b"x-forwarded-for", b"10.0.0.99"),
        (b"x-real-ip", b"10.0.0.99"),
    ]
    missing_scopes: list[dict[str, Any]] = [
        {"type": "http", "headers": spoof_headers},
        {"type": "http", "client": None, "headers": spoof_headers},
        {"type": "http", "client": (), "headers": spoof_headers},
        {"type": "http", "client": ("", 12345), "headers": spoof_headers},
        {"type": "http", "client": ("   ", 12345), "headers": spoof_headers},
        {"type": "http", "client": (None, 12345), "headers": spoof_headers},
        {"type": "http", "client": "127.0.0.1", "headers": spoof_headers},
    ]

    boundary = CredentialBoundary(allowed_cidrs=("127.0.0.1/32", "10.0.0.0/8"))
    for scope in missing_scopes:
        res_client = resolve_client_ip(scope)
        res_headers = headers_resolve_client_ip(scope)
        assert res_client == "unknown"
        assert res_headers == "unknown"
        assert boundary.allows_ip(res_client) is False


def test_case_2d_canonical_resolver_identity_and_parity() -> None:
    """headers.resolve_client_ip delegates directly to client_ip.resolve_client_ip."""
    assert headers_resolve_client_ip is resolve_client_ip

    test_cases: list[tuple[dict[str, Any], str | None]] = [
        (_make_scope(client=None, headers=[(b"x-forwarded-for", b"1.2.3.4")]), "127.0.0.1/32"),
        (
            _make_scope(
                client=("10.0.0.1", 1),
                headers=[(b"x-forwarded-for", b"1.2.3.4"), (b"x-forwarded-for", b"198.51.100.5")],
            ),
            "10.0.0.0/8",
        ),
        (
            _make_scope(client=("10.0.0.1", 1), headers=[(b"x-real-ip", b"1.2.3.4")]),
            "10.0.0.0/8",
        ),
        (
            _make_scope(
                client=("203.0.113.5", 1),
                headers=[
                    (b"x-forwarded-for", b"127.0.0.1"),
                    (b"x-forwarded-for", b"198.51.100.5"),
                ],
            ),
            "10.0.0.0/8",
        ),
        (
            _make_scope(
                client=("10.0.0.1", 1),
                headers=[(b"x-forwarded-for", b"2001:db8:1:2::3, 10.0.0.2")],
            ),
            "10.0.0.0/8",
        ),
    ]
    for scope, trusted in test_cases:
        assert headers_resolve_client_ip(scope, trusted) == resolve_client_ip(scope, trusted)


# ==============================================================================
# Category 3: Environment & Mode Compatibility Parity
# ==============================================================================


def test_case_3_env_precedence_and_settings_fallback_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify KB_TRUSTED_PROXIES > KANBAN_TRUSTED_PROXIES > Settings across both modules."""
    scope_172 = _make_scope(
        client=("172.28.0.5", 50000),
        headers=[(b"x-forwarded-for", b"198.51.100.25")],
    )
    scope_10 = _make_scope(
        client=("10.0.0.5", 50000),
        headers=[(b"x-forwarded-for", b"198.51.100.26")],
    )

    # 1. KB_TRUSTED_PROXIES takes precedence over KANBAN_TRUSTED_PROXIES in both resolvers
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.0/16")
    monkeypatch.setenv("KANBAN_TRUSTED_PROXIES", "10.0.0.0/8")
    assert resolve_client_ip(scope_172) == "198.51.100.25"
    assert headers_resolve_client_ip(scope_172) == "198.51.100.25"
    assert resolve_client_ip(scope_10) == "10.0.0.5"
    assert headers_resolve_client_ip(scope_10) == "10.0.0.5"

    # 2. Whitespace KB_TRUSTED_PROXIES falls back to KANBAN_TRUSTED_PROXIES
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "   ")
    assert resolve_client_ip(scope_10) == "198.51.100.26"
    assert headers_resolve_client_ip(scope_10) == "198.51.100.26"

    # 3. Settings fallback when both env vars are absent
    monkeypatch.delenv("KB_TRUSTED_PROXIES", raising=False)
    monkeypatch.delenv("KANBAN_TRUSTED_PROXIES", raising=False)

    class _FakeSettings:
        trusted_proxies = "172.28.0.0/16"

    monkeypatch.setattr(client_ip_mod, "get_settings", _FakeSettings)
    monkeypatch.setattr(headers_mod, "get_settings", _FakeSettings)
    assert resolve_client_ip(scope_172) == "198.51.100.25"
    assert headers_resolve_client_ip(scope_172) == "198.51.100.25"

    # 4. ValueError/RuntimeError in settings loader degrades gracefully to empty trusted list
    monkeypatch.setattr(
        client_ip_mod,
        "get_settings",
        lambda: (_ for _ in ()).throw(ValueError("bad settings")),
    )
    monkeypatch.setattr(
        headers_mod,
        "get_settings",
        lambda: (_ for _ in ()).throw(RuntimeError("no settings")),
    )
    assert resolve_client_ip(scope_172) == "172.28.0.5"
    assert headers_get_raw_trusted_proxies() == ""


@pytest.mark.asyncio
async def test_case_3b_asgi_transport_and_raw_scope_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify ASGITransport (populated client) vs raw ASGI scope (client=None)."""
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "127.0.0.1/32")
    app = FastAPI()

    @app.get("/whoami")
    async def whoami(request: Request) -> dict[str, str]:
        return {
            "client_ip": resolve_client_ip(request.scope),
            "headers_ip": headers_resolve_client_ip(request.scope),
        }

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # ASGITransport populates client=("127.0.0.1", 123); multi-header XFF must pick rightmost
        resp_multi = await client.get(
            "/whoami",
            headers=[("X-Forwarded-For", "1.2.3.4"), ("X-Forwarded-For", "198.51.100.77")],
        )
        assert resp_multi.status_code == 200
        assert resp_multi.json() == {
            "client_ip": "198.51.100.77",
            "headers_ip": "198.51.100.77",
        }

        # Spoofed X-Real-IP without XFF falls back to ASGITransport peer 127.0.0.1
        resp_real_ip = await client.get("/whoami", headers={"X-Real-IP": "1.2.3.4"})
        assert resp_real_ip.status_code == 200
        assert resp_real_ip.json() == {
            "client_ip": "127.0.0.1",
            "headers_ip": "127.0.0.1",
        }

    # Raw ASGI invocation with client=None fails closed to "unknown"
    captured: list[bytes] = []

    async def receive() -> Message:
        return {"type": "http.request"}

    async def send(msg: Message) -> None:
        if msg["type"] == "http.response.body":
            captured.append(msg.get("body", b""))

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "path": "/whoami",
            "raw_path": b"/whoami",
            "query_string": b"",
            "headers": [(b"x-forwarded-for", b"198.51.100.77")],
            "client": None,
        },
        receive,
        send,
    )
    assert b'"unknown"' in b"".join(captured)


# ==============================================================================
# Category 4: Resource, Concurrency & Boundary Limits
# ==============================================================================


@pytest.mark.asyncio
async def test_case_4_concurrency_and_boundary_limits() -> None:
    """Verify concurrent resolution burst and boundary inputs (link-local scope_id, 50 hops)."""
    trusted = [ipaddress.ip_network("10.0.0.0/8"), ipaddress.ip_network("172.28.0.0/16")]

    # Link-local IPv6 with %scope_id formats cleanly without crashing IPv6Network
    scoped_v6 = _make_scope(client=("fe80::1%eth0", 1234))
    assert resolve_client_ip(scoped_v6, trusted) == "fe80::/64"

    # String-typed header tuples also handled cleanly if passed by test harnesses
    str_headers_scope: dict[str, Any] = {
        "type": "http",
        "client": ("10.0.0.1", 1234),
        "headers": [("X-Forwarded-For", "1.2.3.4"), ("X-Forwarded-For", "203.0.113.55")],
    }
    assert resolve_client_ip(str_headers_scope, trusted) == "203.0.113.55"

    # Large 50-header XFF chain resolves deterministically to final client IP
    hops = [(b"x-forwarded-for", b"1.2.3.4")]
    hops.append((b"x-forwarded-for", b"203.0.113.99"))
    hops.extend((b"x-forwarded-for", f"10.0.0.{i}".encode("ascii")) for i in range(1, 50))
    long_chain_scope = _make_scope(client=("172.28.0.2", 5555), headers=hops)
    assert resolve_client_ip(long_chain_scope, trusted) == "203.0.113.99"

    # Concurrent mixed burst across 60 tasks
    async def _worker(idx: int) -> tuple[str, str]:
        if idx % 3 == 0:
            s = _make_scope(
                client=("10.0.0.2", 1000 + idx),
                headers=[
                    (b"x-forwarded-for", b"1.2.3.4"),
                    (b"x-forwarded-for", f"198.51.100.{idx}".encode("ascii")),
                ],
            )
            expected = f"198.51.100.{idx}"
        elif idx % 3 == 1:
            s = _make_scope(
                client=("10.0.0.2", 1000 + idx),
                headers=[(b"x-real-ip", b"1.2.3.4")],
            )
            expected = "10.0.0.2"
        else:
            s = _make_scope(
                client=None,
                headers=[(b"x-forwarded-for", b"198.51.100.1")],
            )
            expected = "unknown"
        return resolve_client_ip(s, trusted), expected

    results = await asyncio.gather(*[_worker(i) for i in range(60)])
    for actual, expected in results:
        assert actual == expected
