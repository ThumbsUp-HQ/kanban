# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security tests for SEC-RLTIME-010 (KAN-753, CWE-672).

Covers:
1. Authorized Happy-Path Non-Regression: key-based alias and canonical UUID subscriptions over
   /ws and /sse deliver live events, preserve wire DTOs (subscribe_ack / unsubscribe_ack /
   event.channel), and deduplicate replay across alias + canonical.
2. Exploit / Bypass Closure (CWE-672):
   - Unsubscribing via key alias OR canonical UUID removes the canonical channel from
     conn.subscribed_channels and purges ALL aliases pointing to it from conn.channel_aliases,
     delivering 0 subsequent events and 0 DB authorization queries.
   - Subscribing via canonical UUID and unsubscribing via key alias resolves the canonical target
     via DB fallback and purges it cleanly.
   - Mid-session access revocation (dispatch_envelope) purges BOTH canonical channel and all
     aliases from conn.channel_aliases so subsequent events match 0 candidates and trigger 0
     authorize_event_recipients DB queries.
   - SSE request with 64 key-based aliases stores <= 64 entries in conn.subscribed_channels (never
     128), and > 64 distinct channels fails closed with HTTP 422 CHANNEL_LIMIT_EXCEEDED.
3. Environment & Mode Compatibility Parity (development, standalone, production, testserver)
   including KAN-752 SSEConnection lifecycle non-regression.
4. Resource, Concurrency & Boundary Limits (64 distinct canonical cap vs duplicate alias+UUID,
   65th channel rejection, concurrent subscribe/unsubscribe/revocation).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

import pytest
from sqlalchemy import event, text

from database.outbox.broker import OutboxEnvelope
from database.session import RLSContext, RLSSessionFactory
from kanban.api.sse import _bind_sse_channels
from kanban.app import create_app
from kanban.realtime.hub import (
    MAX_CHANNELS_PER_CONNECTION,
    RealtimeHub,
    SSEConnection,
    WebSocketConnection,
)
from kanban.realtime.rls_filter import authorize_event_recipients as orig_authorize
from kanban.security.permissions import Capability
from kanban.settings import Settings
from kanban.tests.realtime.conftest import (
    AsyncSSETestClient,
    AsyncWebSocketTestClient,
    build_realtime_test_app,
    create_auth_session,
    create_realtime_test_fixtures,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from collections.abc import Set as AbstractSet

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.auth.sessions.service import SessionService


class _RecordingSocket:
    """In-memory WebSocket double recording outbound text frames."""

    def __init__(self) -> None:
        self.sent_texts: list[str] = []
        self.closed_code: int | None = None
        self.closed_reason: str | None = None
        self.is_closed = False

    async def send_text(self, data: str) -> None:
        self.sent_texts.append(data)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.is_closed = True
        self.closed_code = code
        self.closed_reason = reason


@contextmanager
def _count_sql_statements(engine: AsyncEngine) -> Iterator[list[str]]:
    """Capture SQL statements executed against the async engine's sync_engine."""
    executed: list[str] = []

    def _before_cursor_execute(
        _conn: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        executed.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _before_cursor_execute)
    try:
        yield executed
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before_cursor_execute)


def _make_issue_envelope(
    ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID],
    seq: int,
    *,
    issue_key: str = "KAN-1",
    project_key: str = "KAN",
    topic: str = "issue.updated",
) -> OutboxEnvelope:
    """Build deterministic issue OutboxEnvelope with key metadata."""
    ws_id, proj_id, issue_id = ids
    return OutboxEnvelope(
        id=uuid.uuid4(),
        seq=seq,
        workspace_id=ws_id,
        project_id=proj_id,
        object_id=issue_id,
        topic=topic,
        payload={"issue_key": issue_key, "project_key": project_key, "seq": seq},
        created_at=datetime.now(UTC),
    )


