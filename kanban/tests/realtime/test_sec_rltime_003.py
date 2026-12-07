# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security tests for SEC-RLTIME-003 (KAN-793).

Covers:
1. Authorized happy-path non-regression: exact production scheme+host+normalized-port matches
   (including implicit 443 vs :443 and configured public_origin:port) succeed end-to-end.
2. Exploit / bypass closure (`CWE-346` CSWSH):
   - Production rejects missing/empty/whitespace Origin (4403 before auth).
   - Production rejects same-host different-port origins (e.g. https://kanban.example:8443).
   - Production rejects localhost, 127.0.0.1, [::1], and testserver origins even when in
     standalone_cleartext_hosts and even with a valid session cookie attached.
   - Standalone rejects Host-matched origins whose Host is not in the explicit allowlist.
3. Mode parity: standalone allows localhost, 127.0.0.1, normalized ::1, testserver, and
   explicitly allowlisted hosts, while honoring block_cleartext_http on non-loopback HTTP.
4. Boundary & smuggling inputs: userinfo/path/query/fragment injection, invalid ports,
   non-HTTP schemes, lone surrogates, non-string values, malformed Host headers, and invalid
   configured target URLs fail closed cleanly.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from starlette.websockets import WebSocketDisconnect

from database.session import RLSSessionFactory
from kanban.api.ws import _normalize_host, _normalized_port, _parse_host_header, is_origin_allowed
from kanban.app import create_app
from kanban.realtime.hub import WS_CLOSE_ORIGIN_MISMATCH, RealtimeHub
from kanban.settings import Settings
from kanban.tests.realtime.conftest import (
    AsyncWebSocketTestClient,
    create_auth_session,
    create_realtime_test_fixtures,
)

if TYPE_CHECKING:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.auth.sessions.service import SessionService


def _build_ws_app(
    factory: RLSSessionFactory,
    service: SessionService,
    *,
    settings: Settings,
) -> tuple[FastAPI, RealtimeHub]:
    """Create FastAPI ASGI app wired with explicit Settings and RealtimeHub."""
    app = create_app(settings)
    app.state.session_factory = factory
    app.state.session_service = service
    hub = RealtimeHub(
        broker=None,
        session_factory=factory,
        session_service=service,
        ping_interval_s=10.0,
    )
    app.state.realtime_hub = hub
    return app, hub


@pytest.mark.asyncio
async def test_sec_rltime_003_authorized_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 1: Production accepts exact public_base_url / public_origin (normalized port)."""
    prod_settings = Settings(
        deployment_mode="production",
        public_base_url="https://kanban.example",
        standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
    )
    assert is_origin_allowed("https://kanban.example", prod_settings) is True
    assert is_origin_allowed("https://kanban.example:443", prod_settings) is True
    assert is_origin_allowed("  https://KANBAN.EXAMPLE:443  ", prod_settings) is True

    # public_origin with custom port requires matching custom port
    custom_port_settings = Settings(
        deployment_mode="production",
        public_base_url="https://kanban.example",
        public_origin="https://ws.kanban.example:8443",
    )
    assert is_origin_allowed("https://ws.kanban.example:8443", custom_port_settings) is True
    assert is_origin_allowed("https://ws.kanban.example", custom_port_settings) is False

    # Live ASGI WebSocket connection with valid cookie and matching Origin succeeds
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    sess = await create_auth_session(
        factory,
        session_service,
        principal_id=fixtures["admin_id"],
        workspace_id=fixtures["ws_id"],
    )
    app, hub = _build_ws_app(factory, session_service, settings=prod_settings)
    await hub.start()
    try:
        async with AsyncWebSocketTestClient(
            app,
            headers={
                "Cookie": f"__Host-kb_session={sess.cookie_val}",
                "Origin": "https://kanban.example:443",
            },
        ) as client:
            await client.send_text(json.dumps({"op": "ping", "req_id": "ok-1"}))
            frame = await client.receive_json()
            assert frame["type"] == "pong"
            assert frame["req_id"] == "ok-1"
    finally:
        await hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
async def test_sec_rltime_003_blocks_cswsh_localhost_ports_and_missing_origin(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2: Block missing Origin, localhost/testserver, port mismatch, and Host spoofing."""
    prod_settings = Settings(
        deployment_mode="production",
        public_base_url="https://kanban.example",
        standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "[::1]", "testserver"}),
    )

    hostile_origins: list[str | None] = [
        None,
        "",
        "   ",
        "http://localhost:3000",
        "https://localhost:443",
        "http://127.0.0.1:5173",
        "http://[::1]:5173",
        "http://testserver",
        "https://kanban.example:8443",
        "http://kanban.example",
        "https://evil.attacker.com",
    ]
    for bad_origin in hostile_origins:
        assert (
            is_origin_allowed(bad_origin, prod_settings, request_host="kanban.example") is False
        ), f"Origin should be rejected in production: {bad_origin!r}"

    # Verify ASGI /ws closes with 4403 ORIGIN_MISMATCH even with a valid authenticated cookie
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    sess = await create_auth_session(
        factory,
        session_service,
        principal_id=fixtures["admin_id"],
        workspace_id=fixtures["ws_id"],
    )
    app, hub = _build_ws_app(factory, session_service, settings=prod_settings)
    await hub.start()
    try:
        for origin_headers in (
            {"Cookie": f"__Host-kb_session={sess.cookie_val}"},
            {
                "Cookie": f"__Host-kb_session={sess.cookie_val}",
                "Origin": "https://kanban.example:8443",
            },
            {"Cookie": f"__Host-kb_session={sess.cookie_val}", "Origin": "http://localhost:5173"},
            {"Cookie": f"__Host-kb_session={sess.cookie_val}", "Origin": "http://testserver"},
        ):
            client = AsyncWebSocketTestClient(app, headers=origin_headers)
            with pytest.raises(WebSocketDisconnect) as exc_info:
                await client.connect()
            assert exc_info.value.code == WS_CLOSE_ORIGIN_MISMATCH
    finally:
        await hub.drain(timeout_seconds=0.2)

    # Standalone rejects spoofed Host matching when Host is outside explicit allowlist
    std_settings = Settings(deployment_mode="standalone")
    assert (
        is_origin_allowed(
            "http://evil.attacker.com", std_settings, request_host="evil.attacker.com"
        )
        is False
    )


