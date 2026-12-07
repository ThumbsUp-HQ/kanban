# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for KAN-681 (SEC-MCP-005, CWE-770).

Validates:
1. Pre-check Content-Length and incremental request.stream() byte cap aborting at 413
   without buffering oversized chunked payloads in memory.
2. Rate limiting on MCP initialize per principal/IP (429 RATE_LIMITED).
3. Per-principal active session quota in InMemorySessionStore preventing eviction of
   other principals' sessions (429 SESSION_QUOTA_EXCEEDED).
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import httpx
import pytest
from starlette.datastructures import Headers

from mcp.app import InMemorySlidingWindowRateLimiter, create_mcp_app
from mcp.internal_client import KanbanApiClient
from mcp.protocol import (
    DEFAULT_MAX_SESSIONS_PER_PRINCIPAL,
    MCP_INITIALIZE_RATE_LIMIT,
    InMemorySessionStore,
    McpProtocolHandler,
    Session,
    SessionQuotaExceededError,
)
from mcp.registry import Surface, ToolRegistry, ToolSpec
from mcp.settings import McpSettings

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def _build_registry() -> ToolRegistry:
    """Create a frozen agent ToolRegistry for SEC-MCP-005 tests."""
    reg = ToolRegistry(Surface.AGENT)

    async def _echo(args: dict[str, Any]) -> dict[str, Any]:
        return {"echo": args.get("text", "ok")}

    reg.register(
        ToolSpec(
            name="ping_agent",
            description="Echo probe",
            surface=Surface.AGENT,
            input_schema={"type": "object", "properties": {"text": {"type": "string"}}},
            handler=_echo,
        )
    )
    reg.freeze()
    return reg


def _mock_client(settings: McpSettings) -> KanbanApiClient:
    """Create an in-process KanbanApiClient authenticating kb_agt_005_* tokens."""

    def _handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/internal/v1/mcp/introspect":
            body = json.loads(req.content.decode("utf-8"))
            tok = str(body.get("token") or "")
            if tok.startswith("kb_agt_005_"):
                principal = tok.removeprefix("kb_agt_005_").split("_", maxsplit=1)[0]
                kid_suffix = principal[:2].ljust(2, "0")
                return httpx.Response(
                    200,
                    json={
                        "active": True,
                        "key_id": f"00000000-0000-0000-0000-0000000006{kid_suffix}",
                        "principal_id": f"user-{principal}",
                        "workspace_id": "00000000-0000-0000-0000-000000000681",
                        "workspace_slug": "acme",
                        "surface": "agent",
                        "scopes": ["agent:read"],
                        "token_kind": "api_key",
                        "scope_tier": "workspace",
                        "capability_mask": 255,
                    },
                )
            return httpx.Response(200, json={"active": False})
        return httpx.Response(200, json={"ok": True})

    return KanbanApiClient(settings, transport=httpx.MockTransport(_handler))


def _init_body(req_id: int = 1) -> dict[str, Any]:
    """Return a valid MCP initialize request payload."""
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "sec-mcp-005", "version": "1.0"},
        },
    }


