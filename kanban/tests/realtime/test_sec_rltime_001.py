# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-806 (SEC-RLTIME-001).

Covers:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (CWE-400 slow WebSocket fan-out stall, queue overflow,
   write timeout, exception isolation, and pong-timeout eviction)
3. Environment & Mode Compatibility Parity (standalone, production, ASGI /ws)
4. Resource, Concurrency & Boundary Limits (<= 250ms security revocation SLA,
   concurrent slow+healthy fan-out, and fail-closed parameter validation)
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from starlette.websockets import WebSocketDisconnect

from database.outbox.broker import OutboxEnvelope
from database.session import RLSContext, RLSSessionFactory
from kanban.app import create_app
from kanban.realtime.hub import (
    WS_CLOSE_DRAINING,
    WS_CLOSE_SLOW_CONSUMER,
    WS_CLOSE_UNAUTHENTICATED,
    RealtimeHub,
    SSEConnection,
    WebSocketConnection,
)
from kanban.settings import Settings
from kanban.tests.realtime.conftest import (
    AsyncWebSocketTestClient,
    create_auth_session,
    create_realtime_test_fixtures,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.auth.sessions.service import SessionService


class RecordingWebSocket:
    """Fake WebSocket supporting fast recording, blocking stalls, or error injection."""

    def __init__(
        self,
        *,
        block_event: asyncio.Event | None = None,
        send_error: Exception | None = None,
        close_hang_event: asyncio.Event | None = None,
    ) -> None:
        """Initialize fake WebSocket with optional stall/error hooks."""
        self.sent_texts: list[str] = []
        self.closed_code: int | None = None
        self.closed_reason: str | None = None
        self.is_closed = False
        self.block_event = block_event
        self.send_error = send_error
        self.close_hang_event = close_hang_event

    async def send_text(self, data: str) -> None:
        """Send text frame, optionally stalling or raising to simulate slow/dead clients."""
        if self.send_error is not None:
            raise self.send_error
        if self.block_event is not None:
            await self.block_event.wait()
        if self.is_closed:
            raise WebSocketDisconnect(1000, "Closed")
        self.sent_texts.append(data)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        """Close socket, optionally stalling to test bounded close timeouts."""
        if self.close_hang_event is not None:
            await self.close_hang_event.wait()
        self.is_closed = True
        self.closed_code = code
        self.closed_reason = reason


class FailingCustomConnection:
    """Fake non-WebSocket RealtimeConnection raising on outbound writes."""

    def __init__(self, workspace_id: uuid.UUID, principal_id: uuid.UUID) -> None:
        """Initialize failing connection stub."""
        self.id = uuid.uuid4()
        self.workspace_id = workspace_id
        self.principal_id = principal_id
        self.session_id = uuid.uuid4()
        self.token_sha256: bytes | None = None
        self.mcp_session_id: str | None = None
        self.subscribed_channels: set[str] = {f"workspace:{workspace_id}", "notifications:self"}

    async def send_json(self, data: dict[str, Any]) -> None:
        """Raise to verify per-connection exception isolation."""
        del data
        msg = "simulated custom send_json failure"
        raise RuntimeError(msg)

    async def send_event(self, envelope: OutboxEnvelope, channel: str) -> None:
        """Raise to verify per-connection exception isolation."""
        del envelope, channel
        msg = "simulated custom send_event failure"
        raise RuntimeError(msg)

    async def close(self, code: int, reason: str = "") -> None:
        """No-op close."""
        del code, reason


class InMemoryTestBroker:
    """Minimal RealtimeBroker yielding queued envelopes for listener loop tests."""

    def __init__(self) -> None:
        """Initialize broker queue."""
        self.queue: asyncio.Queue[OutboxEnvelope] = asyncio.Queue()
        self.subscribe_calls = 0

    async def publish(self, event: OutboxEnvelope) -> None:
        """Publish envelope onto broker queue."""
        await self.queue.put(event)

    async def subscribe(
        self,
        topic_pattern: str = "*",
        workspace_id: uuid.UUID | None = None,
    ) -> AsyncIterator[OutboxEnvelope]:
        """Yield queued envelopes sequentially."""
        del topic_pattern, workspace_id
        self.subscribe_calls += 1
        while True:
            yield await self.queue.get()

    async def close(self) -> None:
        """Close broker resources."""


def _make_envelope(
    workspace_id: uuid.UUID,
    *,
    seq: int = 1,
    topic: str = "workspace.updated",
    payload: dict[str, Any] | None = None,
) -> OutboxEnvelope:
    """Construct a deterministic OutboxEnvelope for hub tests."""
    return OutboxEnvelope(
        id=uuid.uuid4(),
        seq=seq,
        workspace_id=workspace_id,
        project_id=None,
        object_id=None,
        topic=topic,
        payload=payload if payload is not None else {"title": f"event-{seq}"},
        created_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_sec_rltime_001_authorized_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 1: Legitimate WS & SSE clients receive live events, pings, and clean drain."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]

    broker = InMemoryTestBroker()
    hub = RealtimeHub(
        broker=broker,
        session_factory=factory,
        session_service=session_service,
        ping_interval_s=0.03,
        pong_timeout_s=0.25,
    )
    await hub.start()

    ws_fast = RecordingWebSocket()
    conn_ws = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=ws_fast,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=uuid.uuid4(),
        subscribed_channels={f"workspace:{ws_id}"},
    )
    conn_sse = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=maya_id,
        session_id=uuid.uuid4(),
        subscribed_channels={f"workspace:{ws_id}"},
    )
    assert await hub.register_connection(conn_ws) is True
    assert await hub.register_connection(conn_sse) is True

    try:
        env = _make_envelope(ws_id, seq=101, payload={"name": "Board Updated"})
        await broker.publish(env)
        await asyncio.sleep(0.05)

        # Refresh pong timestamp as an active client does
        conn_ws.last_pong_at = datetime.now(UTC)
        await asyncio.sleep(0.05)

        event_frames = [
            json.loads(raw) for raw in ws_fast.sent_texts if json.loads(raw)["type"] == "event"
        ]
        assert len(event_frames) == 1
        assert event_frames[0]["event_id"] == "101"
        assert event_frames[0]["topic"] == "workspace.updated"
        assert event_frames[0]["channel"] == f"workspace:{ws_id}"
        assert event_frames[0]["payload"] == {"name": "Board Updated"}

        ping_frames = [
            json.loads(raw) for raw in ws_fast.sent_texts if json.loads(raw)["type"] == "ping"
        ]
        assert len(ping_frames) >= 1
        assert conn_ws.id in {c.id for c in hub.get_user_connections(ws_id, admin_id)}
        assert hub.get_status() == hub.get_diagnostics_snapshot()

        # Direct send_event helper preserves wire frame compatibility
        direct_env = _make_envelope(ws_id, seq=102, payload={"name": "Direct"})
        await conn_ws.send_event(direct_env, f"workspace:{ws_id}")
        assert any(json.loads(raw).get("event_id") == "102" for raw in ws_fast.sent_texts)

        sse_frame = await conn_sse.queue.get()
        assert sse_frame is not None
        assert "workspace.updated" in sse_frame or "heartbeat" in sse_frame
    finally:
        await hub.drain(timeout_seconds=0.5)

    assert ws_fast.is_closed is True
    assert ws_fast.closed_code == WS_CLOSE_DRAINING
    assert any(json.loads(raw)["type"] == "server.draining" for raw in ws_fast.sent_texts)
    with pytest.raises(WebSocketDisconnect):
        await ws_fast.send_text("after-close")


