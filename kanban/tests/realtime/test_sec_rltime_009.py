# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security tests for SEC-RLTIME-009 (KAN-752, CWE-613).

Covers:
1. Authorized Happy-Path Non-Regression: live SSE delivery, heartbeats, Last-Event-ID replay,
   and clean client disconnect unregistration.
2. Exploit / Bypass Closure (CWE-613):
   - Full-queue (1024 items) SSEConnection.close() / handle_security_event drains all buffered
     frames, sets closed=True, refuses subsequent enqueues, and enqueues the None sentinel so
     resuming generators yield 0 post-revocation events and terminate cleanly without hanging.
   - Pre-yield, pre-replay, and mid-replay revocation exits immediately without yielding frames.
   - Pre-stream exceptions (RuntimeError, CancelledError) in resolve_channel and pre-iteration
     disconnects / ASGI cancellations release the connection slot idempotently (0 slot leaks).
3. Environment & Mode Compatibility Parity (development, standalone, production, testserver).
4. Resource, Concurrency & Boundary Limits (1024 queue cap, 16-connection cap, concurrent
   full-queue revocations, -W error clean).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal

import pytest
from sqlalchemy import text
from starlette.responses import StreamingResponse

from database.outbox.broker import OutboxEnvelope
from database.session import RLSContext, RLSSessionFactory
from kanban.api.sse import (
    _sse_event_generator,
    _SSELifecycleIterator,
    handle_sse_endpoint,
)
from kanban.app import create_app
from kanban.realtime.hub import (
    MAX_CONNECTIONS_PER_PRINCIPAL,
    RealtimeHub,
    SSEConnection,
)
from kanban.settings import Settings
from kanban.tests.realtime.conftest import (
    AsyncSSETestClient,
    build_realtime_test_app,
    create_auth_session,
    create_realtime_test_fixtures,
)

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.auth.sessions.service import SessionService


def _conn_closed(conn: SSEConnection) -> bool:
    """Read conn.closed without mypy literal narrowing."""
    return conn.closed


def _make_envelope(
    ws_id: uuid.UUID,
    seq: int,
    *,
    ids: tuple[uuid.UUID | None, uuid.UUID | None] = (None, None),
    topic: str = "issue.updated",
    payload: dict[str, Any] | None = None,
) -> OutboxEnvelope:
    """Create a deterministic OutboxEnvelope for SSE tests."""
    proj_id, obj_id = ids
    return OutboxEnvelope(
        seq=seq,
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        object_id=obj_id,
        topic=topic,
        payload=payload or {"step": seq},
        created_at=datetime.now(UTC),
    )


def _build_mode_app(
    factory: RLSSessionFactory,
    service: SessionService,
    mode: str,
) -> tuple[Any, RealtimeHub]:
    """Build FastAPI app configured for the specified environment/deployment profile."""
    deployment_mode: Literal["standalone", "production"] = (
        "production" if mode == "production" else "standalone"
    )
    public_base_url = (
        "https://kanban.example"
        if mode == "production"
        else ("http://testserver" if mode == "testserver" else "http://localhost:8000")
    )
    settings = Settings(
        deployment_mode=deployment_mode,
        public_base_url=public_base_url,
        block_cleartext_http=(mode == "production"),
        standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
    )
    app = create_app(settings)
    app.state.session_factory = factory
    app.state.session_service = service
    hub = RealtimeHub(
        broker=None,
        session_factory=factory,
        session_service=service,
        ping_interval_s=60.0,
    )
    app.state.realtime_hub = hub
    return app, hub


