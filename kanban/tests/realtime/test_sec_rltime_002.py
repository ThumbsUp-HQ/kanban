# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-807 (SEC-RLTIME-002).

Covers:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (N+1 SQL amplification in authorize_event_recipients &
   OutboxReplayer, replaying only newly subscribed channels, and per-connection WS
   subscribe/replay/frame rate limiting)
3. Environment & Mode Compatibility Parity (standalone, production, SSE & WS, OBO/cap GUCs)
4. Resource, Concurrency & Boundary Limits (sliding-window limiter boundaries,
   64-channel batch resolution, and fail-closed inputs)
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import event, text
from starlette.websockets import WebSocketDisconnect

from database.outbox.broker import OutboxEnvelope
from database.session import RLSContext, RLSSessionFactory
from kanban.api.ws import (
    MAX_WS_FRAMES_PER_WINDOW,
    MAX_WS_RATE_LIMIT_STRIKES,
    MAX_WS_REPLAY_PER_WINDOW,
    MAX_WS_SUBSCRIBE_PER_WINDOW,
    _SlidingWindowRateLimiter,
)
from kanban.app import create_app
from kanban.realtime.hub import (
    WS_CLOSE_CONNECTION_LIMIT,
    RealtimeHub,
    WebSocketConnection,
)
from kanban.realtime.replay import OutboxReplayer
from kanban.realtime.rls_filter import (
    authorize_event_recipients,
    authorize_principal_objects,
)
from kanban.security.permissions import Capability
from kanban.settings import Settings
from kanban.tests.realtime.conftest import (
    AsyncSSETestClient,
    AsyncWebSocketTestClient,
    create_auth_session,
    create_realtime_test_fixtures,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.auth.sessions.service import SessionService


class RecordingSocket:
    """Minimal in-memory WebSocket stub capturing sent text frames."""

    def __init__(self) -> None:
        """Initialize frame log."""
        self.sent_texts: list[str] = []
        self.closed_code: int | None = None
        self.closed_reason: str | None = None
        self.is_closed = False

    async def send_text(self, data: str) -> None:
        """Append serialized JSON text frame."""
        self.sent_texts.append(data)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        """Record closure state."""
        del code, reason  # pragma: no cover


@contextmanager
def _count_sql_statements(engine: AsyncEngine) -> Iterator[list[str]]:
    """Count SQL statements executed on the underlying SQLAlchemy sync engine."""
    executed: list[str] = []

    def _on_before_cursor_execute(
        _conn: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        executed.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _on_before_cursor_execute)
    try:
        yield executed
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_before_cursor_execute)


def _build_ws_app(
    factory: RLSSessionFactory,
    service: SessionService,
    *,
    mode: str = "production",
) -> tuple[Any, RealtimeHub]:
    """Create FastAPI test app configured for WS integration tests."""
    settings = Settings(
        deployment_mode=mode,  # type: ignore[arg-type]
        public_base_url="https://kanban.example",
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
async def test_sec_rltime_002_authorized_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 1: Batched authorization and WS subscribe+replay preserve happy-path contracts."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    other_id = fixtures["other_id"]
    proj_id = fixtures["proj_id"]
    issue_id = fixtures["issue_id"]

    # 1. Batched authorize_event_recipients from broker session (principal_id=uuid(0))
    broker_ctx = RLSContext(
        principal_id=uuid.UUID(int=0),
        workspace_id=ws_id,
        token_scopes=("realtime",),
        aal_level=1,
    )
    async with factory.session(broker_ctx) as session:
        env = OutboxEnvelope(
            id=uuid.uuid4(),
            seq=1,
            workspace_id=ws_id,
            project_id=proj_id,
            object_id=issue_id,
            topic="issue.updated",
            payload={"key": "KAN-1"},
            created_at=datetime.now(UTC),
        )
        authorized = await authorize_event_recipients(session, env, [admin_id, maya_id, other_id])
        assert authorized == {admin_id, maya_id, other_id}

    # 2. Insert anchor event + target outbox event and verify legitimate WS subscribe + replay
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
                        '\'{"issue_key":"KAN-1"}\'::jsonb) RETURNING seq'
                    ),
                    {"oid": issue_id, "pid": proj_id, "ws_id": ws_id},
                )
            ).scalar_one()
        )
        await session.commit()

    app, _ = _build_ws_app(factory, session_service)
    maya_sess = await create_auth_session(
        factory, session_service, principal_id=maya_id, workspace_id=ws_id
    )
    async with AsyncWebSocketTestClient(
        app,
        headers={
            "Cookie": f"__Host-kb_session={maya_sess.cookie_val}",
            "Origin": "https://kanban.example",
        },
    ) as ws:
        await ws.send_text(
            json.dumps(
                {
                    "op": "subscribe",
                    "req_id": "sub-happy",
                    "channels": ["project:KAN", "issue:KAN-1", "notifications:self"],
                    "last_event_id": str(seq0),
                }
            )
        )
        ack = await ws.receive_json()
        assert ack["type"] == "subscribe_ack"
        assert ack["channels"] == ["project:KAN", "issue:KAN-1", "notifications:self"]

        replayed = await ws.receive_json()
        assert replayed["type"] == "event"
        assert replayed["event_id"] == str(seq1)