@pytest.mark.asyncio
async def test_sec_rltime_003_mode_and_standalone_parity(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 3: Standalone mode allows loopback, normalized ::1, testserver, and allowlist."""
    std_settings = Settings(
        deployment_mode="standalone",
        public_base_url="http://192.168.1.101:8921",
        standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "[::1]", "kanban.lan"}),
    )

    assert is_origin_allowed(None, std_settings) is True
    assert is_origin_allowed("", std_settings) is True
    assert is_origin_allowed("http://localhost:5173", std_settings) is True
    assert is_origin_allowed("http://127.0.0.1:3000", std_settings) is True
    assert is_origin_allowed("http://[::1]:5173", std_settings) is True
    assert is_origin_allowed("http://testserver", std_settings) is True
    assert is_origin_allowed("http://192.168.1.101:8921", std_settings) is True
    assert (
        is_origin_allowed("http://kanban.lan:8080", std_settings, request_host="kanban.lan:8080")
        is True
    )

    # Host port mismatch or disallowed cleartext with block_cleartext_http=True fails closed
    strict_std = Settings(
        deployment_mode="standalone",
        public_base_url="https://k.hackedyour.info",
        block_cleartext_http=True,
    )
    assert (
        is_origin_allowed("https://k.hackedyour.info", strict_std, request_host="k.hackedyour.info")
        is True
    )
    assert (
        is_origin_allowed("http://k.hackedyour.info", strict_std, request_host="k.hackedyour.info")
        is False
    )
    assert (
        is_origin_allowed(
            "https://k.hackedyour.info:8443", strict_std, request_host="k.hackedyour.info:443"
        )
        is False
    )

    # Standalone ASGI WS connects cleanly with normalized IPv6 loopback origin
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    sess = await create_auth_session(
        factory,
        session_service,
        principal_id=fixtures["admin_id"],
        workspace_id=fixtures["ws_id"],
    )
    app, hub = _build_ws_app(factory, session_service, settings=std_settings)
    await hub.start()
    try:
        async with AsyncWebSocketTestClient(
            app,
            headers={
                "Cookie": f"__Host-kb_session={sess.cookie_val}",
                "Origin": "http://[::1]:5173",
            },
        ) as client:
            await client.send_text(json.dumps({"op": "ping", "req_id": "v6-1"}))
            pong = await client.receive_json()
            assert pong["type"] == "pong"
    finally:
        await hub.drain(timeout_seconds=0.2)


def test_sec_rltime_003_boundary_inputs_smuggling_and_malformed_urls() -> None:
    """Case 4: Smuggled Origin paths/userinfo/ports, surrogates, and invalid Host/target URLs."""
    prod_settings = Settings(
        deployment_mode="production",
        public_base_url="https://kanban.example",
    )

    smuggled = [
        "https://kanban.example/",
        "https://kanban.example/ws",
        "https://kanban.example?next=evil",
        "https://kanban.example#frag",
        "https://evil@kanban.example",
        "https://kanban.example:99999",
        "https://kanban.example:notaport",
        "https://kanban.example\ud800",
        "https://kanban.example/bad path",
        "ws://kanban.example",
        "file:///etc/passwd",
        "javascript:alert(1)",
    ]
    for bad in smuggled:
        assert is_origin_allowed(bad, prod_settings) is False, f"Expected False for {bad!r}"

    # Non-string origin and malformed Host header parsing
    assert is_origin_allowed(12345, prod_settings) is False  # type: ignore[arg-type]
    assert _normalize_host(None) == ""
    assert _normalize_host("[::1]") == "::1"
    assert _normalized_port("ws", None) is None
    assert _parse_host_header(None) is None
    assert _parse_host_header("bad host/path") is None
    assert _parse_host_header("evil@kanban.example") is None
    assert _parse_host_header("kanban.example:99999") is None
    assert _parse_host_header("[::1]:8000") == ("::1", 8000)

    # Malformed target public_base_url / public_origin fails closed
    bad_target_settings = SimpleNamespace(
        deployment_mode="production",
        public_origin="https://bad:99999",
        public_base_url="https://bad:99999",
        standalone_cleartext_hosts=frozenset({"localhost"}),
        block_cleartext_http=False,
    )
    assert is_origin_allowed("https://kanban.example", bad_target_settings) is False  # type: ignore[arg-type]

    empty_host_target = SimpleNamespace(
        deployment_mode="production",
        public_origin="",
        public_base_url="https:///missing-host",
        standalone_cleartext_hosts=frozenset(),
        block_cleartext_http=False,
    )
    assert is_origin_allowed("https://kanban.example", empty_host_target) is False  # type: ignore[arg-type]