@pytest.mark.asyncio
async def test_sec_rltime_009_authorized_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 1: Live SSE frames, heartbeats, replay, and normal disconnect cleanup still work."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    proj_id = fixtures["proj_id"]
    issue_id = fixtures["issue_id"]

    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(admin_ctx) as session:
        seq0 = int(
            (
                await session.execute(
                    text(
                        "INSERT INTO outbox_events "
                        "(topic, workspace_id, project_id, object_id, payload) "
                        "VALUES ('issue.created', :ws_id, :pid, :oid, '{}'::jsonb) RETURNING seq"
                    ),
                    {"oid": issue_id, "pid": proj_id, "ws_id": ws_id},
                )
            ).scalar_one()
        )
        seq1 = int(
            (
                await session.execute(
                    text(
                        "INSERT INTO outbox_events "
                        "(topic, workspace_id, project_id, object_id, payload) "
                        "VALUES ('issue.updated', :ws_id, :pid, :oid, "
                        '\'{"title":"Replay OK"}\'::jsonb) RETURNING seq'
                    ),
                    {"oid": issue_id, "pid": proj_id, "ws_id": ws_id},
                )
            ).scalar_one()
        )
        await session.commit()

    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    app, hub = build_realtime_test_app(factory, session_service)

    async with AsyncSSETestClient(
        app,
        f"/sse?channels=project:{proj_id}",
        headers={
            "Cookie": f"__Host-kb_session={admin_sess.cookie_val}",
            "Last-Event-ID": str(seq0),
        },
    ) as client:
        assert client.status_code == 200
        replayed = await client.read_event()
        assert replayed["id"] == str(seq1)
        assert replayed["event"] == "issue.updated"

        conns = hub.get_user_connections(ws_id, admin_id)
        assert len(conns) == 1
        conn = conns[0]
        assert isinstance(conn, SSEConnection)
        assert conn.closed is False

        await conn.send_heartbeat()
        await conn.send_json({"type": "notice", "ok": True})
        notice = await client.read_event()
        assert notice["event"] == "notice"
        assert json.loads(notice["data"])["ok"] is True

        live_env = _make_envelope(ws_id, 9001, ids=(proj_id, issue_id))
        await conn.send_event(live_env, f"project:{proj_id}")
        live = await client.read_event()
        assert live["id"] == "9001"
        assert live["event"] == "issue.updated"

    assert hub.active_connection_count == 0
    assert hub.get_user_connections(ws_id, admin_id) == []


@pytest.mark.asyncio
async def test_sec_rltime_009_full_queue_revocation_drops_buffer_and_terminates(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2a: Full-queue (1024) revocation discards buffered frames and yields 0 post-revoke."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    proj_id = fixtures["proj_id"]
    issue_id = fixtures["issue_id"]

    # 1. Direct SSEConnection full-queue close invariant
    conn = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=uuid.uuid4(),
    )
    assert not _conn_closed(conn)
    for idx in range(1024):
        await conn.send_event(_make_envelope(ws_id, idx + 1, ids=(proj_id, None)), f"p:{proj_id}")
    assert conn.queue.full() is True
    assert conn.queue.qsize() == 1024

    await conn.close(code=4401, reason="SESSION_REVOKED")
    assert _conn_closed(conn) is True
    assert conn.queue.qsize() == 1
    assert await conn.queue.get() is None

    # Enqueue helpers refuse new frames after close
    await conn.send_json({"type": "leaked"})
    await conn.send_event(_make_envelope(ws_id, 2000), f"p:{proj_id}")
    await conn.send_heartbeat()
    assert conn._enqueue_frame("event: raw\ndata: {}\n\n") is False  # noqa: SLF001
    assert conn.queue.empty() is True

    # 2. End-to-end ASGI SSE stream with full 1024-item queue revoked via handle_security_event
    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    app, hub = build_realtime_test_app(factory, session_service)

    async with AsyncSSETestClient(
        app,
        f"/sse?channels=project:{proj_id}",
        headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
    ) as client:
        assert client.status_code == 200
        await asyncio.sleep(0.05)

        active_conns = hub.get_user_connections(ws_id, admin_id)
        assert len(active_conns) == 1
        sse_conn = active_conns[0]
        assert isinstance(sse_conn, SSEConnection)

        # Drain only the initial `: open` bytes already flushed to client body_queue
        open_chunks: list[bytes] = []
        while not client.body_queue.empty():
            chunk = client.body_queue.get_nowait()
            if chunk is not None:
                open_chunks.append(chunk)
        assert b": open" in b"".join(open_chunks)

        # Fill conn.queue to full capacity (1024) before revocation
        for seq_num in range(1, 1025):
            await sse_conn.send_event(
                _make_envelope(ws_id, seq_num, ids=(proj_id, issue_id)),
                f"project:{proj_id}",
            )
        assert sse_conn.queue.full() is True

        revocation_env = _make_envelope(
            ws_id,
            5000,
            topic="security.session_revoked",
            payload={"session_id": str(admin_sess.session_id)},
        )
        await hub.handle_security_event(revocation_env)
        assert sse_conn.closed is True
        assert hub.active_connection_count == 0

        async with asyncio.timeout(1.5):
            trailing = await client.read_event()
            assert trailing == {}
        assert client.task is not None
        await asyncio.wait_for(client.task, timeout=1.5)
        assert client.task.done()