@pytest.mark.asyncio
async def test_sec_rltime_002_batched_queries_eliminate_n_plus_1_amplification(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2a: 32 recipients and 64-channel subscribe+replay execute O(1) SQL queries."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    other_id = fixtures["other_id"]
    proj_id = fixtures["proj_id"]
    issue_id = fixtures["issue_id"]

    # Provision 30 additional users (including 1 disabled) and 20 issues + anchor + 40 outbox rows
    extra_users = [uuid.uuid4() for _ in range(30)]
    disabled_id = extra_users[-1]
    extra_issues = [uuid.uuid4() for _ in range(20)]

    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(admin_ctx) as session:
        anchor_seq = int(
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
        for idx, iid in enumerate(extra_issues):
            await session.execute(
                text(
                    "SELECT register_object("
                    "'issue'::object_kind, :ws_id, :pid, :ckey, :title, :aid, :iid"
                    ")"
                ),
                {
                    "aid": admin_id,
                    "ckey": f"KAN-{idx + 100}",
                    "iid": iid,
                    "pid": proj_id,
                    "title": f"Extra Issue {idx}",
                    "ws_id": ws_id,
                },
            )
            for rep in range(2):
                await session.execute(
                    text(
                        "INSERT INTO outbox_events "
                        "(topic, workspace_id, project_id, object_id, payload) "
                        "VALUES ('issue.updated', :ws_id, :pid, :oid, CAST(:pl AS jsonb))"
                    ),
                    {
                        "oid": iid,
                        "pid": proj_id,
                        "pl": json.dumps({"rep": rep}),
                        "ws_id": ws_id,
                    },
                )

        # Provision 30 additional principals + ERA rows after register_object triggers run
        for idx, uid in enumerate(extra_users):
            status = "DISABLED" if uid == disabled_id else "ACTIVE"
            await session.execute(
                text(
                    "INSERT INTO principals "
                    "(id, principal_type, workspace_id, display_name, status) "
                    "VALUES (:id, 'USER', :ws_id, :name, :status)"
                ),
                {"id": uid, "name": f"User {idx}", "status": status, "ws_id": ws_id},
            )
            await session.execute(
                text(
                    "INSERT INTO effective_resource_access "
                    "(object_id, principal_id, workspace_id, allow_mask, deny_mask) "
                    "VALUES (:oid, :pid, :ws_id, 1, 0)"
                ),
                {"oid": issue_id, "pid": uid, "ws_id": ws_id},
            )
        await session.commit()

    # 1. Verify authorize_event_recipients across 33 principals runs O(1) <= 4 SQL statements
    broker_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=ws_id, aal_level=1)
    async with factory.session(broker_ctx) as session:
        env = OutboxEnvelope(
            id=uuid.uuid4(),
            seq=10,
            workspace_id=ws_id,
            project_id=proj_id,
            object_id=issue_id,
            topic="issue.updated",
            payload={},
            created_at=datetime.now(UTC),
        )
        candidates = [admin_id, maya_id, other_id, *extra_users]
        with _count_sql_statements(pg_worker_db) as stmts:
            authorized = await authorize_event_recipients(session, env, candidates)

        assert len(stmts) <= 4, f"Expected O(1) SQL queries, saw {len(stmts)}"
        assert disabled_id not in authorized
        assert admin_id in authorized
        assert len(authorized) == 32

    # 2. Verify 64-channel subscribe + 40-event replay executes <= 10 SQL queries (not >200)
    hub = RealtimeHub(session_factory=factory)
    channels_64 = [f"issue:{iid}" for iid in extra_issues] + [
        f"issue:{uuid.uuid4()}" for _ in range(44)
    ]
    sock = RecordingSocket()
    conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=sock,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=uuid.uuid4(),
    )
    async with factory.session(admin_ctx) as session:
        with _count_sql_statements(pg_worker_db) as sub_stmts:
            await hub.handle_subscribe(
                session,
                conn,
                req_id="sub-64",
                channels=channels_64,
                last_event_id=str(anchor_seq),
            )

    assert len(sub_stmts) <= 10, f"Expected <=10 SQL queries for 64ch+replay, saw {len(sub_stmts)}"
    frames = [json.loads(raw) for raw in sock.sent_texts]
    ack = next(f for f in frames if f["type"] == "subscribe_ack")
    assert len(ack["channels"]) == 20
    assert len([f for f in frames if f["type"] == "subscribe_error"]) == 44
    replayed_events = [f for f in frames if f["type"] == "event"]
    assert len(replayed_events) == 40