@pytest.mark.asyncio
async def test_sec_rltime_001_slow_client_stall_isolated_and_revocation_sla_preserved(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2a: Slow stalled WS client cannot block global broker fan-out or revocation SLA."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    other_ws_id = uuid.uuid4()

    broker = InMemoryTestBroker()
    hub = RealtimeHub(
        broker=broker,
        session_factory=factory,
        session_service=session_service,
        ping_interval_s=10.0,
        pong_timeout_s=30.0,
    )
    await hub.start()

    stall_gate = asyncio.Event()
    slow_ws = RecordingWebSocket(block_event=stall_gate, close_hang_event=stall_gate)
    healthy_ws = RecordingWebSocket()
    revoked_ws = RecordingWebSocket()

    slow_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=slow_ws,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=maya_id,
        session_id=uuid.uuid4(),
        subscribed_channels={f"workspace:{ws_id}"},
        send_timeout_s=0.06,
        close_timeout_s=0.03,
    )
    healthy_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=healthy_ws,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=uuid.uuid4(),
        subscribed_channels={f"workspace:{ws_id}"},
    )
    revoked_session_id = uuid.uuid4()
    revoked_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=revoked_ws,  # type: ignore[arg-type]
        workspace_id=other_ws_id,
        principal_id=uuid.uuid4(),
        session_id=revoked_session_id,
        subscribed_channels={f"workspace:{other_ws_id}"},
    )

    await hub.register_connection(slow_conn)
    await hub.register_connection(healthy_conn)
    await hub.register_connection(revoked_conn)

    try:
        # 1. Publish project event matching both slow_conn and healthy_conn via workspace sub
        t_start = time.monotonic()
        await broker.publish(
            replace(
                _make_envelope(ws_id, seq=501, payload={"title": "Fanout Check"}),
                project_id=fixtures["proj_id"],
                topic="project.updated",
            )
        )

        # 2. Immediately publish security.session_revoked on another workspace
        await broker.publish(
            _make_envelope(
                other_ws_id,
                seq=502,
                topic="security.session_revoked",
                payload={"session_id": str(revoked_session_id)},
            )
        )

        # Healthy delivery and revocation must complete well below 250ms while slow_conn stalls
        for _ in range(40):
            if healthy_ws.sent_texts and revoked_ws.is_closed:
                break
            await asyncio.sleep(0.005)

        elapsed_ms = (time.monotonic() - t_start) * 1000.0
        assert len(healthy_ws.sent_texts) == 1
        assert json.loads(healthy_ws.sent_texts[0])["event_id"] == "501"
        assert revoked_ws.is_closed is True
        assert revoked_ws.closed_code == WS_CLOSE_UNAUTHENTICATED
        assert hub.get_connection(revoked_conn.id) is None
        assert elapsed_ms < 250.0, f"Fan-out/revocation stalled for {elapsed_ms:.1f}ms"
        assert broker.subscribe_calls == 1

        # 3. After write timeout expires, slow consumer is evicted and unregistered
        await asyncio.sleep(0.14)
        assert hub.get_connection(slow_conn.id) is None
        assert slow_ws.sent_texts == []
        snap = hub.get_diagnostics_snapshot()
        assert snap["slow_consumer_evictions"] >= 1
    finally:
        stall_gate.set()
        await hub.drain(timeout_seconds=0.5)