@pytest.mark.asyncio
async def test_sec_rltime_009_pre_yield_and_mid_replay_revocation(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2b: Revocation before `: open`, before replay, after replay DB, and mid-replay stops."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    proj_id = fixtures["proj_id"]
    issue_id = fixtures["issue_id"]

    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    gen_hub = RealtimeHub(session_factory=factory, session_service=session_service)

    # 1. Pre-yield closed check
    pre_closed_conn = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=admin_sess.session_id,
        closed=True,
    )
    pre_frames = [
        frame async for frame in _sse_event_generator(gen_hub, pre_closed_conn, factory, None)
    ]
    assert pre_frames == []

    # 2. Seed replay rows and verify mid-replay revocation exits before remaining events
    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(admin_ctx) as session:
        base_seq = int(
            (
                await session.execute(
                    text(
                        "INSERT INTO outbox_events "
                        "(topic, workspace_id, project_id, object_id, payload) "
                        "VALUES ('issue.created', :ws_id, :pid, :oid, '{}'::jsonb) RETURNING seq"
                    ),
                    {"oid": issue_id, "pid": proj_id, "ws_id": ws_id},
                )
            ).scalar_one()
        )
        for idx in range(2):
            await session.execute(
                text(
                    "INSERT INTO outbox_events "
                    "(topic, workspace_id, project_id, object_id, payload) "
                    "VALUES ('issue.updated', :ws_id, :pid, :oid, :payload) RETURNING seq"
                ),
                {
                    "oid": issue_id,
                    "payload": json.dumps({"n": idx}),
                    "pid": proj_id,
                    "ws_id": ws_id,
                },
            )
        await session.commit()

    mid_replay_conn = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=admin_sess.session_id,
        subscribed_channels={f"project:{proj_id}"},
    )
    mid_frames: list[str] = []
    async for frame in _sse_event_generator(gen_hub, mid_replay_conn, factory, str(base_seq)):
        mid_frames.append(frame)
        if frame != ": open\n\n":
            await mid_replay_conn.close()
    assert len(mid_frames) == 2
    assert mid_frames[0] == ": open\n\n"

    # 3. Close during `: open\n\n` yield skips replay completely
    open_close_conn = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=admin_sess.session_id,
        subscribed_channels={f"project:{proj_id}"},
    )
    open_close_frames: list[str] = []
    async for frame in _sse_event_generator(gen_hub, open_close_conn, factory, "0"):
        open_close_frames.append(frame)
        await open_close_conn.close()
    assert open_close_frames == [": open\n\n"]

    # 4. Close triggered while awaiting replay_events DB call prevents resync_required leak
    class _RevokingReplayer:
        def __init__(self, target: SSEConnection) -> None:
            self._target = target

        async def replay_events(
            self,
            _session: AsyncSession,
            **_kwargs: object,
        ) -> SimpleNamespace:
            await self._target.close()
            return SimpleNamespace(resync_required=True, latest_event_id="999", events=[])

    post_db_conn = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=admin_sess.session_id,
        subscribed_channels={f"project:{proj_id}"},
    )
    gen_hub._replayer = _RevokingReplayer(post_db_conn)  # type: ignore[assignment]  # noqa: SLF001
    post_db_frames = [
        frame async for frame in _sse_event_generator(gen_hub, post_db_conn, factory, "0")
    ]
    assert post_db_frames == [": open\n\n"]


