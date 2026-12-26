# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for KAN-844 per-principal idle-LRU MCP session eviction and in-flight protection.

Covers:
1. Positive: 33rd session evicts oldest idle (>=10s, 0 in-flight) session after touching #1;
   evicted #2 returns 404 on POST/DELETE and cannot resurrect statelessly.
2. Negative: <10s grace floor and in_flight == 1 protect active sessions (429 SESSION_QUOTA_EXCEEDED
   with structured Retry-After and diagnostics, zero Mcp-Session-Id or secret leakage),
   StreamingResponse holds in-flight lease across chunk iteration, and MCP_INITIALIZE_RATE_LIMIT
   is enforced strictly before _create_bounded_session().
3. Cross-principal / Security / Recovery: cross-principal isolation, zero advancement of
   _stateless_revocation_cutoff_iat on LRU eviction, exception/CancelledError in-flight cleanup,
   custom SessionStore safety, and stateless mcss1. recovery quota enforcement.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route

from kanban.security.ratelimit.base import RateLimitDecision
from mcp.app import InMemorySlidingWindowRateLimiter, create_mcp_app
from mcp.auth import McpAuthContext
from mcp.internal_client import KanbanApiClient
from mcp.protocol import (
    DEFAULT_MAX_SESSIONS_PER_PRINCIPAL,
    DEFAULT_SESSION_IDLE_EVICT_GRACE_S,
    MCP_INITIALIZE_RATE_LIMIT,
    PROTOCOL_VERSION,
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
    """Create a frozen agent registry with echo and ping tools."""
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
    """Create an in-process KanbanApiClient authenticating synthetic agent tokens."""

    def _handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/internal/v1/mcp/introspect":
            body = json.loads(req.content.decode("utf-8"))
            tok = str(body.get("token") or "")
            prefix = "kb_" + "agt_844_"
            if tok.startswith(prefix):
                principal = tok.removeprefix(prefix).split("_", maxsplit=1)[0]
                kid_suffix = principal[:2].ljust(2, "0")
                return httpx.Response(
                    200,
                    json={
                        "active": True,
                        "key_id": f"00000000-0000-0000-0000-0000000008{kid_suffix}",
                        "principal_id": f"user-{principal}",
                        "workspace_id": "00000000-0000-0000-0000-000000000844",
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
    """Return a valid MCP initialize JSON-RPC payload."""
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "kan-844-test", "version": "1.0"},
        },
    }


def _build_permissive_limiter() -> MagicMock:
    """Return a mock rate limiter allowing unlimited initialize calls for quota tests."""
    limiter = MagicMock()

    async def _allow_all(_policy: object, _key: bytes) -> RateLimitDecision:
        return RateLimitDecision(allowed=True, remaining=999, retry_after_seconds=0)

    limiter.hit = MagicMock(side_effect=_allow_all)
    return limiter


def _build_clocked_app(
    store: InMemorySessionStore,
    *,
    registry: ToolRegistry | None = None,
    auth_enabled: bool = False,
    permissive_rate_limit: bool = True,
    handler_cls: type[McpProtocolHandler] = McpProtocolHandler,
) -> tuple[Starlette, McpProtocolHandler]:
    """Mount McpProtocolHandler on Starlette with explicit store and optional permissive limiter."""
    settings = McpSettings(mode="standalone_inprocess", auth_enabled=auth_enabled)
    active_reg = registry or _build_registry()
    handler = handler_cls(Surface.AGENT, active_reg, store, settings)
    app = Starlette(
        routes=[Route("/mcp/agent", handler.handle_request, methods=["POST", "DELETE"])],
    )
    app.state.session_store = store
    if permissive_rate_limit:
        app.state.rate_limiter = _build_permissive_limiter()
    return app, handler