async def _seed_bulk_issues(
    session: AsyncSession,
    *,
    ws_id: uuid.UUID,
    proj_id: uuid.UUID,
    admin_id: uuid.UUID,
    count: int,
) -> list[tuple[str, uuid.UUID]]:
    """Provision `count` additional issues (KAN-2..KAN-(count+1)) and return (key, uuid) pairs."""
    state_id = (
        await session.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :pid AND is_default"),
            {"pid": proj_id},
        )
    ).scalar_one()
    priority_id = (
        await session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :pid AND is_default"),
            {"pid": proj_id},
        )
    ).scalar_one()

    created: list[tuple[str, uuid.UUID]] = []
    for _ in range(count):
        iid = uuid.uuid4()
        seq_id = int(
            (
                await session.execute(
                    text("SELECT allocate_issue_sequence(:pid)"),
                    {"pid": proj_id},
                )
            ).scalar_one()
        )
        key = f"KAN-{seq_id}"
        await session.execute(
            text(
                "SELECT register_object("
                "'issue'::object_kind, :ws_id, :pid, :key, :title, :aid, :iid"
                ")"
            ),
            {"aid": admin_id, "iid": iid, "key": key, "pid": proj_id, "title": key, "ws_id": ws_id},
        )
        await session.execute(
            text(
                "INSERT INTO issues ("
                "  id, object_type, workspace_id, project_id, sequence_id, summary, "
                "  state_id, priority_id, created_by_id, original_created_by_id, "
                "  ancestry_path, board_rank"
                ") VALUES ("
                "  :iid, 'issue', :ws_id, :pid, :seq, :summary, "
                "  :state_id, :priority_id, :aid, :aid, "
                "  text2ltree(:path_str), '0|hzzzzz:'"
                ")"
            ),
            {
                "aid": admin_id,
                "iid": iid,
                "path_str": str(iid).replace("-", ""),
                "pid": proj_id,
                "priority_id": priority_id,
                "seq": seq_id,
                "state_id": state_id,
                "summary": key,
                "ws_id": ws_id,
            },
        )
        created.append((key, iid))
    await session.commit()
    return created


async def _seed_replay_anchors(
    factory: RLSSessionFactory,
    admin_ctx: RLSContext,
    ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID],
    admin_id: uuid.UUID,
) -> tuple[int, int]:
    """Insert an anchor issue event and a notification event for replay verification."""
    ws_id, proj_id, issue_id = ids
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
        seq_notif = int(
            (
                await session.execute(
                    text(
                        "INSERT INTO outbox_events "
                        "(topic, workspace_id, project_id, object_id, payload) "
                        "VALUES ('notification.created', :ws_id, :pid, :oid, "
                        "CAST(:payload AS jsonb)) RETURNING seq"
                    ),
                    {
                        "oid": issue_id,
                        "payload": json.dumps({"recipient_principal_id": str(admin_id)}),
                        "pid": proj_id,
                        "ws_id": ws_id,
                    },
                )
            ).scalar_one()
        )
        await session.commit()
    return seq0, seq_notif


async def _assert_zero_sql_dispatch(
    engine: AsyncEngine,
    factory: RLSSessionFactory,
    hub: RealtimeHub,
    admin_ctx: RLSContext,
    env: OutboxEnvelope,
) -> None:
    """Assert dispatch_envelope executes zero SQL queries when no candidates match."""
    async with factory.session(admin_ctx) as session:
        with _count_sql_statements(engine) as stmts:
            await hub.dispatch_envelope(session, env)
    assert stmts == []