@pytest.mark.asyncio
async def test_sec_rltime_009_pre_stream_errors_zero_slot_leak(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2c: RuntimeError & CancelledError during resolve_channel never leak hub slots."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    proj_id = fixtures["proj_id"]

    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    app, _ = build_realtime_test_app(factory, session_service)

    class _ExplodingChannelHub(RealtimeHub):
        async def resolve_channel(
            self,
            _session: AsyncSession,
            _workspace_id: uuid.UUID,
            _principal_id: uuid.UUID,
            _channel: str,
        ) -> None:
            msg = "simulated channel DB failure"
            raise RuntimeError(msg)

    exploding_hub = _ExplodingChannelHub(session_factory=factory, session_service=session_service)
    app.state.realtime_hub = exploding_hub
    for _ in range(20):
        fake_req = SimpleNamespace(
            app=app,
            headers={"cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
            query_params={"channels": f"project:{proj_id}"},
        )
        with pytest.raises(RuntimeError, match="simulated channel DB failure"):
            await handle_sse_endpoint(fake_req)  # type: ignore[arg-type]
        assert exploding_hub.active_connection_count == 0

    class _CancellingChannelHub(RealtimeHub):
        async def resolve_channel(
            self,
            _session: AsyncSession,
            _workspace_id: uuid.UUID,
            _principal_id: uuid.UUID,
            _channel: str,
        ) -> None:
            raise asyncio.CancelledError

    cancel_hub = _CancellingChannelHub(session_factory=factory, session_service=session_service)
    app.state.realtime_hub = cancel_hub
    fake_cancel_req = SimpleNamespace(
        app=app,
        headers={"cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
        query_params={"channels": f"project:{proj_id}"},
    )
    with pytest.raises(asyncio.CancelledError):
        await handle_sse_endpoint(fake_cancel_req)  # type: ignore[arg-type]
    assert cancel_hub.active_connection_count == 0


@pytest.mark.asyncio
async def test_sec_rltime_009_pre_iteration_abort_zero_slot_leak(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2d: Pre-iteration aclose, immediate ASGI disconnect, and task cancel release slots."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    proj_id = fixtures["proj_id"]

    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    app, hub = build_realtime_test_app(factory, session_service)

    # 1. Pre-iteration aclose() without ever calling __anext__()
    for _ in range(20):
        req = SimpleNamespace(
            app=app,
            headers={"cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
            query_params={"channels": f"project:{proj_id}"},
        )
        resp = await handle_sse_endpoint(req)  # type: ignore[arg-type]
        assert resp.status_code == 200
        assert isinstance(resp, StreamingResponse)
        assert hub.active_connection_count == 1
        assert isinstance(resp.body_iterator, _SSELifecycleIterator)
        await resp.body_iterator.aclose()
        assert hub.active_connection_count == 0
        with pytest.raises(StopAsyncIteration):
            await resp.body_iterator.__anext__()

    # 2. Pre-iteration ASGI disconnect during http.response.start before generator __anext__
    async def _immediate_disconnect() -> dict[str, Any]:
        return {"type": "http.disconnect"}

    async def _slow_send(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            await asyncio.sleep(0.05)

    for _ in range(20):
        req = SimpleNamespace(
            app=app,
            headers={"cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
            query_params={"channels": f"project:{proj_id}"},
        )
        resp = await handle_sse_endpoint(req)  # type: ignore[arg-type]
        assert hub.active_connection_count == 1
        await resp(
            {"type": "http", "asgi": {"spec_version": "2.3"}}, _immediate_disconnect, _slow_send
        )
        assert hub.active_connection_count == 0

    # 3. External task cancellation during http.response.start before generator __anext__
    req_ext = SimpleNamespace(
        app=app,
        headers={"cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
        query_params={"channels": f"project:{proj_id}"},
    )
    resp_ext = await handle_sse_endpoint(req_ext)  # type: ignore[arg-type]
    assert hub.active_connection_count == 1
    send_started = asyncio.Event()

    async def _never_disconnect() -> dict[str, Any]:
        await asyncio.Future()
        return {"type": "http.disconnect"}

    async def _blocking_send(_message: MutableMapping[str, Any]) -> None:
        send_started.set()
        await asyncio.Future()

    asgi_task = asyncio.create_task(
        resp_ext(
            {"type": "http", "asgi": {"spec_version": "2.3"}}, _never_disconnect, _blocking_send
        )
    )
    await send_started.wait()
    asgi_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await asgi_task
    assert hub.active_connection_count == 0

    # 4. Auto-init hub when app.state.realtime_hub is absent works end-to-end
    delattr(app.state, "realtime_hub")
    async with AsyncSSETestClient(
        app,
        f"/sse?channels=project:{proj_id}",
        headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
    ) as ok_client:
        assert ok_client.status_code == 200
        auto_hub = app.state.realtime_hub
        assert isinstance(auto_hub, RealtimeHub)
        assert auto_hub.active_connection_count == 1
    assert app.state.realtime_hub.active_connection_count == 0
    await app.state.realtime_hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["development", "standalone", "production", "testserver"])
async def test_sec_rltime_009_environment_mode_compatibility_parity(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
    mode: str,
) -> None:
    """Case 3: Full-queue revocation & pre-iteration cleanup behave identically across all modes."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    proj_id = fixtures["proj_id"]

    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    app, hub = _build_mode_app(factory, session_service, mode)
    host_header = "testserver" if mode == "testserver" else "kanban.example"

    try:
        async with AsyncSSETestClient(
            app,
            f"/sse?channels=project:{proj_id}",
            headers={
                "Cookie": f"__Host-kb_session={admin_sess.cookie_val}",
                "Host": host_header,
            },
        ) as client:
            assert client.status_code == 200
            await asyncio.sleep(0.03)
            conns = hub.get_user_connections(ws_id, admin_id)
            assert len(conns) == 1
            sse_conn = conns[0]
            assert isinstance(sse_conn, SSEConnection)

            while not client.body_queue.empty():
                client.body_queue.get_nowait()

            for idx in range(1024):
                await sse_conn.send_json({"type": "event", "idx": idx})
            assert sse_conn.queue.full() is True

            await hub.handle_security_event(
                _make_envelope(
                    ws_id,
                    8000,
                    topic="security.principal_deactivated",
                    payload={"principal_id": str(admin_id)},
                )
            )
            assert sse_conn.closed is True
            assert hub.active_connection_count == 0
            assert await asyncio.wait_for(client.read_event(), timeout=1.5) == {}
    finally:
        await hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
async def test_sec_rltime_009_queue_1024_and_16_slot_concurrency_boundaries(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 4: Exact 1024 queue cap, 16-connection cap, and concurrent full-queue revocations."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    proj_id = fixtures["proj_id"]

    # 1. Exact 1024 queue capacity boundary & idempotent double close
    boundary_conn = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=uuid.uuid4(),
    )
    for idx in range(1024):
        assert boundary_conn._enqueue_frame(f"data: {idx}\n\n") is True  # noqa: SLF001
    assert boundary_conn._enqueue_frame("data: 1025\n\n") is False  # noqa: SLF001
    assert boundary_conn.queue.qsize() == 1024

    await boundary_conn.close()
    assert boundary_conn.closed is True
    assert boundary_conn.queue.qsize() == 1
    await boundary_conn.close()
    assert boundary_conn.queue.qsize() == 1
    assert await boundary_conn.queue.get() is None

    # 2. Exact 16 concurrent SSE connections with full 1024 queues revoked concurrently
    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    app, hub = build_realtime_test_app(factory, session_service)
    clients: list[AsyncSSETestClient] = []
    try:
        for _ in range(MAX_CONNECTIONS_PER_PRINCIPAL):
            client = AsyncSSETestClient(
                app,
                f"/sse?channels=project:{proj_id}",
                headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
            )
            await client.connect()
            assert client.status_code == 200
            clients.append(client)

        assert hub.active_connection_count == MAX_CONNECTIONS_PER_PRINCIPAL

        # 17th connection must still receive HTTP 429 CONNECTION_LIMIT_EXCEEDED
        async with AsyncSSETestClient(
            app,
            f"/sse?channels=project:{proj_id}",
            headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
        ) as capped_client:
            assert capped_client.status_code == 429
            err_body = await capped_client.read_json_body()
            assert err_body["code"] == "CONNECTION_LIMIT_EXCEEDED"

        await asyncio.sleep(0.05)
        active_conns = hub.get_user_connections(ws_id, admin_id)
        assert len(active_conns) == MAX_CONNECTIONS_PER_PRINCIPAL

        for client in clients:
            while not client.body_queue.empty():
                client.body_queue.get_nowait()

        for conn in active_conns:
            assert isinstance(conn, SSEConnection)
            for idx in range(1024):
                await conn.send_json({"type": "burst", "idx": idx})
            assert conn.queue.full() is True

        await hub.handle_security_event(
            _make_envelope(
                ws_id,
                9999,
                topic="security.session_revoked",
                payload={"session_id": str(admin_sess.session_id)},
            )
        )
        assert hub.active_connection_count == 0

        async with asyncio.timeout(3.0):
            results = await asyncio.gather(*(c.read_event() for c in clients))
        assert all(res == {} for res in results)
    finally:
        for client in clients:
            await client.close()

    async with AsyncSSETestClient(
        app,
        f"/sse?channels=project:{proj_id}",
        headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
    ) as fresh_client:
        assert fresh_client.status_code == 200
        assert hub.active_connection_count == 1
    assert hub.active_connection_count == 0