# ---------------------------------------------------------------------------
# Suite 1 (Positive): #33 Eviction After Touching #1 & #2 -> 404 Non-Resurrection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_suite_1_positive_idle_lru_eviction_and_non_resurrection() -> None:
    """Verify #33 evicts oldest idle #2 after #1 is touched, and #2 stays 404."""
    assert DEFAULT_MAX_SESSIONS_PER_PRINCIPAL == 32
    assert DEFAULT_SESSION_IDLE_EVICT_GRACE_S == 10.0

    clock_now = [1_700_000_000.0]
    hmac_key = b"k" * 32
    store = InMemorySessionStore(
        idle_ttl_s=3600.0,
        max_sessions=100,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    app, _ = _build_clocked_app(store)
    caller_headers = {"Authorization": "Bearer " + "kb_" + "agt_844_alice_key"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        session_ids: list[str] = []
        for idx in range(DEFAULT_MAX_SESSIONS_PER_PRINCIPAL):
            resp = await client.post("/mcp/agent", headers=caller_headers, json=_init_body(idx + 1))
            assert resp.status_code == 200
            sid = resp.headers["mcp-session-id"]
            assert sid.startswith("mcss1.")
            session_ids.append(sid)

        # Advance clock past 10s grace floor and touch session #1 (index 0)
        clock_now[0] += 12.0
        touch_resp = await client.post(
            "/mcp/agent",
            headers={**caller_headers, "Mcp-Session-Id": session_ids[0]},
            json={
                "jsonrpc": "2.0",
                "id": 100,
                "method": "tools/call",
                "params": {"name": "ping_agent", "arguments": {"text": "keep-1-alive"}},
            },
        )
        assert touch_resp.status_code == 200

        # Initialize #33 -> succeeds (200) and evicts oldest idle #2 (index 1)
        init_33 = await client.post("/mcp/agent", headers=caller_headers, json=_init_body(33))
        assert init_33.status_code == 200
        sid_33 = init_33.headers["mcp-session-id"]
        assert sid_33 not in session_ids

        # Evicted #2 returns 404 on POST and DELETE and cannot resurrect statelessly
        post_evicted = await client.post(
            "/mcp/agent",
            headers={**caller_headers, "Mcp-Session-Id": session_ids[1]},
            json={"jsonrpc": "2.0", "id": 101, "method": "ping"},
        )
        assert post_evicted.status_code == 404

        del_evicted = await client.delete(
            "/mcp/agent",
            headers={**caller_headers, "Mcp-Session-Id": session_ids[1]},
        )
        assert del_evicted.status_code == 404
        assert store.peek_session(session_ids[1]) is None
        assert store.get_session(session_ids[1]) is None

        # Touched #1, untouched #3..#32, and new #33 remain active
        for active_sid in [session_ids[0], *session_ids[2:], sid_33]:
            ping_ok = await client.post(
                "/mcp/agent",
                headers={**caller_headers, "Mcp-Session-Id": active_sid},
                json={"jsonrpc": "2.0", "id": 200, "method": "ping"},
            )
            assert ping_ok.status_code == 200


def test_suite_1_principal_lru_ordering_and_local_evicted_pruning() -> None:
    """Verify get_session/touch_session move principal bucket LRU and _local_evicted prunes."""
    clock_now = [2000.0]
    store = InMemorySessionStore(
        max_sessions=4,
        idle_ttl_s=60.0,
        stateless_max_age_s=30.0,
        max_sessions_per_principal=2,
        clock=lambda: clock_now[0],
        hmac_key=b"p" * 32,
    )
    s1 = store.create_session(Surface.AGENT, principal_key="principal:lru")
    s2 = store.create_session(Surface.AGENT, principal_key="principal:lru")

    # get_session() alone updates per-principal LRU order even when timestamps match
    assert store.get_session(s1.session_id) is not None
    bucket = store._principal_sessions["principal:lru"]  # noqa: SLF001
    assert list(bucket.keys()) == [s2.session_id, s1.session_id]

    # touch_session() updates last_seen_s and moves to end of principal bucket
    clock_now[0] += 15.0
    store.touch_session(s2.session_id)
    assert list(bucket.keys()) == [s1.session_id, s2.session_id]

    # Next session evicts s1 (oldest idle), keeping touched s2 alive
    s3 = store.create_session(Surface.AGENT, principal_key="principal:lru")
    assert store.peek_session(s1.session_id) is None
    assert store.get_session(s2.session_id) is not None
    assert store.get_session(s3.session_id) is not None

    # Advance past stateless_max_age_s (30s) -> old _local_evicted entry pruned on next eviction
    clock_now[0] += 31.0
    assert s1.session_id in store._local_evicted  # noqa: SLF001
    store._record_local_evicted("synthetic-evicted", clock_now[0])  # noqa: SLF001
    assert s1.session_id not in store._local_evicted  # noqa: SLF001

    # Capacity cap bounds _local_evicted to max(max_sessions * 4, 65_536)
    small_cap = max(store._max_sessions * 4, 65_536)  # noqa: SLF001
    assert small_cap == 65_536
    store._local_evicted.clear()  # noqa: SLF001
    for i in range(small_cap):
        store._local_evicted[f"ev-{i}"] = clock_now[0]  # noqa: SLF001
    store._record_local_evicted("ev-overflow", clock_now[0])  # noqa: SLF001
    assert len(store._local_evicted) == small_cap  # noqa: SLF001
    assert "ev-0" not in store._local_evicted  # noqa: SLF001
    assert "ev-overflow" in store._local_evicted  # noqa: SLF001

    # Single-slot principal bucket cleanup & custom min_idle_evict_grace_s
    single_store = InMemorySessionStore(
        max_sessions_per_principal=1,
        min_idle_evict_grace_s=5.0,
        clock=lambda: clock_now[0],
        hmac_key=b"1" * 32,
    )
    only_1 = single_store.create_session(Surface.AGENT, principal_key="principal:one")
    clock_now[0] += 5.0
    only_2 = single_store.create_session(Surface.AGENT, principal_key="principal:one")
    assert single_store.peek_session(only_1.session_id) is None
    assert single_store.get_session(only_2.session_id) is not None


# ---------------------------------------------------------------------------
# Suite 2 (Negative): <10s Grace 429, in_flight == 1 Protection, StreamingResponse
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_suite_2_negative_grace_429_and_diagnostics() -> None:
    """Verify <10s grace blocks eviction with RFC 7807 429 diagnostics and exact 10s boundary."""
    clock_now = [1_700_000_000.0]
    store = InMemorySessionStore(
        idle_ttl_s=3600.0,
        max_sessions=100,
        clock=lambda: clock_now[0],
        hmac_key=b"g" * 32,
    )
    app, _ = _build_clocked_app(store)
    tok = "kb_" + "agt_844_grace_user"
    tok_sha_hex = hashlib.sha256(tok.encode("utf-8")).hexdigest()
    hdrs = {"Authorization": f"Bearer {tok}"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sids: list[str] = []
        for idx in range(DEFAULT_MAX_SESSIONS_PER_PRINCIPAL):
            r = await client.post("/mcp/agent", headers=hdrs, json=_init_body(idx + 1))
            assert r.status_code == 200
            sids.append(r.headers["mcp-session-id"])

        # Advance 6.2s (<10s grace floor) -> #33 must return 429 with Retry-After=4
        clock_now[0] += 6.2
        r_429 = await client.post("/mcp/agent", headers=hdrs, json=_init_body(33))
        assert r_429.status_code == 429
        assert "mcp-session-id" not in r_429.headers
        assert r_429.headers["retry-after"] == "4"

        body = r_429.json()
        assert body["type"] == "about:blank"
        assert body["title"] == "Session Quota Exceeded"
        assert body["status"] == 429
        assert body["code"] == "SESSION_QUOTA_EXCEEDED"
        assert body["limit"] == 32
        assert body["in_flight_count"] == 0
        assert body["recent_grace_count"] == 32
        assert body["retry_after_seconds"] == 4

        # Zero session IDs or token digests leaked in response body
        raw_text = r_429.text
        assert "mcss1." not in raw_text
        assert tok_sha_hex not in raw_text
        for sid in sids:
            assert sid not in raw_text

        # Exact 10.0s boundary -> #33 succeeds and evicts #1
        clock_now[0] += 3.8
        r_ok = await client.post("/mcp/agent", headers=hdrs, json=_init_body(34))
        assert r_ok.status_code == 200
        assert store.peek_session(sids[0]) is None


@pytest.mark.asyncio
async def test_suite_2_negative_in_flight_protection() -> None:
    """Verify in_flight == 1 protects from eviction and all-in-flight Retry-After == 60."""
    clock_now = [1_700_000_000.0]
    store = InMemorySessionStore(
        idle_ttl_s=3600.0,
        max_sessions=100,
        clock=lambda: clock_now[0],
        hmac_key=b"f" * 32,
    )

    started_event = asyncio.Event()
    release_event = asyncio.Event()

    reg = ToolRegistry(Surface.AGENT)

    async def _slow_tool(_args: dict[str, Any]) -> dict[str, Any]:
        started_event.set()
        await release_event.wait()
        return {"status": "done"}

    reg.register(
        ToolSpec(
            name="slow_probe",
            description="Blocks until released",
            surface=Surface.AGENT,
            input_schema={"type": "object", "properties": {}},
            handler=_slow_tool,
        )
    )
    reg.freeze()

    app, _ = _build_clocked_app(store, registry=reg)
    hdrs = {"Authorization": "Bearer " + "kb_" + "agt_844_inflight_user"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sids: list[str] = []
        for idx in range(DEFAULT_MAX_SESSIONS_PER_PRINCIPAL):
            r = await client.post("/mcp/agent", headers=hdrs, json=_init_body(idx + 1))
            assert r.status_code == 200
            sids.append(r.headers["mcp-session-id"])

        # Advance 15s, refresh #2..#32 at t+15s (so only #1 is >10s idle once t reaches t+20s)
        clock_now[0] += 15.0
        for sid in sids[1:]:
            ping_r = await client.post(
                "/mcp/agent",
                headers={**hdrs, "Mcp-Session-Id": sid},
                json={"jsonrpc": "2.0", "id": 500, "method": "ping"},
            )
            assert ping_r.status_code == 200

        # Launch slow RPC on #1 so #1 has in_flight == 1
        slow_task = asyncio.create_task(
            client.post(
                "/mcp/agent",
                headers={**hdrs, "Mcp-Session-Id": sids[0]},
                json={
                    "jsonrpc": "2.0",
                    "id": 600,
                    "method": "tools/call",
                    "params": {"name": "slow_probe", "arguments": {}},
                },
            )
        )
        await started_event.wait()
        assert store.get_in_flight_count(sids[0]) == 1

        # Advance 5s so #2..#32 are 5s old (<10s) and #1 has in_flight == 1 -> 429
        clock_now[0] += 5.0
        r_429 = await client.post("/mcp/agent", headers=hdrs, json=_init_body(33))
        assert r_429.status_code == 429
        diag = r_429.json()
        assert diag["code"] == "SESSION_QUOTA_EXCEEDED"
        assert diag["limit"] == 32
        assert diag["in_flight_count"] == 1
        assert diag["recent_grace_count"] == 31
        assert diag["retry_after_seconds"] == 5

        # Release slow RPC -> in_flight drops back to 0
        release_event.set()
        slow_resp = await slow_task
        assert slow_resp.status_code == 200
        assert store.get_in_flight_count(sids[0]) == 0

    # Verify all-32-in-flight Retry-After == 60
    for sid in sids:
        store.acquire_in_flight(sid)
    try:
        sess_0 = store.peek_session(sids[0])
        assert sess_0 is not None
        with pytest.raises(SessionQuotaExceededError) as exc_info:
            store.create_session(Surface.AGENT, principal_key=sess_0.principal_key)
        assert exc_info.value.in_flight_count == 32
        assert exc_info.value.recent_grace_count == 0
        assert exc_info.value.retry_after_seconds == 60
    finally:
        for sid in sids:
            store.release_in_flight(sid)
            assert store.get_in_flight_count(sid) == 0


@pytest.mark.asyncio
async def test_suite_2_negative_streaming_response_lease_hold() -> None:
    """Verify StreamingResponse holds in_flight lease until stream completes or closes."""
    clock_now = [1_700_000_000.0]
    stream_release = asyncio.Event()
    orig_closed = asyncio.Event()

    class _StreamingHandler(McpProtocolHandler):
        async def _dispatch_method(
            self,
            method: str,  # noqa: ARG002
            req_id: object,  # noqa: ARG002
            params: object,  # noqa: ARG002
            **_kwargs: Any,  # noqa: ANN401
        ) -> Response:
            async def _gen() -> AsyncIterator[bytes]:
                try:
                    yield b"data: chunk1\n\n"
                    await stream_release.wait()
                    yield b"data: chunk2\n\n"
                finally:
                    orig_closed.set()

            return StreamingResponse(_gen(), media_type="text/event-stream")

    stream_store = InMemorySessionStore(
        clock=lambda: clock_now[0],
        hmac_key=b"s" * 32,
        max_sessions_per_principal=1,
    )
    _, stream_handler = _build_clocked_app(stream_store, handler_cls=_StreamingHandler)
    sess = stream_store.create_session(Surface.AGENT, principal_key="principal:stream")

    def _stream_req() -> Request:
        raw = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}).encode("utf-8")

        async def _recv() -> dict[str, Any]:
            return {"type": "http.request", "body": raw, "more_body": False}

        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/mcp/agent",
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"mcp-session-id", sess.session_id.encode("ascii")),
                ],
            },
            receive=_recv,
        )

    # 1. Lease stays active across chunk1 and blocks eviction even past >=10s grace
    resp = await stream_handler.handle_request(_stream_req())
    assert isinstance(resp, StreamingResponse)
    assert stream_store.get_in_flight_count(sess.session_id) == 1

    body_iter = resp.body_iterator.__aiter__()
    chunk1 = await anext(body_iter)
    assert chunk1 == b"data: chunk1\n\n"
    assert stream_store.get_in_flight_count(sess.session_id) == 1

    clock_now[0] += 15.0
    with pytest.raises(SessionQuotaExceededError) as quota_exc:
        stream_store.create_session(Surface.AGENT, principal_key="principal:stream")
    assert quota_exc.value.in_flight_count == 1
    assert quota_exc.value.retry_after_seconds == 60

    stream_release.set()
    rest = [chunk async for chunk in body_iter]
    assert rest == [b"data: chunk2\n\n"]
    assert orig_closed.is_set()
    assert stream_store.get_in_flight_count(sess.session_id) == 0

    # 2. Early disconnect (aclose) mid-stream releases lease and closes inner generator
    stream_release.clear()
    orig_closed.clear()
    resp2 = await stream_handler.handle_request(_stream_req())
    assert isinstance(resp2, StreamingResponse)
    body_iter2 = resp2.body_iterator.__aiter__()
    assert await anext(body_iter2) == b"data: chunk1\n\n"
    assert stream_store.get_in_flight_count(sess.session_id) == 1
    aclose_fn = getattr(body_iter2, "aclose", None)
    assert callable(aclose_fn)
    await aclose_fn()
    assert orig_closed.is_set()
    assert stream_store.get_in_flight_count(sess.session_id) == 0