def _build_mode_app(
    factory: RLSSessionFactory,
    service: SessionService,
    mode: str,
) -> tuple[Any, RealtimeHub]:
    """Create FastAPI app configured for the target environment profile."""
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
async def test_sec_rltime_010_authorized_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 1: Key-alias & canonical WS/SSE subscriptions preserve wire contracts & replay."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id, admin_id, maya_id = fixtures["ws_id"], fixtures["admin_id"], fixtures["maya_id"]
    proj_id, issue_id = fixtures["proj_id"], fixtures["issue_id"]
    ids = (ws_id, proj_id, issue_id)
    ws_slug = f"rt-{ws_id.hex[:8]}"

    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    seq0, seq_notif = await _seed_replay_anchors(factory, admin_ctx, ids, admin_id)

    app, hub = build_realtime_test_app(factory, session_service)
    maya_sess = await create_auth_session(
        factory, session_service, principal_id=maya_id, workspace_id=ws_id
    )
    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )

    # 1. WebSocket subscribe via key aliases + canonical deduplication + live event delivery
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
                    "channels": ["issue:KAN-1", "project:KAN"],
                    "op": "subscribe",
                    "req_id": "sub-alias",
                }
            )
        )
        assert await ws.receive_json() == {
            "channels": ["issue:KAN-1", "project:KAN"],
            "req_id": "sub-alias",
            "type": "subscribe_ack",
        }

        ws_conn = hub.get_user_connections(ws_id, maya_id)[0]
        assert isinstance(ws_conn, WebSocketConnection)
        assert ws_conn.subscribed_channels == {f"issue:{issue_id}", f"project:{proj_id}"}
        assert ws_conn.channel_aliases == {
            "issue:KAN-1": f"issue:{issue_id}",
            "project:KAN": f"project:{proj_id}",
        }

        # Re-subscribing canonical issue:<uuid> with last_event_id does NOT trigger duplicate replay
        await ws.send_text(
            json.dumps(
                {
                    "channels": [f"issue:{issue_id}"],
                    "last_event_id": str(seq0),
                    "op": "subscribe",
                    "req_id": "sub-canon",
                }
            )
        )
        assert await ws.receive_json() == {
            "channels": [f"issue:{issue_id}"],
            "req_id": "sub-canon",
            "type": "subscribe_ack",
        }

        async with factory.session(admin_ctx) as session:
            await hub.dispatch_envelope(session, _make_issue_envelope(ids, seq=101))
        live = await ws.receive_json()
        assert live["type"] == "event"
        assert live["channel"] == "issue:KAN-1"
        assert live["event_id"] == "101"

    # 2. SSE subscribe via key alias + workspace slug + notifications:self + Last-Event-ID replay
    async with AsyncSSETestClient(
        app,
        f"/sse?channels=issue:KAN-1,workspace:{ws_slug},notifications:self&last_event_id={seq0}",
        headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
    ) as sse:
        assert sse.status_code == 200
        replayed = await sse.read_event()
        assert replayed["id"] == str(seq_notif)
        assert replayed["event"] == "notification.created"
        assert json.loads(replayed["data"])["channel"] == "notifications:self"

        sse_conn = hub.get_user_connections(ws_id, admin_id)[0]
        assert isinstance(sse_conn, SSEConnection)
        assert sse_conn.subscribed_channels == {
            f"issue:{issue_id}",
            f"workspace:{ws_id}",
            f"user:{admin_id}",
        }
        assert sse_conn.channel_aliases == {
            "issue:KAN-1": f"issue:{issue_id}",
            "notifications:self": f"user:{admin_id}",
            f"workspace:{ws_slug}": f"workspace:{ws_id}",
        }

        async with factory.session(admin_ctx) as session:
            await hub.dispatch_envelope(session, _make_issue_envelope(ids, seq=102))
        live_sse = await sse.read_event()
        assert live_sse["id"] == "102"
        assert json.loads(live_sse["data"])["channel"] == "issue:KAN-1"