@pytest.mark.asyncio
async def test_sec_rltime_001_queue_overflow_evicts_slow_consumer_without_blocking(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2b: Overflowing bounded outbound send_queue immediately evicts slow consumer."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]

    hub = RealtimeHub(session_factory=factory)
    stall_gate = asyncio.Event()
    slow_ws = RecordingWebSocket(block_event=stall_gate)
    healthy_ws = RecordingWebSocket()

    slow_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=slow_ws,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=maya_id,
        session_id=uuid.uuid4(),
        subscribed_channels={f"workspace:{ws_id}"},
        send_queue_maxsize=2,
        send_timeout_s=5.0,
        close_timeout_s=0.05,
    )
    healthy_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=healthy_ws,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=uuid.uuid4(),
        subscribed_channels={f"workspace:{ws_id}"},
    )
    await hub.register_connection(slow_conn)
    await hub.register_connection(healthy_conn)

    try:
        ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
        async with factory.session(ctx) as session:
            # Event 1 enters writer (in-flight), Events 2 & 3 fill queue (maxsize=2),
            # Event 4 triggers QueueFull immediate eviction.
            for seq in range(1, 5):
                await hub.dispatch_envelope(
                    session,
                    replace(
                        _make_envelope(ws_id, seq=seq),
                        project_id=fixtures["proj_id"],
                        topic="project.updated",
                    ),
                )

        await asyncio.sleep(0.02)
        assert len(healthy_ws.sent_texts) == 4
        assert slow_ws.is_closed is True
        assert slow_ws.closed_code == WS_CLOSE_SLOW_CONSUMER
        assert slow_ws.closed_reason == "SEND_QUEUE_FULL"
        assert hub.get_connection(slow_conn.id) is None
        assert slow_conn.enqueue_json({"type": "after_close"}) is False
    finally:
        stall_gate.set()
        await hub.drain(timeout_seconds=0.5)