@pytest.mark.asyncio
async def test_suite_2_rate_limit_enforced_before_session_creation() -> None:
    """Verify MCP_INITIALIZE_RATE_LIMIT (30/60s) executes before _create_bounded_session()."""
    settings = McpSettings(mode="standalone_inprocess")
    app = create_mcp_app(
        settings,
        internal_client=_mock_client(settings),
        agent_registry=_build_registry(),
        rate_limiter=InMemorySlidingWindowRateLimiter(max_keys=100),
    )
    hdrs = {"Authorization": "Bearer " + "kb_" + "agt_844_rluser"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        for idx in range(MCP_INITIALIZE_RATE_LIMIT.limit):
            ok = await client.post("/mcp/agent", headers=hdrs, json=_init_body(idx + 1))
            assert ok.status_code == 200

        blocked = await client.post("/mcp/agent", headers=hdrs, json=_init_body(999))
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "RATE_LIMITED"


# ---------------------------------------------------------------------------
# Suite 3: Cross-Principal Isolation, Zero Cutoff Bump, Cancellation & Recovery
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_suite_3_cross_principal_isolation_and_zero_cutoff_advancement() -> None:
    """Verify attacker LRU churn never evicts victim and never bumps stateless cutoff."""
    clock_now = [1_700_000_000.0]
    hmac_key = b"c" * 32
    store = InMemorySessionStore(
        idle_ttl_s=3600.0,
        max_sessions=200,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    app, _ = _build_clocked_app(store)
    victim_hdrs = {"Authorization": "Bearer " + "kb_" + "agt_844_victim"}
    attacker_hdrs = {"Authorization": "Bearer " + "kb_" + "agt_844_attacker"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        v_init = await client.post("/mcp/agent", headers=victim_hdrs, json=_init_body(1))
        assert v_init.status_code == 200
        victim_sid = v_init.headers["mcp-session-id"]

        attacker_sids: list[str] = []
        for idx in range(DEFAULT_MAX_SESSIONS_PER_PRINCIPAL):
            r = await client.post("/mcp/agent", headers=attacker_hdrs, json=_init_body(10 + idx))
            assert r.status_code == 200
            attacker_sids.append(r.headers["mcp-session-id"])

        # Trigger 68 idle-LRU evictions strictly inside attacker's bucket
        for wave in range(68):
            clock_now[0] += 11.0
            r_more = await client.post(
                "/mcp/agent",
                headers=attacker_hdrs,
                json=_init_body(100 + wave),
            )
            assert r_more.status_code == 200

        # _stateless_revocation_cutoff_iat must remain untouched (None)
        assert store._stateless_revocation_cutoff_iat is None  # noqa: SLF001

        # Victim session remains active locally AND recovers cleanly on a restarted worker
        v_ping = await client.post(
            "/mcp/agent",
            headers={**victim_hdrs, "Mcp-Session-Id": victim_sid},
            json={"jsonrpc": "2.0", "id": 900, "method": "ping"},
        )
        assert v_ping.status_code == 200

        restarted_store = InMemorySessionStore(
            idle_ttl_s=3600.0,
            clock=lambda: clock_now[0],
            hmac_key=hmac_key,
        )
        assert restarted_store.get_session(victim_sid) is not None


@pytest.mark.asyncio
async def test_suite_3_exception_and_cancellation_in_flight_cleanup() -> None:
    """Verify in_flight releases on exception and CancelledError without negative counts."""
    clock_now = [1_700_000_000.0]
    store = InMemorySessionStore(clock=lambda: clock_now[0], hmac_key=b"e" * 32)
    cancelled_event = asyncio.Event()
    started_cancel = asyncio.Event()

    class _FaultyHandler(McpProtocolHandler):
        async def _dispatch_method(
            self,
            method: str,
            req_id: object,  # noqa: ARG002
            params: object,  # noqa: ARG002
            **_kwargs: Any,  # noqa: ANN401
        ) -> Response:
            if method == "explode":
                msg = "boom"
                raise RuntimeError(msg)
            if method == "hang":
                started_cancel.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    cancelled_event.set()
                    raise
            return Response(status_code=200)

    _, handler = _build_clocked_app(store, handler_cls=_FaultyHandler)
    sess = store.create_session(Surface.AGENT, principal_key="principal:err")

    def _make_req(payload: dict[str, Any]) -> Request:
        raw = json.dumps(payload).encode("utf-8")

        async def _receive() -> dict[str, Any]:
            return {"type": "http.request", "body": raw, "more_body": False}

        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/mcp/agent",
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"mcp-session-id", sess.session_id.encode("ascii")),
                ],
                "client": ("127.0.0.1", 12345),
            },
            receive=_receive,
        )

    # 1. RuntimeError inside _dispatch_method releases in_flight
    with pytest.raises(RuntimeError, match="boom"):
        await handler.handle_request(_make_req({"jsonrpc": "2.0", "id": 1, "method": "explode"}))
    assert store.get_in_flight_count(sess.session_id) == 0

    # 2. asyncio.CancelledError inside _dispatch_method releases in_flight
    task = asyncio.create_task(
        handler.handle_request(_make_req({"jsonrpc": "2.0", "id": 2, "method": "hang"}))
    )
    await started_cancel.wait()
    assert store.get_in_flight_count(sess.session_id) == 1
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert cancelled_event.is_set()
    assert store.get_in_flight_count(sess.session_id) == 0

    # 3. Extra release_in_flight calls never go negative and clean dictionary keys
    store.release_in_flight(sess.session_id)
    store.release_in_flight("unknown-sid")
    assert sess.session_id not in store._in_flight  # noqa: SLF001
    assert "unknown-sid" not in store._in_flight  # noqa: SLF001