@pytest.mark.asyncio
async def test_sec_rltime_010_unsubscribe_evicts_aliases_and_stops_events(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2a: Unsubscribe via alias or canonical UUID evicts canonical + all aliases."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id, admin_id, maya_id = fixtures["ws_id"], fixtures["admin_id"], fixtures["maya_id"]
    proj_id, issue_id = fixtures["proj_id"], fixtures["issue_id"]
    ids = (ws_id, proj_id, issue_id)

    app, hub = build_realtime_test_app(factory, session_service)
    maya_sess = await create_auth_session(
        factory, session_service, principal_id=maya_id, workspace_id=ws_id
    )
    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)

    async with AsyncWebSocketTestClient(
        app,
        headers={
            "Cookie": f"__Host-kb_session={maya_sess.cookie_val}",
            "Origin": "https://kanban.example",
        },
    ) as ws:
        conn = hub.get_user_connections(ws_id, maya_id)[0]
        assert isinstance(conn, WebSocketConnection)

        # A. Subscribe via key alias issue:KAN-1, receive event, unsubscribe via issue:KAN-1
        await ws.send_text(
            json.dumps({"op": "subscribe", "req_id": "s1", "channels": ["issue:KAN-1"]})
        )
        assert (await ws.receive_json())["channels"] == ["issue:KAN-1"]
        async with factory.session(admin_ctx) as session:
            await hub.dispatch_envelope(session, _make_issue_envelope(ids, seq=201))
        assert (await ws.receive_json())["event_id"] == "201"

        await ws.send_text(
            json.dumps({"op": "unsubscribe", "req_id": "u1", "channels": ["issue:KAN-1"]})
        )
        assert await ws.receive_json() == {
            "channels": ["issue:KAN-1"],
            "req_id": "u1",
            "type": "unsubscribe_ack",
        }
        assert conn.subscribed_channels == set()
        assert conn.channel_aliases == {}
        await _assert_zero_sql_dispatch(
            pg_worker_db, factory, hub, admin_ctx, _make_issue_envelope(ids, seq=202)
        )
        with pytest.raises(TimeoutError):
            await ws.receive_json(timeout_seconds=0.15)

        # B. Subscribe via issue:KAN-1 + non-canonical 32-hex UUID alias, unsubscribe via canonical
        await ws.send_text(
            json.dumps(
                {
                    "op": "subscribe",
                    "req_id": "s2",
                    "channels": ["issue:KAN-1", f"issue:{issue_id.hex}"],
                }
            )
        )
        assert (await ws.receive_json())["type"] == "subscribe_ack"
        assert conn.channel_aliases == {
            "issue:KAN-1": f"issue:{issue_id}",
            f"issue:{issue_id.hex}": f"issue:{issue_id}",
        }

        await ws.send_text(
            json.dumps(
                {
                    "op": "unsubscribe",
                    "req_id": "u2",
                    "channels": [f"issue:{issue_id}", "issue:KAN-1"],
                }
            )
        )
        assert await ws.receive_json() == {
            "channels": [f"issue:{issue_id}"],
            "req_id": "u2",
            "type": "unsubscribe_ack",
        }
        assert conn.subscribed_channels == set()
        assert conn.channel_aliases == {}
        await _assert_zero_sql_dispatch(
            pg_worker_db, factory, hub, admin_ctx, _make_issue_envelope(ids, seq=203)
        )

        # C. Subscribe via canonical UUID, unsubscribe via key alias issue:KAN-1 (DB fallback)
        await ws.send_text(
            json.dumps(
                {
                    "op": "subscribe",
                    "req_id": "s3",
                    "channels": [f"issue:{issue_id}", f"project:{proj_id}"],
                }
            )
        )
        assert (await ws.receive_json())["type"] == "subscribe_ack"
        await ws.send_text(
            json.dumps(
                {
                    "op": "unsubscribe",
                    "req_id": "u3",
                    "channels": [
                        "issue:KAN-1",
                        f"project:{proj_id.hex}",
                        f"workspace:{uuid.uuid4()}",
                        f"user:{uuid.uuid4()}",
                        "workspace:stickies",
                        "malformed",
                    ],
                }
            )
        )
        assert await ws.receive_json() == {
            "channels": ["issue:KAN-1", f"project:{proj_id.hex}"],
            "req_id": "u3",
            "type": "unsubscribe_ack",
        }
        assert conn.subscribed_channels == set()
        assert conn.channel_aliases == {}
        with pytest.raises(TimeoutError):
            await ws.receive_json(timeout_seconds=0.15)