def _mock_stream_request(
    chunks: list[bytes],
    *,
    headers: dict[str, str] | None = None,
    method: str = "POST",
    client_host: str = "127.0.0.1",
) -> tuple[MagicMock, list[int]]:
    """Build a mock Starlette Request yielding chunks lazily and tracking chunk pulls."""
    pulled_indices: list[int] = []

    async def _stream() -> AsyncIterator[bytes]:
        for idx, chunk in enumerate(chunks):
            pulled_indices.append(idx)
            yield chunk

    req = MagicMock()
    req.method = method
    req.headers = Headers(headers or {})
    req.stream = _stream
    req.url = MagicMock()
    req.url.path = "/mcp/agent"
    req.client = MagicMock()
    req.client.host = client_host
    req.state = MagicMock(spec=[])
    req.app = MagicMock()
    req.app.state = MagicMock()
    req.app.state.rate_limiter = InMemorySlidingWindowRateLimiter()
    req.app.state.key_material = None
    return req, pulled_indices


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression() -> None:
    """Chunked valid POST, initialize, tools/call, and DELETE succeed normally."""
    settings = McpSettings(mode="standalone_inprocess", request_body_limit_bytes=4096)
    app = create_mcp_app(
        settings,
        internal_client=_mock_client(settings),
        agent_registry=_build_registry(),
    )

    tok = "kb_agt_005_alice_tok"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Chunked streaming request without explicit Content-Length succeeds
        raw_init = json.dumps(_init_body(1)).encode("utf-8")

        async def _chunked() -> AsyncIterator[bytes]:
            yield b""
            yield raw_init[:20]
            yield raw_init[20:]

        r_init = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
            content=_chunked(),
        )
        assert r_init.status_code == 200
        sid = r_init.headers["mcp-session-id"]

        r_call = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {tok}", "Mcp-Session-Id": sid},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "ping_agent", "arguments": {"text": "hello"}},
            },
        )
        assert r_call.status_code == 200
        assert "hello" in json.dumps(r_call.json())

        # DELETE session frees quota cleanly
        r_del = await client.delete(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {tok}", "Mcp-Session-Id": sid},
        )
        assert r_del.status_code == 204


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-MCP-005, CWE-770)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2_exploit_bypass_closure_sec_mcp_005() -> None:
    """Oversized Content-Length/chunked POSTs abort at 413; initialize floods & quotas stop DoS."""
    settings = McpSettings(
        mode="standalone_inprocess",
        auth_enabled=False,
        request_body_limit_bytes=1024,
    )
    handler = McpProtocolHandler(
        Surface.AGENT,
        _build_registry(),
        InMemorySessionStore(max_sessions=10, max_sessions_per_principal=3),
        settings,
    )

    # 2a. Pre-check Content-Length > limit aborts BEFORE pulling ANY chunk from stream
    req_cl, pulled_cl = _mock_stream_request(
        [b'{"jsonrpc":"2.0"}'],
        headers={"content-length": "1025"},
    )
    resp_cl = await handler.handle_request(req_cl)
    assert resp_cl.status_code == 413
    assert pulled_cl == []

    # Malformed or negative Content-Length rejected cleanly
    for bad_cl in ("abc", "-5"):
        req_bad_cl, pulled_bad = _mock_stream_request([b"{}"], headers={"content-length": bad_cl})
        resp_bad = await handler.handle_request(req_bad_cl)
        assert resp_bad.status_code == 400
        assert pulled_bad == []

    # 2b. Oversized chunked POST without Content-Length aborts immediately at chunk #2
    # without pulling trailing chunks (#3..#99)
    bomb_chunks = [b"x" * 600 for _ in range(100)]
    req_bomb, pulled_bomb = _mock_stream_request(bomb_chunks)
    resp_bomb = await handler.handle_request(req_bomb)
    assert resp_bomb.status_code == 413
    assert pulled_bomb == [0, 1]

    # 2c. Initialize flood throttled by MCP_INITIALIZE_RATE_LIMIT (429 RATE_LIMITED)
    auth_settings = McpSettings(mode="standalone_inprocess")
    app = create_mcp_app(
        auth_settings,
        internal_client=_mock_client(auth_settings),
        agent_registry=_build_registry(),
    )
    attacker_tok = "kb_agt_005_attacker_flood"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        statuses: list[int] = []
        for i in range(MCP_INITIALIZE_RATE_LIMIT.limit + 2):
            res = await client.post(
                "/mcp/agent",
                headers={"Authorization": f"Bearer {attacker_tok}"},
                json=_init_body(100 + i),
            )
            statuses.append(res.status_code)
            if res.status_code == 429:
                assert res.json()["code"] == "RATE_LIMITED"
                assert int(res.headers["retry-after"]) >= 1
                break
        assert statuses[-1] == 429
        assert len(statuses) == MCP_INITIALIZE_RATE_LIMIT.limit + 1

    # 2d. Per-principal session quota protects victim sessions against cross-caller eviction
    # Even when rate limiter allows 100 calls, attacker stops at max_sessions_per_principal=32
    high_cap_settings = McpSettings(mode="standalone_inprocess")
    quota_app = create_mcp_app(
        high_cap_settings,
        internal_client=_mock_client(high_cap_settings),
        agent_registry=_build_registry(),
        rate_limiter=InMemorySlidingWindowRateLimiter(max_keys=100),
    )
    # Attach a permissive limiter by replacing limit check via mock limiter allowing 100 hits
    permissive = MagicMock()
    permissive.hit = MagicMock()

    async def _allow_all(_policy: object, _key: bytes) -> object:
        from kanban.security.ratelimit.base import RateLimitDecision  # noqa: PLC0415

        return RateLimitDecision(allowed=True, remaining=99, retry_after_seconds=0)

    permissive.hit.side_effect = _allow_all
    quota_app.state.rate_limiter = permissive

    victim_tok = "kb_agt_005_victim_user"
    attacker_quota_tok = "kb_agt_005_quota_abuser"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=quota_app),
        base_url="http://test",
    ) as q_client:
        v_init = await q_client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {victim_tok}"},
            json=_init_body(1),
        )
        assert v_init.status_code == 200
        victim_sid = v_init.headers["mcp-session-id"]

        for idx in range(DEFAULT_MAX_SESSIONS_PER_PRINCIPAL):
            r_ok = await q_client.post(
                "/mcp/agent",
                headers={"Authorization": f"Bearer {attacker_quota_tok}"},
                json=_init_body(10 + idx),
            )
            assert r_ok.status_code == 200

        r_quota = await q_client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {attacker_quota_tok}"},
            json=_init_body(999),
        )
        assert r_quota.status_code == 429
        assert r_quota.json()["code"] == "SESSION_QUOTA_EXCEEDED"

        # Victim's session remains 100% active and unaffected
        v_call = await q_client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {victim_tok}", "Mcp-Session-Id": victim_sid},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "ping_agent", "arguments": {"text": "alive"}},
            },
        )
        assert v_call.status_code == 200


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_3_environment_and_mode_compatibility_parity() -> None:
    """Verify idle-TTL quota release, LRU index cleanup, custom SessionStore, and 503."""
    clock_box = [1000.0]
    store = InMemorySessionStore(
        max_sessions=3,
        idle_ttl_s=60.0,
        clock=lambda: clock_box[0],
        max_sessions_per_principal=2,
    )

    # Fill principal-A quota (2 sessions)
    s_a1 = store.create_session(Surface.AGENT, principal_key="principal:A")
    s_a2 = store.create_session(Surface.AGENT, principal_key="principal:A")
    with pytest.raises(SessionQuotaExceededError):
        store.create_session(Surface.AGENT, principal_key="principal:A")

    # Advancing clock past idle_ttl_s prunes expired principal sessions & restores quota
    clock_box[0] += 61.0
    s_a3 = store.create_session(Surface.AGENT, principal_key="principal:A")
    assert store.get_session(s_a1.session_id) is None
    assert store.get_session(s_a2.session_id) is None

    # Fill global max_sessions=3 with principal:B and principal:C to trigger LRU eviction
    store.create_session(Surface.AGENT, principal_key="principal:B")
    store.create_session(Surface.AGENT, principal_key="principal:C")
    assert len(store._sessions) == 3  # noqa: SLF001
    store.create_session(Surface.AGENT, principal_key="principal:D")
    assert s_a3.session_id not in store._sessions  # noqa: SLF001
    assert "principal:A" not in store._principal_sessions  # noqa: SLF001

    # Missing/broken rate limiter fails closed with 503 on initialize
    broken_limiter = MagicMock()

    async def _boom(_policy: object, _key: bytes) -> object:
        err_msg = "backend down"
        raise RuntimeError(err_msg)

    broken_limiter.hit = MagicMock(side_effect=_boom)
    noauth_settings = McpSettings(mode="standalone_inprocess", auth_enabled=False)
    app_503 = create_mcp_app(
        noauth_settings,
        agent_registry=_build_registry(),
        rate_limiter=broken_limiter,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_503),
        base_url="http://test",
    ) as c_503:
        res_503 = await c_503.post("/mcp/agent", json=_init_body(50))
        assert res_503.status_code == 503
        assert res_503.json()["code"] == "RATE_LIMIT_UNAVAILABLE"

    # Custom SessionStore implementation lacking principal_key still works seamlessly
    class _CustomStore:
        def create_session(
            self,
            surface: Surface,
            *,
            token_sha256: bytes | None = None,
            scope_fingerprint: bytes | None = None,
            protocol_version: str = "2025-06-18",
        ) -> Session:
            return Session(
                session_id="custom-sid",
                surface=surface,
                created_at_s=0.0,
                last_seen_s=0.0,
                token_sha256=token_sha256,
                scope_fingerprint=scope_fingerprint,
                protocol_version=protocol_version,
            )

        def get_session(self, _session_id: str) -> Session | None:
            return None

        def touch_session(self, _session_id: str) -> None:
            pass

        def delete_session(self, _session_id: str) -> bool:
            return False

    custom_handler = McpProtocolHandler(
        Surface.AGENT,
        _build_registry(),
        _CustomStore(),
        noauth_settings,
    )
    req_custom, _ = _mock_stream_request([json.dumps(_init_body(60)).encode("utf-8")])
    resp_custom = await custom_handler.handle_request(req_custom)
    assert resp_custom.status_code == 200
    assert resp_custom.headers["mcp-session-id"] == "custom-sid"


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_resource_concurrency_and_boundary_limits() -> None:
    """Verify exact request_body_limit_bytes threshold and concurrent initialize flood defense."""
    exact_limit = 512
    boundary_settings = McpSettings(
        mode="standalone_inprocess",
        auth_enabled=False,
        request_body_limit_bytes=exact_limit,
    )
    boundary_app = create_mcp_app(boundary_settings, agent_registry=_build_registry())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=boundary_app),
        base_url="http://test",
    ) as client:
        base_doc = json.dumps(_init_body(70)).encode("utf-8")
        assert len(base_doc) < exact_limit
        exact_payload = base_doc[:-1] + (b" " * (exact_limit - len(base_doc))) + b"}"
        assert len(exact_payload) == exact_limit

        r_exact = await client.post(
            "/mcp/agent",
            headers={"Content-Type": "application/json"},
            content=exact_payload,
        )
        assert r_exact.status_code == 200

        too_big = exact_payload + b" "
        assert len(too_big) == exact_limit + 1
        r_over = await client.post(
            "/mcp/agent",
            headers={"Content-Type": "application/json"},
            content=too_big,
        )
        assert r_over.status_code == 413

    # Concurrent initialize flood: attacker limited to 30, victim succeeds concurrently
    auth_settings = McpSettings(mode="standalone_inprocess")
    conc_app = create_mcp_app(
        auth_settings,
        internal_client=_mock_client(auth_settings),
        agent_registry=_build_registry(),
    )
    attacker_tok = "kb_agt_005_mallory_burst"
    victim_tok = "kb_agt_005_bob_legit"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=conc_app),
        base_url="http://test",
    ) as c_conc:

        async def _send_init(tok: str, idx: int) -> int:
            r = await c_conc.post(
                "/mcp/agent",
                headers={"Authorization": f"Bearer {tok}"},
                json=_init_body(200 + idx),
            )
            return r.status_code

        attacker_codes = await asyncio.gather(
            *[_send_init(attacker_tok, i) for i in range(MCP_INITIALIZE_RATE_LIMIT.limit + 10)]
        )
        assert attacker_codes.count(200) == MCP_INITIALIZE_RATE_LIMIT.limit
        assert attacker_codes.count(429) == 10

        victim_code = await _send_init(victim_tok, 999)
        assert victim_code == 200