@pytest.mark.asyncio
async def test_suite_3_custom_session_store_safety() -> None:
    """Verify custom SessionStore without acquire/release_in_flight or peek_session works."""

    class _MinimalCustomStore:
        def __init__(self) -> None:
            self._s = Session(
                session_id="custom-min-844",
                surface=Surface.AGENT,
                created_at_s=1.0,
                last_seen_s=1.0,
            )

        def create_session(
            self,
            _surface: Surface,
            *,
            token_sha256: bytes | None = None,
            scope_fingerprint: bytes | None = None,
            protocol_version: str = PROTOCOL_VERSION,
        ) -> Session:
            return Session(
                session_id=self._s.session_id,
                surface=Surface.AGENT,
                created_at_s=1.0,
                last_seen_s=1.0,
                token_sha256=token_sha256,
                scope_fingerprint=scope_fingerprint,
                protocol_version=protocol_version,
            )

        def get_session(self, session_id: str) -> Session | None:
            return self._s if session_id == self._s.session_id else None

        def touch_session(self, _session_id: str) -> None:
            pass

        def delete_session(self, _session_id: str) -> bool:
            return True

    custom_handler = McpProtocolHandler(
        Surface.AGENT,
        _build_registry(),
        _MinimalCustomStore(),
        McpSettings(mode="standalone_inprocess", auth_enabled=False),
    )
    raw_ping = json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping"}).encode("utf-8")

    async def _recv_ping() -> dict[str, Any]:
        return {"type": "http.request", "body": raw_ping, "more_body": False}

    custom_req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp/agent",
            "headers": [
                (b"content-type", b"application/json"),
                (b"mcp-session-id", b"custom-min-844"),
            ],
        },
        receive=_recv_ping,
    )
    custom_resp = await custom_handler.handle_request(custom_req)
    assert custom_resp.status_code == 200