@pytest.mark.asyncio
async def test_sec_rltime_010_mid_session_revocation_purges_aliases_zero_db_rechecks(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2b: Mid-session revocation purges canonical + aliases; future events do 0 DB checks."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id, admin_id, maya_id = fixtures["ws_id"], fixtures["admin_id"], fixtures["maya_id"]
    proj_id, issue_id = fixtures["proj_id"], fixtures["issue_id"]
    ids = (ws_id, proj_id, issue_id)

    app, hub = build_realtime_test_app(factory, session_service)
    maya_sess = await create_auth_session(
        factory, session_service, principal_id=maya_id, workspace_id=ws_id
    )
    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)

    auth_calls = 0

    async def _spied_authorize(
        session: AsyncSession,
        event_obj: object,
        candidate_principals: Sequence[uuid.UUID] | AbstractSet[uuid.UUID],
    ) -> set[uuid.UUID]:
        nonlocal auth_calls
        auth_calls += 1
        return await orig_authorize(session, event_obj, candidate_principals)

    monkeypatch.setattr("kanban.realtime.hub.authorize_event_recipients", _spied_authorize)

    async with (
        AsyncWebSocketTestClient(
            app,
            headers={
                "Cookie": f"__Host-kb_session={maya_sess.cookie_val}",
                "Origin": "https://kanban.example",
            },
        ) as ws,
        AsyncSSETestClient(
            app,
            "/sse?channels=issue:KAN-1",
            headers={"Cookie": f"__Host-kb_session={maya_sess.cookie_val}"},
        ) as sse,
    ):
        assert sse.status_code == 200
        await ws.send_text(
            json.dumps({"op": "subscribe", "req_id": "sub-rev", "channels": ["issue:KAN-1"]})
        )
        assert (await ws.receive_json())["channels"] == ["issue:KAN-1"]

        conns = hub.get_user_connections(ws_id, maya_id)
        assert len(conns) == 2

        # 1. Dispatch authorized event -> delivered to both WS and SSE
        async with factory.session(admin_ctx) as session:
            await hub.dispatch_envelope(session, _make_issue_envelope(ids, seq=301))
            assert (await ws.receive_json())["event_id"] == "301"
            assert (await sse.read_event())["id"] == "301"

            # 2. Revoke Maya's VIEW access mid-session
            await session.execute(
                text(
                    "UPDATE effective_resource_access "
                    "SET deny_mask = :deny "
                    "WHERE object_id = :oid AND principal_id = :pid"
                ),
                {"deny": Capability.VIEW.value, "oid": issue_id, "pid": maya_id},
            )

            # 3. First post-revocation event triggers channel.revoked + full alias eviction
            auth_calls = 0
            await hub.dispatch_envelope(session, _make_issue_envelope(ids, seq=302))
            assert auth_calls == 1

        assert await ws.receive_json() == {
            "type": "channel.revoked",
            "channel": f"issue:{issue_id}",
        }
        revoked_sse = await sse.read_event()
        assert revoked_sse["event"] == "channel.revoked"
        assert json.loads(revoked_sse["data"]) == {
            "channel": f"issue:{issue_id}",
            "type": "channel.revoked",
        }
        for conn in conns:
            assert conn.subscribed_channels == set()
            assert conn.channel_aliases == {}  # type: ignore[attr-defined]

        # 4. Second post-revocation event matches 0 candidates -> 0 DB auth queries!
        auth_calls = 0
        await _assert_zero_sql_dispatch(
            pg_worker_db, factory, hub, admin_ctx, _make_issue_envelope(ids, seq=303)
        )
        assert auth_calls == 0
        with pytest.raises(TimeoutError):
            await ws.receive_json(timeout_seconds=0.15)

        # 5. Defensive guard: stale alias without canonical key never matches and cleans up
        ws_conn = next(c for c in conns if isinstance(c, WebSocketConnection))
        ws_conn.channel_aliases["issue:KAN-1"] = f"issue:{issue_id}"
        assert hub._match_channel(ws_conn, ("issue:KAN-1",), f"workspace:{ws_id}") is None  # noqa: SLF001
        await hub.handle_unsubscribe(ws_conn, "u-stale", [f"issue:{issue_id}"])
        assert ws_conn.channel_aliases == {}