@pytest.mark.asyncio
async def test_sec_rltime_001_heartbeat_nonblocking_and_pong_timeout_eviction() -> None:
    """Case 2c: Heartbeat loop never stalls on slow WS and evicts stale last_pong_at sockets."""
    hub = RealtimeHub(ping_interval_s=0.02, pong_timeout_s=0.04)
    stall_gate = asyncio.Event()

    slow_ws = RecordingWebSocket(block_event=stall_gate)
    stale_ws = RecordingWebSocket()
    active_ws = RecordingWebSocket()

    slow_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=slow_ws,  # type: ignore[arg-type]
        workspace_id=uuid.uuid4(),
        principal_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        send_timeout_s=0.5,
        close_timeout_s=0.03,
    )
    stale_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=stale_ws,  # type: ignore[arg-type]
        workspace_id=uuid.uuid4(),
        principal_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        last_pong_at=datetime.now(UTC) - timedelta(seconds=1),
        close_timeout_s=0.03,
    )
    active_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=active_ws,  # type: ignore[arg-type]
        workspace_id=uuid.uuid4(),
        principal_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
    )

    await hub.register_connection(slow_conn)
    await hub.register_connection(stale_conn)
    await hub.register_connection(active_conn)
    await hub.start()

    try:
        # Keep active_conn fresh and slow_conn within pong budget while heartbeat ticks
        await asyncio.sleep(0.035)
        active_conn.last_pong_at = datetime.now(UTC)
        slow_conn.last_pong_at = datetime.now(UTC)

        # Stale connection evicted with PONG_TIMEOUT; active connection received ping immediately
        assert stale_ws.is_closed is True
        assert stale_ws.closed_code == WS_CLOSE_SLOW_CONSUMER
        assert stale_ws.closed_reason == "PONG_TIMEOUT"
        assert hub.get_connection(stale_conn.id) is None
        assert any(json.loads(raw)["type"] == "ping" for raw in active_ws.sent_texts)
        assert hub.get_connection(active_conn.id) is active_conn
        assert hub.get_diagnostics_snapshot()["pong_timeout_evictions"] >= 1
    finally:
        stall_gate.set()
        await hub.drain(timeout_seconds=0.5)


@pytest.mark.asyncio
async def test_sec_rltime_001_per_connection_exception_isolation(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2d: Send errors on one connection never abort fan-out or crash broker loop."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]

    broker = InMemoryTestBroker()
    hub = RealtimeHub(broker=broker, session_factory=factory)
    await hub.start()

    failing_ws = RecordingWebSocket(send_error=RuntimeError("broken pipe"))
    healthy_ws = RecordingWebSocket()

    failing_ws_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=failing_ws,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=maya_id,
        session_id=uuid.uuid4(),
        subscribed_channels={f"workspace:{ws_id}", "notifications:self"},
    )
    failing_custom_conn = FailingCustomConnection(ws_id, admin_id)
    healthy_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=healthy_ws,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=uuid.uuid4(),
        subscribed_channels={f"workspace:{ws_id}", "notifications:self"},
    )

    await hub.register_connection(failing_ws_conn)
    await hub.register_connection(failing_custom_conn)
    await hub.register_connection(healthy_conn)

    try:
        # 1. Standard fan-out: failing WS & failing custom connection must not stop healthy_conn
        await broker.publish(
            replace(
                _make_envelope(ws_id, seq=601, payload={"title": "Isolated"}),
                project_id=fixtures["proj_id"],
                topic="project.updated",
            )
        )
        await asyncio.sleep(0.05)

        assert len(healthy_ws.sent_texts) == 1
        assert json.loads(healthy_ws.sent_texts[0])["event_id"] == "601"
        assert failing_ws.is_closed is True
        assert failing_ws.closed_code == WS_CLOSE_SLOW_CONSUMER
        assert failing_ws.closed_reason == "SEND_FAILED"
        assert hub.get_connection(failing_ws_conn.id) is None
        assert broker.subscribe_calls == 1

        # 2. Notification fan-out: failing custom connection isolated from healthy recipient
        await broker.publish(
            _make_envelope(
                ws_id,
                seq=602,
                topic="notification.read",
                payload={"recipient_principal_id": str(admin_id), "notification_id": "n1"},
            )
        )
        await asyncio.sleep(0.05)
        assert len(healthy_ws.sent_texts) == 2
        assert json.loads(healthy_ws.sent_texts[1])["event_id"] == "602"

        # 3. Malformed security event UUIDs do not crash broker loop
        await broker.publish(
            _make_envelope(
                ws_id,
                seq=603,
                topic="security.session_revoked",
                payload={"session_id": "not-a-uuid", "principal_id": "also-bad"},
            )
        )
        await asyncio.sleep(0.03)
        assert broker.subscribe_calls == 1
        assert hub.get_connection(healthy_conn.id) is healthy_conn
    finally:
        await hub.drain(timeout_seconds=0.5)