@pytest.mark.asyncio
async def test_suite_3_stateless_recovery_quota_enforcement() -> None:
    """Verify stateless mcss1. recovery enforces per-principal 32-cap and idle-LRU eviction."""
    clock_now = [1_700_000_000.0]
    hmac_key = b"r" * 32
    caller_tok = "kb_" + "agt_844_stateless_caller"
    tok_bytes = hashlib.sha256(caller_tok.encode("utf-8")).digest()
    expected_pk = f"token:{tok_bytes.hex()}"

    # Mint 33 valid mcss1. tokens across two restarted workers for the same token_sha256
    w1 = InMemorySessionStore(clock=lambda: clock_now[0], hmac_key=hmac_key)
    tokens_batch_1 = [
        w1.create_session(
            Surface.AGENT,
            token_sha256=tok_bytes,
            principal_key=expected_pk,
        ).session_id
        for _ in range(DEFAULT_MAX_SESSIONS_PER_PRINCIPAL)
    ]
    w2 = InMemorySessionStore(clock=lambda: clock_now[0], hmac_key=hmac_key)
    extra_tok = w2.create_session(
        Surface.AGENT,
        token_sha256=tok_bytes,
        principal_key=expected_pk,
    ).session_id

    # Worker B recovers first 32 within <10s grace; 33rd recovery returns None (HTTP 404)
    worker_b = InMemorySessionStore(clock=lambda: clock_now[0], hmac_key=hmac_key)
    for sid in tokens_batch_1:
        clock_now[0] += 0.01
        rec = worker_b.get_session(sid)
        assert rec is not None
        assert rec.principal_key == expected_pk
    assert len(worker_b._principal_sessions[expected_pk]) == 32  # noqa: SLF001

    assert worker_b.get_session(extra_tok) is None

    # Over HTTP: 33rd stateless recovery within <10s returns 404
    app_b, _ = _build_clocked_app(worker_b)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_b),
        base_url="http://testserver",
    ) as client:
        r_404 = await client.post(
            "/mcp/agent",
            headers={
                "Authorization": f"Bearer {caller_tok}",
                "Mcp-Session-Id": extra_tok,
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
        assert r_404.status_code == 404

        # Advance past 10s grace -> recovering extra_tok succeeds (200) and evicts oldest #1
        clock_now[0] += 11.0
        r_200 = await client.post(
            "/mcp/agent",
            headers={
                "Authorization": f"Bearer {caller_tok}",
                "Mcp-Session-Id": extra_tok,
            },
            json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        )
        assert r_200.status_code == 200
        assert worker_b.peek_session(tokens_batch_1[0]) is None
        assert worker_b.get_session(tokens_batch_1[0]) is None

    # Principal context override takes precedence over token:<hex> during HTTP recovery
    worker_c = InMemorySessionStore(clock=lambda: clock_now[0], hmac_key=hmac_key)
    minted = worker_c.create_session(
        Surface.AGENT,
        token_sha256=tok_bytes,
        principal_key="principal:user-ctx-1",
    )
    worker_d = InMemorySessionStore(clock=lambda: clock_now[0], hmac_key=hmac_key)
    handler_d = McpProtocolHandler(
        Surface.AGENT,
        _build_registry(),
        worker_d,
        McpSettings(mode="standalone_inprocess", auth_enabled=False),
    )

    raw_ping = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}).encode("utf-8")

    async def _recv_ctx() -> dict[str, Any]:
        return {"type": "http.request", "body": raw_ping, "more_body": False}

    req_ctx = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp/agent",
            "headers": [
                (b"content-type", b"application/json"),
                (b"authorization", f"Bearer {caller_tok}".encode("ascii")),
                (b"mcp-session-id", minted.session_id.encode("ascii")),
            ],
        },
        receive=_recv_ctx,
    )
    req_ctx.state.mcp_auth = McpAuthContext(
        token=caller_tok,
        token_sha256=tok_bytes,
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        principal_id="user-ctx-1",
    )
    resp_ctx = await handler_d.handle_request(req_ctx)
    assert resp_ctx.status_code == 200
    assert "principal:user-ctx-1" in worker_d._principal_sessions  # noqa: SLF001
    assert expected_pk not in worker_d._principal_sessions  # noqa: SLF001