@pytest.mark.asyncio
async def test_sec_rltime_010_sse_64_alias_cap_and_422_boundary(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2c: SSE with 64 key aliases stores <= 64 canonical channels; > 64 fails closed 422."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id, admin_id, proj_id = fixtures["ws_id"], fixtures["admin_id"], fixtures["proj_id"]

    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(admin_ctx) as session:
        extra_issues = await _seed_bulk_issues(
            session, ws_id=ws_id, proj_id=proj_id, admin_id=admin_id, count=64
        )

    all_65_keys = ["issue:KAN-1", *(f"issue:{k}" for k, _ in extra_issues)]
    keys_64 = all_65_keys[:MAX_CHANNELS_PER_CONNECTION]
    last_key, last_issue_id = extra_issues[62]

    app, hub = build_realtime_test_app(factory, session_service)
    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )

    # 1. Exact 64 key-based aliases -> 200 OK, len(subscribed_channels) == 64 (not 128)
    async with AsyncSSETestClient(
        app,
        f"/sse?channels={','.join(keys_64)}",
        headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
    ) as sse_64:
        assert sse_64.status_code == 200
        conns = hub.get_user_connections(ws_id, admin_id)
        assert len(conns) == 1
        conn = conns[0]
        assert isinstance(conn, SSEConnection)
        assert len(conn.subscribed_channels) == MAX_CHANNELS_PER_CONNECTION
        assert len(conn.channel_aliases) == MAX_CHANNELS_PER_CONNECTION
        assert all(not ch.startswith("issue:KAN-") for ch in conn.subscribed_channels)

        async with factory.session(admin_ctx) as session:
            env = _make_issue_envelope((ws_id, proj_id, last_issue_id), seq=401, issue_key=last_key)
            await hub.dispatch_envelope(session, env)
        ev = await sse_64.read_event()
        assert ev["id"] == "401"
        assert json.loads(ev["data"])["channel"] == f"issue:{last_key}"

    # 2. > 64 distinct channels -> HTTP 422 CHANNEL_LIMIT_EXCEEDED
    async with AsyncSSETestClient(
        app,
        f"/sse?channels={','.join(all_65_keys)}",
        headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
    ) as sse_65:
        assert sse_65.status_code == 422
        body = await sse_65.read_json_body()
        assert body["code"] == "CHANNEL_LIMIT_EXCEEDED"
        assert body["status"] == 422
        assert hub.active_connection_count == 0

    # 3. Direct _bind_sse_channels boundary guard enforces MAX_CHANNELS_PER_CONNECTION
    direct_conn = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=admin_sess.session_id,
    )
    await hub.register_connection(direct_conn)
    await _bind_sse_channels(hub, direct_conn, factory, all_65_keys)
    assert len(direct_conn.subscribed_channels) == MAX_CHANNELS_PER_CONNECTION
    await hub.unregister_connection(direct_conn.id)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["development", "standalone", "production", "testserver"])