@pytest.mark.asyncio
async def test_sec_rltime_001_mode_parity_and_asgi_drain_with_stalled_peer(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 3: ASGI /ws standalone & production parity plus non-blocking drain with slow peer."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]

    # Standalone mode hub (broker=None) + production mode ASGI app
    for mode, origin in (
        ("standalone", "http://localhost:5173"),
        ("production", "https://kanban.example"),
    ):
        settings = Settings(
            deployment_mode=mode,  # type: ignore[arg-type]
            public_base_url="https://kanban.example",
            standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
        )
        app = create_app(settings)
        app.state.session_factory = factory
        app.state.session_service = session_service
        hub = RealtimeHub(
            broker=None,
            session_factory=factory,
            session_service=session_service,
            ping_interval_s=10.0,
        )
        app.state.realtime_hub = hub
        await hub.start()

        auth_sess = await create_auth_session(
            factory, session_service, principal_id=admin_id, workspace_id=ws_id
        )

        # Register a stalled peer alongside the real ASGI client
        stall_gate = asyncio.Event()
        slow_peer_ws = RecordingWebSocket(block_event=stall_gate, close_hang_event=stall_gate)
        slow_peer = WebSocketConnection(
            id=uuid.uuid4(),
            websocket=slow_peer_ws,  # type: ignore[arg-type]
            workspace_id=ws_id,
            principal_id=fixtures["maya_id"],
            session_id=uuid.uuid4(),
            subscribed_channels={f"workspace:{ws_id}"},
            send_timeout_s=5.0,
            close_timeout_s=0.05,
        )
        await hub.register_connection(slow_peer)
        slow_peer.enqueue_json({"type": "event", "seq": 1})

        try:
            async with AsyncWebSocketTestClient(
                app,
                headers={
                    "Cookie": f"__Host-kb_session={auth_sess.cookie_val}",
                    "Origin": origin,
                },
            ) as client:
                await client.send_text(
                    json.dumps(
                        {
                            "op": "subscribe",
                            "req_id": f"sub-{mode}",
                            "channels": [f"workspace:{ws_id}"],
                        }
                    )
                )
                ack = await client.receive_json()
                assert ack["type"] == "subscribe_ack"

                await client.send_text(json.dumps({"op": "pong"}))
                await client.send_text(json.dumps({"op": "ping", "req_id": "p1"}))
                pong = await client.receive_json()
                assert pong["type"] == "pong"

                t_drain = time.monotonic()
                drain_task = asyncio.create_task(hub.drain(timeout_seconds=0.4))
                draining_msg = await client.receive_json()
                assert draining_msg == {"type": "server.draining", "retry_ms": 1000}

                with pytest.raises(WebSocketDisconnect) as exc_info:
                    await client.receive_json()
                assert exc_info.value.code == WS_CLOSE_DRAINING
                await drain_task
                assert (time.monotonic() - t_drain) < 0.5
        finally:
            stall_gate.set()
            await hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
async def test_sec_rltime_001_resource_boundaries_and_concurrent_revocation_limits() -> None:
    """Case 4: Boundary validation, exact queue threshold, and concurrent revocation SLA."""
    dummy_ws = RecordingWebSocket()
    ws_id = uuid.uuid4()
    principal_id = uuid.uuid4()

    # 1. Fail-closed parameter boundary validation
    with pytest.raises(ValueError, match="send_queue_maxsize"):
        WebSocketConnection(
            id=uuid.uuid4(),
            websocket=dummy_ws,  # type: ignore[arg-type]
            workspace_id=ws_id,
            principal_id=principal_id,
            session_id=uuid.uuid4(),
            send_queue_maxsize=0,
        )
    with pytest.raises(ValueError, match="send_timeout_s"):
        WebSocketConnection(
            id=uuid.uuid4(),
            websocket=dummy_ws,  # type: ignore[arg-type]
            workspace_id=ws_id,
            principal_id=principal_id,
            session_id=uuid.uuid4(),
            send_timeout_s=0.0,
        )
    with pytest.raises(ValueError, match="close_timeout_s"):
        WebSocketConnection(
            id=uuid.uuid4(),
            websocket=dummy_ws,  # type: ignore[arg-type]
            workspace_id=ws_id,
            principal_id=principal_id,
            session_id=uuid.uuid4(),
            close_timeout_s=-1.0,
        )
    with pytest.raises(ValueError, match="ping_interval_s"):
        RealtimeHub(ping_interval_s=0.0)
    with pytest.raises(ValueError, match="pong_timeout_s"):
        RealtimeHub(pong_timeout_s=-0.1)
    with pytest.raises(ValueError, match="session_check_interval_s"):
        RealtimeHub(session_check_interval_s=0.0)

    # 2. Exact queue boundary: maxsize=3 delivers all queued frames cleanly when unblocked
    gate = asyncio.Event()
    bounded_ws = RecordingWebSocket(block_event=gate)
    bounded_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=bounded_ws,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=principal_id,
        session_id=uuid.uuid4(),
        send_queue_maxsize=3,
        send_timeout_s=2.0,
    )
    assert bounded_conn.enqueue_json({"idx": 1}) is True
    await asyncio.sleep(0)  # idx 1 is now in-flight inside _writer_loop
    assert bounded_conn.enqueue_json({"idx": 2}) is True
    assert bounded_conn.enqueue_json({"idx": 3}) is True
    assert bounded_conn.enqueue_json({"idx": 4}) is True  # Queue now at exact capacity 3/3
    gate.set()
    await asyncio.sleep(0.02)
    assert [json.loads(x)["idx"] for x in bounded_ws.sent_texts] == [1, 2, 3, 4]
    assert bounded_ws.is_closed is False

    # 3. Concurrent revocation of multiple stalled connections within <= 250ms SLA
    hub = RealtimeHub()
    stall = asyncio.Event()
    stalled_conns: list[WebSocketConnection] = []
    for _ in range(10):
        stalled_socket = RecordingWebSocket(block_event=stall, close_hang_event=stall)
        conn = WebSocketConnection(
            id=uuid.uuid4(),
            websocket=stalled_socket,  # type: ignore[arg-type]
            workspace_id=ws_id,
            principal_id=principal_id,
            session_id=uuid.uuid4(),
            send_timeout_s=5.0,
            close_timeout_s=0.04,
        )
        assert await hub.register_connection(conn) is True
        stalled_conns.append(conn)

    t0 = time.monotonic()
    await hub.handle_security_event(
        _make_envelope(
            ws_id,
            seq=900,
            topic="security.principal_deactivated",
            payload={"principal_id": str(principal_id)},
        )
    )
    revocation_ms = (time.monotonic() - t0) * 1000.0
    assert hub.active_connection_count == 0
    assert revocation_ms < 250.0, f"Concurrent revocation took {revocation_ms:.1f}ms"
    stall.set()
    await hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