@pytest.mark.asyncio
async def test_sec_rltime_002_replay_only_newly_subscribed_channels(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2b: Subsequent subscribe with last_event_id replays only newly added channels."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    proj_id = fixtures["proj_id"]
    issue_id = fixtures["issue_id"]
    doc_id = uuid.uuid4()

    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(admin_ctx) as session:
        await session.execute(
            text(
                "SELECT register_object("
                "'doc'::object_kind, :ws_id, :pid, :ckey, 'Design Doc', :aid, :did"
                ")"
            ),
            {
                "aid": admin_id,
                "ckey": f"doc-{doc_id.hex[:8]}",
                "did": doc_id,
                "pid": proj_id,
                "ws_id": ws_id,
            },
        )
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
        await session.execute(
            text(
                "INSERT INTO outbox_events (topic, workspace_id, project_id, object_id, payload) "
                "VALUES ('issue.updated', :ws_id, :pid, :oid, '{}'::jsonb)"
            ),
            {"oid": issue_id, "pid": proj_id, "ws_id": ws_id},
        )

        hub = RealtimeHub(session_factory=factory)
        sock = RecordingSocket()
        conn = WebSocketConnection(
            id=uuid.uuid4(),
            websocket=sock,  # type: ignore[arg-type]
            workspace_id=ws_id,
            principal_id=admin_id,
            session_id=uuid.uuid4(),
        )

        # 1. Subscribe to issue:KAN-1 (receives 1 ack + 1 replayed event)
        await hub.handle_subscribe(
            session, conn, req_id="s1", channels=[f"issue:{issue_id}"], last_event_id=str(seq0)
        )
        assert len([m for m in sock.sent_texts if json.loads(m)["type"] == "event"]) == 1

        # 2. Subscribe to doc:<doc_id> (0 events on doc) with last_event_id=seq0:
        #    issue:<issue_id> MUST NOT be re-replayed!
        sock.sent_texts.clear()
        await hub.handle_subscribe(
            session, conn, req_id="s2", channels=[f"doc:{doc_id}"], last_event_id=str(seq0)
        )
        assert [json.loads(m)["type"] for m in sock.sent_texts] == ["subscribe_ack"]

        # 3. Re-subscribing to already-subscribed issue:<issue_id> triggers 0 replay queries
        sock.sent_texts.clear()
        with _count_sql_statements(pg_worker_db) as stmts:
            await hub.handle_subscribe(
                session, conn, req_id="s3", channels=[f"issue:{issue_id}"], last_event_id=str(seq0)
            )
        assert [json.loads(m)["type"] for m in sock.sent_texts] == ["subscribe_ack"]
        assert not any("outbox" in s.lower() for s in stmts)


@pytest.mark.asyncio
async def test_sec_rltime_002_ws_subscribe_replay_and_frame_rate_limits(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2c: Per-connection WS rate limits reject floods fail-closed before DB queries."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]

    app, _ = _build_ws_app(factory, session_service)
    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )

    # 1. Replay rate limit: > MAX_WS_REPLAY_PER_WINDOW triggers RATE_LIMIT_EXCEEDED with 0 DB SQL
    async with AsyncWebSocketTestClient(
        app,
        headers={
            "Cookie": f"__Host-kb_session={admin_sess.cookie_val}",
            "Origin": "https://kanban.example",
        },
    ) as ws:
        for idx in range(MAX_WS_REPLAY_PER_WINDOW):
            await ws.send_text(
                json.dumps(
                    {
                        "op": "subscribe",
                        "req_id": f"rep-{idx}",
                        "channels": [f"workspace:{ws_id}"],
                        "last_event_id": "0",
                    }
                )
            )
            ack = await ws.receive_json()
            assert ack["type"] == "subscribe_ack"

        with _count_sql_statements(pg_worker_db) as throttled_stmts:
            for strike in range(MAX_WS_RATE_LIMIT_STRIKES - 1):
                await ws.send_text(
                    json.dumps(
                        {
                            "op": "subscribe",
                            "req_id": f"rep-over-{strike}",
                            "channels": [f"workspace:{ws_id}"],
                            "last_event_id": "0",
                        }
                    )
                )
                err = await ws.receive_json()
                assert err["type"] == "error"
                assert err["code"] == "RATE_LIMIT_EXCEEDED"
                assert err["req_id"] == f"rep-over-{strike}"
        assert throttled_stmts == []

        # Final strike closes abusive connection with 4429 RATE_LIMIT_EXCEEDED
        await ws.send_text(
            json.dumps(
                {
                    "op": "subscribe",
                    "req_id": "rep-final-strike",
                    "channels": [f"workspace:{ws_id}"],
                    "last_event_id": "0",
                }
            )
        )
        with pytest.raises(WebSocketDisconnect) as exc_info:
            await ws.receive_json()
        assert exc_info.value.code == WS_CLOSE_CONNECTION_LIMIT

    # 2. Subscribe (no replay) rate limit + global frame flood closure
    async with AsyncWebSocketTestClient(
        app,
        headers={
            "Cookie": f"__Host-kb_session={admin_sess.cookie_val}",
            "Origin": "https://kanban.example",
        },
    ) as ws2:
        for idx in range(MAX_WS_SUBSCRIBE_PER_WINDOW):
            await ws2.send_text(
                json.dumps(
                    {
                        "op": "subscribe",
                        "req_id": f"sub-{idx}",
                        "channels": [f"workspace:{ws_id}"],
                    }
                )
            )
            ack = await ws2.receive_json()
            assert ack["type"] == "subscribe_ack"

        await ws2.send_text(
            json.dumps(
                {
                    "op": "subscribe",
                    "req_id": "sub-over",
                    "channels": [f"workspace:{ws_id}"],
                }
            )
        )
        sub_err = await ws2.receive_json()
        assert sub_err["code"] == "RATE_LIMIT_EXCEEDED"

        # Flood remaining frame budget with pong frames -> closes with 4429
        for _ in range(MAX_WS_FRAMES_PER_WINDOW):
            await ws2.send_text(json.dumps({"op": "pong"}))
        with pytest.raises(WebSocketDisconnect) as flood_exc:
            await ws2.receive_json()
        assert flood_exc.value.code == WS_CLOSE_CONNECTION_LIMIT


@pytest.mark.asyncio
async def test_sec_rltime_002_mode_parity_sse_and_credential_gucs(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 3: Standalone WS mode, SSE batched replay, and OBO/cap GUCs retain parity."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    proj_id = fixtures["proj_id"]
    issue_id = fixtures["issue_id"]

    # 1. Standalone WS mode parity
    app_standalone, _ = _build_ws_app(factory, session_service, mode="standalone")
    maya_sess = await create_auth_session(
        factory, session_service, principal_id=maya_id, workspace_id=ws_id
    )
    async with AsyncWebSocketTestClient(
        app_standalone,
        headers={
            "Cookie": f"__Host-kb_session={maya_sess.cookie_val}",
            "Origin": "http://localhost:5173",
        },
    ) as ws:
        await ws.send_text(
            json.dumps(
                {
                    "op": "subscribe",
                    "req_id": "std-1",
                    "channels": ["project:KAN", "workspace:stickies"],
                }
            )
        )
        ack = await ws.receive_json()
        assert ack["type"] == "subscribe_ack"
        assert ack["channels"] == ["project:KAN", "workspace:stickies"]

    # 2. SSE batched OutboxReplayer parity with VIEW allow & DENY filtering
    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    denied_issue = uuid.uuid4()
    async with factory.session(admin_ctx) as session:
        await session.execute(
            text(
                "SELECT register_object("
                "'issue'::object_kind, :ws_id, :pid, 'KAN-99', 'Secret', :aid, :iid"
                ")"
            ),
            {"aid": admin_id, "iid": denied_issue, "pid": proj_id, "ws_id": ws_id},
        )
        await session.execute(
            text(
                "INSERT INTO effective_resource_access "
                "(object_id, principal_id, workspace_id, allow_mask, deny_mask) "
                "VALUES (:oid, :pid, :ws_id, 0, :deny) "
                "ON CONFLICT (object_id, principal_id) DO UPDATE SET deny_mask = :deny"
            ),
            {"deny": Capability.VIEW.value, "oid": denied_issue, "pid": maya_id, "ws_id": ws_id},
        )
        s0 = int(
            (
                await session.execute(
                    text(
                        "INSERT INTO outbox_events "
                        "(topic, workspace_id, project_id, object_id, payload) "
                        "VALUES ('issue.updated', :ws_id, :pid, :oid, '{}'::jsonb) RETURNING seq"
                    ),
                    {"oid": issue_id, "pid": proj_id, "ws_id": ws_id},
                )
            ).scalar_one()
        )
        await session.execute(
            text(
                "INSERT INTO outbox_events (topic, workspace_id, project_id, object_id, payload) "
                "VALUES ('issue.updated', :ws_id, :pid, :oid, '{}'::jsonb)"
            ),
            {"oid": denied_issue, "pid": proj_id, "ws_id": ws_id},
        )
        s2 = int(
            (
                await session.execute(
                    text(
                        "INSERT INTO outbox_events "
                        "(topic, workspace_id, project_id, object_id, payload) "
                        "VALUES ('issue.updated', :ws_id, :pid, :oid, '{}'::jsonb) RETURNING seq"
                    ),
                    {"oid": issue_id, "pid": proj_id, "ws_id": ws_id},
                )
            ).scalar_one()
        )
        await session.commit()

    async with AsyncSSETestClient(
        app_standalone,
        path=f"/sse?channels=project:{proj_id}&last_event_id={s0}",
        headers={"Cookie": f"__Host-kb_session={maya_sess.cookie_val}"},
    ) as sse:
        assert sse.status_code == 200
        ev = await sse.read_event()
        assert int(ev["id"]) == s2

    # 3. Credential capability mask GUC=0 denies recipient in authorize_event_recipients
    cap0_ctx = RLSContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        credential_capability_mask=0,
        aal_level=1,
    )
    async with factory.session(cap0_ctx) as session:
        env = OutboxEnvelope(
            id=uuid.uuid4(),
            seq=99,
            workspace_id=ws_id,
            project_id=proj_id,
            object_id=issue_id,
            topic="issue.updated",
            payload={},
            created_at=datetime.now(UTC),
        )
        assert await authorize_event_recipients(session, env, [admin_id]) == set()


@pytest.mark.asyncio
async def test_sec_rltime_002_boundaries_batch_keys_and_fail_closed_edges(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 4: Limiter bounds, batch slug/key resolution, and fail-closed edge paths."""
    # 1. _SlidingWindowRateLimiter validation & window rollover
    with pytest.raises(ValueError, match="max_events"):
        _SlidingWindowRateLimiter(0, 1.0)
    with pytest.raises(ValueError, match="window_seconds"):
        _SlidingWindowRateLimiter(1, 0.0)

    limiter = _SlidingWindowRateLimiter(2, 10.0)
    assert limiter.allow(now=100.0) is True
    assert limiter.allow(now=105.0) is True
    assert limiter.allow(now=109.0) is False
    assert limiter.allow(now=110.1) is True

    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    issue_id = fixtures["issue_id"]

    # 2. authorize_principal_objects empty & fail-closed nonexistent workspace lookup
    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(admin_ctx) as session:
        with _count_sql_statements(pg_worker_db) as zero_stmts:
            assert (
                await authorize_principal_objects(
                    session, workspace_id=ws_id, principal_id=admin_id, object_ids=[]
                )
                == set()
            )
        assert zero_stmts == []

        # Nonexistent object with workspace_id=None fails closed
        missing_env = OutboxEnvelope(
            id=uuid.uuid4(),
            seq=1,
            workspace_id=ws_id,
            project_id=None,
            object_id=uuid.uuid4(),
            topic="issue.updated",
            payload={},
            created_at=datetime.now(UTC),
        )
        object.__setattr__(missing_env, "workspace_id", None)
        assert await authorize_event_recipients(session, missing_env, [admin_id]) == set()

        # Disabled-only candidates fail closed when session principal is uuid(0)
        inactive_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
                "VALUES (:id, 'USER', :ws_id, 'Inactive', 'DISABLED')"
            ),
            {"id": inactive_id, "ws_id": ws_id},
        )
        await session.commit()

    broker_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=ws_id, aal_level=1)
    async with factory.session(broker_ctx) as session:
        env = OutboxEnvelope(
            id=uuid.uuid4(),
            seq=2,
            workspace_id=ws_id,
            project_id=fixtures["proj_id"],
            object_id=issue_id,
            topic="issue.updated",
            payload={},
            created_at=datetime.now(UTC),
        )
        assert await authorize_event_recipients(session, env, [inactive_id]) == set()

    # 3. Batch channel resolution covers workspace slug, project/issue keys, invalid formats
    hub = RealtimeHub(session_factory=factory)
    sock = RecordingSocket()
    conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=sock,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=maya_id,
        session_id=uuid.uuid4(),
    )
    async with factory.session(admin_ctx) as session:
        ws_slug = await session.scalar(
            text("SELECT slug FROM workspaces WHERE id = :ws_id"),
            {"ws_id": ws_id},
        )
        await hub.handle_subscribe(
            session,
            conn,
            req_id="batch-mix",
            channels=[
                f"workspace:{ws_slug}",
                f"workspace:{ws_id}",
                f"workspace:{uuid.uuid4()}",
                "project:KAN",
                "project:NOPE",
                "issue:KAN-1",
                "issue:KAN-9999",
                "issue:Issue 1",
                "doc:not-a-uuid",
                "badformat",
                "unknown:123",
                f"user:{maya_id}",
                f"user:{admin_id}",
            ],
        )

    ack_msg = next(
        json.loads(m) for m in sock.sent_texts if json.loads(m)["type"] == "subscribe_ack"
    )
    assert set(ack_msg["channels"]) == {
        f"workspace:{ws_slug}",
        f"workspace:{ws_id}",
        "project:KAN",
        "issue:KAN-1",
        "issue:Issue 1",
        f"user:{maya_id}",
    }

    # 4. OutboxReplayer constructor defaults check
    replayer = OutboxReplayer()
    assert replayer._max_events == 500  # noqa: SLF001