async def test_sec_rltime_010_environment_mode_compatibility_parity(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
    mode: str,
) -> None:
    """Case 3: Alias cleanup and KAN-752 SSE lifecycle parity across all 4 deployment modes."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id, admin_id, maya_id = fixtures["ws_id"], fixtures["admin_id"], fixtures["maya_id"]
    proj_id, issue_id = fixtures["proj_id"], fixtures["issue_id"]
    ids = (ws_id, proj_id, issue_id)

    app, hub = _build_mode_app(factory, session_service, mode)
    maya_sess = await create_auth_session(
        factory, session_service, principal_id=maya_id, workspace_id=ws_id
    )
    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    host_header = "testserver" if mode == "testserver" else "kanban.example"
    origin_header = (
        "https://kanban.example"
        if mode == "production"
        else ("http://testserver" if mode == "testserver" else "http://localhost:8000")
    )

    try:
        # 1. WS alias subscribe -> unsubscribe parity
        async with AsyncWebSocketTestClient(
            app,
            headers={
                "Cookie": f"__Host-kb_session={maya_sess.cookie_val}",
                "Host": host_header,
                "Origin": origin_header,
            },
        ) as ws:
            await ws.send_text(
                json.dumps({"op": "subscribe", "req_id": "m-sub", "channels": ["issue:KAN-1"]})
            )
            assert (await ws.receive_json())["channels"] == ["issue:KAN-1"]
            ws_conn = hub.get_user_connections(ws_id, maya_id)[0]
            assert isinstance(ws_conn, WebSocketConnection)
            assert ws_conn.subscribed_channels == {f"issue:{issue_id}"}
            assert ws_conn.channel_aliases == {"issue:KAN-1": f"issue:{issue_id}"}

            await ws.send_text(
                json.dumps(
                    {"op": "unsubscribe", "req_id": "m-unsub", "channels": [f"issue:{issue_id}"]}
                )
            )
            assert (await ws.receive_json())["channels"] == [f"issue:{issue_id}"]
            assert ws_conn.subscribed_channels == set()
            assert ws_conn.channel_aliases == {}

        # 2. SSE alias subscribe + KAN-752 full-queue security revocation parity
        async with AsyncSSETestClient(
            app,
            "/sse?channels=issue:KAN-1",
            headers={
                "Cookie": f"__Host-kb_session={maya_sess.cookie_val}",
                "Host": host_header,
            },
        ) as sse:
            assert sse.status_code == 200
            await asyncio.sleep(0.03)
            sse_conn = hub.get_user_connections(ws_id, maya_id)[0]
            assert isinstance(sse_conn, SSEConnection)
            assert sse_conn.subscribed_channels == {f"issue:{issue_id}"}
            assert sse_conn.channel_aliases == {"issue:KAN-1": f"issue:{issue_id}"}

            while not sse.body_queue.empty():
                sse.body_queue.get_nowait()
            for idx in range(1024):
                await sse_conn.send_event(_make_issue_envelope(ids, seq=500 + idx), "issue:KAN-1")
            assert sse_conn.queue.full() is True

            await hub.handle_security_event(
                OutboxEnvelope(
                    id=uuid.uuid4(),
                    seq=9000,
                    workspace_id=ws_id,
                    project_id=None,
                    object_id=None,
                    topic="security.session_revoked",
                    payload={"session_id": str(maya_sess.session_id)},
                    created_at=datetime.now(UTC),
                )
            )
            assert sse_conn.closed is True
            assert hub.active_connection_count == 0
            assert await asyncio.wait_for(sse.read_event(), timeout=1.5) == {}

        async with factory.session(admin_ctx) as session:
            assert await hub.check_channel_viewable(session, ws_id, admin_id, "issue:KAN-1")
    finally:
        await hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
async def test_sec_rltime_010_ws_64_dedup_boundary_and_concurrent_revocations(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 4: Exact 64 distinct canonical cap, alias+UUID dedup, and concurrent revocations."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id, admin_id, maya_id = fixtures["ws_id"], fixtures["admin_id"], fixtures["maya_id"]
    proj_id, issue_id = fixtures["proj_id"], fixtures["issue_id"]
    ids = (ws_id, proj_id, issue_id)

    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(admin_ctx) as session:
        extra_issues = await _seed_bulk_issues(
            session, ws_id=ws_id, proj_id=proj_id, admin_id=admin_id, count=64
        )

    hub = RealtimeHub(session_factory=factory, session_service=session_service)
    all_pairs = [("KAN-1", issue_id), *extra_issues]

    # 1. Batch with 32 aliases + 32 canonical UUIDs for the SAME 32 issues -> 32 distinct slots
    sock_dedup = _RecordingSocket()
    conn_dedup = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=sock_dedup,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=uuid.uuid4(),
    )
    mixed_32 = [f"issue:{k}" for k, _ in all_pairs[:32]] + [
        f"issue:{iid}" for _, iid in all_pairs[:32]
    ]
    next_32 = [f"issue:{k}" for k, _ in all_pairs[32:64]]

    async with factory.session(admin_ctx) as session:
        await hub.handle_subscribe(session, conn_dedup, "req-dedup-1", mixed_32)
        assert len(conn_dedup.subscribed_channels) == 32
        assert len(conn_dedup.channel_aliases) == 32

        # 32 more distinct issues bring total to exact 64
        await hub.handle_subscribe(session, conn_dedup, "req-dedup-2", next_32)
        assert len(conn_dedup.subscribed_channels) == MAX_CHANNELS_PER_CONNECTION
        assert len(conn_dedup.channel_aliases) == MAX_CHANNELS_PER_CONNECTION

        # Re-subscribing canonical UUID of one of the 64 already-subscribed issues succeeds
        sock_dedup.sent_texts.clear()
        await hub.handle_subscribe(session, conn_dedup, "req-resub", [f"issue:{all_pairs[40][1]}"])
        assert [json.loads(raw) for raw in sock_dedup.sent_texts] == [
            {
                "channels": [f"issue:{all_pairs[40][1]}"],
                "req_id": "req-resub",
                "type": "subscribe_ack",
            }
        ]
        assert len(conn_dedup.subscribed_channels) == MAX_CHANNELS_PER_CONNECTION

        # 65th distinct channel (and unauthorized channel at cap) fail with CHANNEL_LIMIT_EXCEEDED
        sock_dedup.sent_texts.clear()
        await hub.handle_subscribe(
            session,
            conn_dedup,
            "req-overflow",
            [f"issue:{all_pairs[64][1]}", "issue:DOES-NOT-EXIST"],
        )
        overflow_frames = [json.loads(raw) for raw in sock_dedup.sent_texts]
        assert [f["code"] for f in overflow_frames] == [
            "CHANNEL_LIMIT_EXCEEDED",
            "CHANNEL_LIMIT_EXCEEDED",
        ]

    # 2. Concurrent subscribe / unsubscribe / mid-session revocation across 8 connections
    conns: list[WebSocketConnection] = []
    for _ in range(8):
        c = WebSocketConnection(
            id=uuid.uuid4(),
            websocket=_RecordingSocket(),  # type: ignore[arg-type]
            workspace_id=ws_id,
            principal_id=maya_id,
            session_id=uuid.uuid4(),
        )
        assert await hub.register_connection(c) is True
        conns.append(c)

    async with factory.session(admin_ctx) as session:
        await asyncio.gather(
            *(
                hub.handle_subscribe(session, c, f"c-sub-{i}", ["issue:KAN-1"])
                for i, c in enumerate(conns)
            )
        )
        await asyncio.gather(
            hub.handle_unsubscribe(conns[0], "u0", ["issue:KAN-1"]),
            hub.handle_unsubscribe(conns[1], "u1", [f"issue:{issue_id}"]),
            hub.handle_unsubscribe(conns[2], "u2", ["issue:KAN-1"]),
            hub.handle_unsubscribe(conns[3], "u3", [f"issue:{issue_id}"]),
        )
        await session.execute(
            text(
                "UPDATE effective_resource_access "
                "SET deny_mask = :deny "
                "WHERE object_id = :oid AND principal_id = :pid"
            ),
            {"deny": Capability.VIEW.value, "oid": issue_id, "pid": maya_id},
        )
        await hub.dispatch_envelope(session, _make_issue_envelope(ids, seq=701))

    for c in conns:
        assert c.subscribed_channels == set()
        assert c.channel_aliases == {}
    await hub.drain(timeout_seconds=0.2)