async def test_sec_rltime_001_revocation_and_broker_envelope_exception_isolation(
    pg_worker_db: AsyncEngine,
) -> None:
    """Verify exception isolation in channel.revoked and _broker_listener_loop."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]

    # 1. channel.revoked exception isolation for custom & SSE connections
    hub = RealtimeHub(session_factory=factory)
    unauth_doc_id = uuid.uuid4()
    custom_fail = FailingCustomConnection(ws_id, maya_id)
    custom_fail.subscribed_channels.add(f"doc:{unauth_doc_id}")
    sse_maya = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=maya_id,
        session_id=uuid.uuid4(),
        subscribed_channels={f"doc:{unauth_doc_id}"},
    )
    await hub.register_connection(custom_fail)
    await hub.register_connection(sse_maya)

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        doc_env = OutboxEnvelope(
            id=uuid.uuid4(),
            seq=701,
            workspace_id=ws_id,
            project_id=fixtures["proj_id"],
            object_id=unauth_doc_id,
            topic="doc.updated",
            payload={"title": "Hidden"},
            created_at=datetime.now(UTC),
        )
        await hub.dispatch_envelope(session, doc_env)

    sse_revoked = await sse_maya.queue.get()
    assert sse_revoked is not None
    assert "channel.revoked" in sse_revoked
    await hub.drain(timeout_seconds=0.2)

    # 2. _broker_listener_loop isolates per-envelope dispatch exceptions without reconnect
    class FlakySessionFactory:
        def __init__(self) -> None:
            self.calls = 0

        def session(self, _ctx: RLSContext) -> Any:  # noqa: ANN401
            self.calls += 1
            if self.calls == 1:
                msg = "transient session failure"
                raise RuntimeError(msg)
            return factory.session(_ctx)

    broker = InMemoryTestBroker()
    flaky_hub = RealtimeHub(
        broker=broker,
        session_factory=FlakySessionFactory(),  # type: ignore[arg-type]
    )
    healthy_ws = RecordingWebSocket()
    healthy_conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=healthy_ws,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=uuid.uuid4(),
        subscribed_channels={f"workspace:{ws_id}"},
    )
    await flaky_hub.register_connection(healthy_conn)
    await flaky_hub.start()
    try:
        await broker.publish(_make_envelope(ws_id, seq=702))
        await broker.publish(_make_envelope(ws_id, seq=703))
        await asyncio.sleep(0.06)
        assert len(healthy_ws.sent_texts) == 1
        assert json.loads(healthy_ws.sent_texts[0])["event_id"] == "703"
        assert broker.subscribe_calls == 1
    finally:
        await flaky_hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
async def test_sec_rltime_001_session_recheck_loop_exception_isolation(
    pg_worker_db: AsyncEngine,
) -> None:
    """Verify _session_recheck_loop isolates per-connection errors and expires siblings."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]

    class FlakySessionService:
        def __init__(self) -> None:
            self.calls = 0

        async def check_session_readonly(self, _session: object, _token_hash: bytes) -> None:
            self.calls += 1
            if self.calls == 1:
                msg = "transient resolve failure"
                raise RuntimeError(msg)

    recheck_hub = RealtimeHub(
        session_factory=factory,
        session_service=FlakySessionService(),  # type: ignore[arg-type]
        session_check_interval_s=0.02,
    )
    ws_err = RecordingWebSocket()
    ws_exp = RecordingWebSocket()
    conn_err = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=ws_err,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=uuid.uuid4(),
        token_sha256=b"a" * 32,
    )
    conn_exp = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=ws_exp,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=maya_id,
        session_id=uuid.uuid4(),
        token_sha256=b"b" * 32,
    )
    await recheck_hub.register_connection(conn_err)
    await recheck_hub.register_connection(conn_exp)
    await recheck_hub.start()
    try:
        await asyncio.sleep(0.06)
        assert ws_exp.is_closed is True
        assert ws_exp.closed_code == WS_CLOSE_UNAUTHENTICATED
    finally:
        await recheck_hub.drain(timeout_seconds=0.2)
