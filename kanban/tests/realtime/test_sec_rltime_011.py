# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security tests for SEC-RLTIME-011 (KAN-801, CWE-200).

Covers:
1. Authorized Happy-Path Non-Regression: normal cursor replay (last_event_id / Last-Event-ID),
   latest_event_id advancement for authorized events, and legitimate resync_required=True when
   the subscribed project itself exceeds MAX_REPLAY_EVENTS (500) or uses cursor "0".
2. Exploit / Bypass Closure (CWE-200):
   - Single-project user in a multi-project workspace NEVER receives workspace-wide
     latest_event_id from restricted foreign projects (zero cross-project sequence/velocity
     oracle).
   - A burst of >500 outbox events (and >1000 multi-batch bursts) inside a restricted foreign
     project NEVER triggers false resync_required=True on a client subscribed only to their own
     quiet project; subsequent authorized events in Project A are still replayed cleanly.
   - Workspace-channel subscribers still have foreign project events filtered via RLS and never
     count restricted events toward resync_required or latest_event_id.
3. Environment & Mode Compatibility Parity:
   - Workspace-wide admin vs single-project member vs issue/doc/notification channel scopes.
   - Standalone and production mode WS/SSE replay parity.
4. Resource, Concurrency & Boundary Limits:
   - Exact 500 vs 501 authorized missed events boundary (DEFAULT_MAX_REPLAY_EVENTS = 500).
   - Retention expiry boundary (14m50s retained vs 15m10s expired) without foreign seq leakage.
   - Bounded scan batching cap fail-safe and non-superuser kanban_app FORCE RLS verification.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.app import create_app
from kanban.realtime.hub import RealtimeHub, WebSocketConnection
from kanban.realtime.replay import (
    DEFAULT_MAX_REPLAY_EVENTS,
    OutboxReplayer,
    ReplayedEvent,
)
from kanban.security.permissions import Capability
from kanban.settings import Settings
from kanban.tests.realtime.conftest import (
    AsyncSSETestClient,
    build_realtime_test_app,
    create_auth_session,
    create_realtime_test_fixtures,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.auth.sessions.service import SessionService


@dataclass(frozen=True, slots=True)
class _EventTarget:
    """Target coordinates for outbox event test insertion."""

    ws_id: uuid.UUID
    proj_id: uuid.UUID | None
    obj_id: uuid.UUID | None


class _RecordingSocket:
    """Minimal WebSocket test double recording JSON frames."""

    def __init__(self) -> None:
        self.sent_texts: list[str] = []
        self.closed = False

    async def send_text(self, data: str) -> None:
        self.sent_texts.append(data)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        _ = (code, reason)
        self.closed = True


async def _provision_project_and_issue(
    session: AsyncSession,
    *,
    ws_id: uuid.UUID,
    owner_id: uuid.UUID,
    key: str,
    name: str,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Create an isolated project and one issue inside the workspace."""
    proj_id = uuid.uuid4()
    issue_id = uuid.uuid4()

    await session.execute(
        text(
            "SELECT register_object('project'::object_kind, :ws_id, NULL, :key, :name, :aid, :pid)"
        ),
        {"aid": owner_id, "key": key, "name": name, "pid": proj_id, "ws_id": ws_id},
    )
    await session.execute(
        text(
            "INSERT INTO projects (id, object_type, workspace_id, identifier, name) "
            "VALUES (:id, 'project', :ws_id, :key, :name)"
        ),
        {"id": proj_id, "key": key, "name": name, "ws_id": ws_id},
    )

    seq_id = await session.scalar(
        text("SELECT allocate_issue_sequence(:pid)"),
        {"pid": proj_id},
    )
    await session.execute(
        text(
            "SELECT register_object("
            "'issue'::object_kind, :ws_id, :pid, :ckey, 'Restricted Issue', :aid, :iid"
            ")"
        ),
        {"aid": owner_id, "ckey": f"{key}-1", "iid": issue_id, "pid": proj_id, "ws_id": ws_id},
    )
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
    path_str = str(issue_id).replace("-", "")
    await session.execute(
        text(
            "INSERT INTO issues ("
            "  id, object_type, workspace_id, project_id, sequence_id, summary, "
            "  state_id, priority_id, created_by_id, original_created_by_id, "
            "  ancestry_path, board_rank"
            ") VALUES ("
            "  :iid, 'issue', :ws_id, :pid, :seq, 'Restricted Issue', "
            "  :state_id, :priority_id, :aid, :aid, "
            "  text2ltree(:path_str), '0|hzzzzz:'"
            ")"
        ),
        {
            "aid": owner_id,
            "iid": issue_id,
            "path_str": path_str,
            "pid": proj_id,
            "priority_id": priority_id,
            "seq": seq_id,
            "state_id": state_id,
            "ws_id": ws_id,
        },
    )
    return proj_id, issue_id


async def _provision_project_member(
    session: AsyncSession,
    *,
    ws_id: uuid.UUID,
    project_id: uuid.UUID,
    name: str,
    email: str,
) -> uuid.UUID:
    """Create an active principal and user bound as MEMBER strictly on one project."""
    uid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws_id, :name, 'ACTIVE')"
        ),
        {"id": uid, "name": name, "ws_id": ws_id},
    )
    await session.execute(
        text(
            "SELECT register_object('user'::object_kind, :ws_id, NULL, :ckey, :title, :uid, :uid)"
        ),
        {"ckey": f"usr-{uid.hex}", "title": name, "uid": uid, "ws_id": ws_id},
    )
    await session.execute(
        text(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES (:id, 'user', 'USER', :ws_id, :email)"
        ),
        {"email": email, "id": uid, "ws_id": ws_id},
    )
    await session.execute(
        text(
            "INSERT INTO role_bindings "
            "(id, workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:id, :ws_id, :pid, CAST('MEMBER' AS rbac_role), 'project', :proj_id)"
        ),
        {"id": uuid.uuid4(), "pid": uid, "proj_id": project_id, "ws_id": ws_id},
    )
    return uid


async def _insert_outbox_event(
    session: AsyncSession,
    target: _EventTarget,
    *,
    topic: str = "issue.updated",
    payload: dict[str, Any] | None = None,
    created_at: datetime | None = None,
) -> int:
    """Insert a single outbox row and return its generated seq."""
    res = await session.execute(
        text(
            "INSERT INTO outbox_events "
            "(id, workspace_id, project_id, object_id, topic, payload, created_at) "
            "VALUES (:id, :ws_id, :pid, :oid, :topic, CAST(:payload AS jsonb), :created_at) "
            "RETURNING seq"
        ),
        {
            "created_at": created_at or datetime.now(UTC),
            "id": uuid.uuid4(),
            "oid": target.obj_id,
            "payload": json.dumps(payload or {}),
            "pid": target.proj_id,
            "topic": topic,
            "ws_id": target.ws_id,
        },
    )
    return int(res.scalar_one())


async def _bulk_insert_outbox_events(
    session: AsyncSession,
    target: _EventTarget,
    *,
    count: int,
    topic: str = "issue.updated",
    created_at: datetime | None = None,
) -> tuple[int, int]:
    """Bulk-insert count outbox events using generate_series and return (first_seq, last_seq)."""
    res = await session.execute(
        text(
            "WITH inserted AS ("
            "  INSERT INTO outbox_events "
            "  (id, workspace_id, project_id, object_id, topic, payload, created_at) "
            "  SELECT uuidv7(), :ws_id, :pid, :oid, :topic, "
            "         jsonb_build_object('seq_idx', g), :created_at "
            "  FROM generate_series(1, :cnt) AS g "
            "  RETURNING seq"
            ") "
            "SELECT min(seq), max(seq) FROM inserted"
        ),
        {
            "cnt": count,
            "created_at": created_at or datetime.now(UTC),
            "oid": target.obj_id,
            "pid": target.proj_id,
            "topic": topic,
            "ws_id": target.ws_id,
        },
    )
    row = res.one()
    return int(row[0]), int(row[1])


async def _verify_quiet_project_ignores_foreign_burst(
    session: AsyncSession,
    replayer: OutboxReplayer,
    target_a: _EventTarget,
    *,
    maya_id: uuid.UUID,
    seq_bounds: tuple[int, int],
) -> None:
    """Assert Project B burst does not leak seqs or cause false resync for Maya."""
    ws_id = target_a.ws_id
    proj_a = target_a.proj_id
    assert proj_a is not None
    seq_a1, seq_b_first = seq_bounds
    res_quiet = await replayer.replay_events(
        session,
        workspace_id=ws_id,
        principal_id=maya_id,
        channels=[f"project:{proj_a}"],
        last_event_id=seq_a1,
    )
    assert res_quiet.resync_required is False
    assert res_quiet.events == []
    assert res_quiet.latest_event_id == str(seq_a1)
    assert int(res_quiet.latest_event_id) < seq_b_first

    # Zero cursor must return Project A's seq_a1, NEVER Project B's seq_b_last
    res_zero = await replayer.replay_events(
        session,
        workspace_id=ws_id,
        principal_id=maya_id,
        channels=[f"project:{proj_a}"],
        last_event_id="0",
    )
    assert res_zero.resync_required is True
    assert res_zero.latest_event_id == str(seq_a1)

    # Scoped _check_retention stays strictly bounded to seq_a1
    ret_resync, ret_latest = await replayer._check_retention(  # noqa: SLF001
        session,
        ws_id,
        seq_a1,
        principal_id=maya_id,
        channel_set={f"project:{proj_a}"},
    )
    assert ret_resync is False
    assert ret_latest == seq_a1

    # Subscribing to workspace:<ws_id> filters Project B via RLS and avoids oracle/DoS
    res_ws_chan = await replayer.replay_events(
        session,
        workspace_id=ws_id,
        principal_id=maya_id,
        channels=[f"workspace:{ws_id}"],
        last_event_id=seq_a1,
    )
    assert res_ws_chan.resync_required is False
    assert res_ws_chan.events == []
    assert res_ws_chan.latest_event_id == str(seq_a1)


@pytest.mark.asyncio
async def test_sec_rltime_011_authorized_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 1: Authorized replay, latest_event_id advancement, and legitimate resync work."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    proj_a = fixtures["proj_id"]
    issue_a = fixtures["issue_id"]
    target_a = _EventTarget(ws_id=ws_id, proj_id=proj_a, obj_id=issue_a)

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        anchor_seq = await _insert_outbox_event(session, target_a, payload={"step": 0})
        s1 = await _insert_outbox_event(session, target_a, payload={"step": 1})
        s2 = await _insert_outbox_event(session, target_a, payload={"step": 2})
        await session.commit()

    replayer = OutboxReplayer()
    maya_ctx = RLSContext(
        principal_id=maya_id, workspace_id=ws_id, token_scopes=("realtime",), aal_level=1
    )
    async with factory.session(maya_ctx) as session:
        res_normal = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=maya_id,
            channels=[f"project:{proj_a}"],
            last_event_id=anchor_seq,
        )
        assert res_normal.resync_required is False
        assert res_normal.latest_event_id == str(s2)
        assert [int(ev.event_id) for ev in res_normal.events] == [s1, s2]

        res_caught_up = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=maya_id,
            channels=[f"project:{proj_a}"],
            last_event_id=str(s2),
        )
        assert res_caught_up.resync_required is False
        assert res_caught_up.latest_event_id == str(s2)
        assert res_caught_up.events == []

        res_zero = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=maya_id,
            channels=[f"project:{proj_a}"],
            last_event_id="0",
        )
        assert res_zero.resync_required is True
        assert res_zero.latest_event_id == str(s2)
        assert res_zero.events == []

    app, _ = build_realtime_test_app(factory, session_service)
    maya_session = await create_auth_session(
        factory, session_service, principal_id=maya_id, workspace_id=ws_id
    )
    async with AsyncSSETestClient(
        app,
        f"/sse?channels=project:{proj_a}",
        headers={
            "Cookie": f"__Host-kb_session={maya_session.cookie_val}",
            "Last-Event-ID": str(anchor_seq),
        },
    ) as client:
        assert client.status_code == 200
        ev1 = await client.read_event()
        ev2 = await client.read_event()
        assert [int(ev1["id"]), int(ev2["id"])] == [s1, s2]


@pytest.mark.asyncio
async def test_sec_rltime_011_exploit_closure_cross_project_oracle_and_resync_dos(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2: Foreign project >500 burst neither leaks latest_event_id nor forces resync."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    proj_a = fixtures["proj_id"]
    issue_a = fixtures["issue_id"]
    target_a = _EventTarget(ws_id=ws_id, proj_id=proj_a, obj_id=issue_a)

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        proj_b, issue_b = await _provision_project_and_issue(
            session, ws_id=ws_id, owner_id=admin_id, key="SECB", name="Restricted Project B"
        )
        await session.execute(
            text(
                "INSERT INTO effective_resource_access "
                "(object_id, principal_id, workspace_id, allow_mask, deny_mask) "
                "VALUES (:pid, :uid, :ws_id, 0, :deny), (:iid, :uid, :ws_id, 0, :deny) "
                "ON CONFLICT (object_id, principal_id) "
                "DO UPDATE SET allow_mask = 0, deny_mask = :deny"
            ),
            {
                "deny": Capability.VIEW.value,
                "iid": issue_b,
                "pid": proj_b,
                "uid": maya_id,
                "ws_id": ws_id,
            },
        )
        target_b = _EventTarget(ws_id=ws_id, proj_id=proj_b, obj_id=issue_b)
        seq_a1 = await _insert_outbox_event(session, target_a, payload={"msg": "a1"})
        seq_b_first, seq_b_last = await _bulk_insert_outbox_events(session, target_b, count=600)
        assert seq_b_first > seq_a1
        assert seq_b_last - seq_b_first + 1 == 600
        await session.commit()

    replayer = OutboxReplayer()
    maya_ctx = RLSContext(
        principal_id=maya_id, workspace_id=ws_id, token_scopes=("realtime",), aal_level=1
    )
    async with factory.session(maya_ctx) as session:
        await _verify_quiet_project_ignores_foreign_burst(
            session,
            replayer,
            target_a,
            maya_id=maya_id,
            seq_bounds=(seq_a1, seq_b_first),
        )

    async with factory.session(ctx) as session:
        seq_a2 = await _insert_outbox_event(session, target_a, payload={"msg": "a2"})
        await session.commit()
    assert seq_a2 > seq_b_last

    async with factory.session(maya_ctx) as session:
        res_after = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=maya_id,
            channels=[f"project:{proj_a}"],
            last_event_id=seq_a1,
        )
        assert res_after.resync_required is False
        assert [int(ev.event_id) for ev in res_after.events] == [seq_a2]
        assert res_after.events[0].project_id == proj_a
        assert res_after.latest_event_id == str(seq_a2)

    app, _ = build_realtime_test_app(factory, session_service)
    maya_session = await create_auth_session(
        factory, session_service, principal_id=maya_id, workspace_id=ws_id
    )
    async with AsyncSSETestClient(
        app,
        f"/sse?channels=project:{proj_a}",
        headers={
            "Cookie": f"__Host-kb_session={maya_session.cookie_val}",
            "Last-Event-ID": str(seq_a1),
        },
    ) as client:
        assert client.status_code == 200
        ev = await client.read_event()
        assert ev.get("event") == "issue.updated"
        assert int(ev["id"]) == seq_a2
        assert json.loads(ev["data"])["project_id"] == str(proj_a)

    hub = RealtimeHub(session_factory=factory)
    sock = _RecordingSocket()
    conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=sock,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=maya_id,
        session_id=uuid.uuid4(),
    )
    async with factory.session(maya_ctx) as session:
        await hub.handle_subscribe(
            session,
            conn,
            req_id="sub-proj-a",
            channels=[f"project:{proj_a}"],
            last_event_id=str(seq_a1),
        )
    frames = [json.loads(raw) for raw in sock.sent_texts]
    assert [f["type"] for f in frames] == ["subscribe_ack", "event"]
    assert frames[1]["event_id"] == str(seq_a2)


@pytest.mark.asyncio
async def test_sec_rltime_011_mode_and_role_compatibility_parity(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 3: Admin vs single-project member vs issue/notification channels & deployment modes."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    proj_a = fixtures["proj_id"]
    issue_a = fixtures["issue_id"]
    target_a = _EventTarget(ws_id=ws_id, proj_id=proj_a, obj_id=issue_a)
    target_ws = _EventTarget(ws_id=ws_id, proj_id=None, obj_id=None)

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        proj_b, issue_b = await _provision_project_and_issue(
            session, ws_id=ws_id, owner_id=admin_id, key="PRJB", name="Project B"
        )
        target_b = _EventTarget(ws_id=ws_id, proj_id=proj_b, obj_id=issue_b)
        solo_member = await _provision_project_member(
            session,
            ws_id=ws_id,
            project_id=proj_a,
            name="Solo Project A Member",
            email="solo@example.com",
        )

        seq0 = await _insert_outbox_event(session, target_a, payload={"k": "anchor"})
        seq_issue_a = await _insert_outbox_event(session, target_a, payload={"k": "a"})
        seq_proj_b = await _insert_outbox_event(session, target_b, payload={"k": "b"})
        seq_ws = await _insert_outbox_event(session, target_ws, topic="workspace.updated")
        seq_notif_solo = await _insert_outbox_event(
            session,
            target_ws,
            topic="notification.created",
            payload={"recipient_principal_id": str(solo_member)},
        )
        seq_notif_admin = await _insert_outbox_event(
            session,
            target_ws,
            topic="notification.created",
            payload={"recipient_principal_id": str(admin_id)},
        )
        await session.commit()

    replayer = OutboxReplayer()

    # 1. Workspace admin sees all workspace/project/admin-notification events
    async with factory.session(ctx) as session:
        res_admin = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=admin_id,
            channels=[f"workspace:{ws_id}", "notifications:self"],
            last_event_id=seq0,
        )
        assert res_admin.resync_required is False
        assert [int(ev.event_id) for ev in res_admin.events] == [
            seq_issue_a,
            seq_proj_b,
            seq_ws,
            seq_notif_admin,
        ]
        assert res_admin.latest_event_id == str(seq_notif_admin)

    # 2. Single-project member sees only authorized issue and own notifications
    solo_ctx = RLSContext(
        principal_id=solo_member, workspace_id=ws_id, token_scopes=("realtime",), aal_level=1
    )
    async with factory.session(solo_ctx) as session:
        res_solo = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=solo_member,
            channels=[f"issue:{issue_a}", f"user:{solo_member}"],
            last_event_id=seq0,
        )
        assert res_solo.resync_required is False
        assert [int(ev.event_id) for ev in res_solo.events] == [seq_issue_a, seq_notif_solo]
        assert res_solo.latest_event_id == str(seq_notif_solo)

        # Subscribed only to issue_a (not notifications:self): omits seq_notif_admin
        res_issue_only = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=solo_member,
            channels=[f"issue:{issue_a}"],
            last_event_id=seq0,
        )
        assert res_issue_only.resync_required is False
        assert [int(ev.event_id) for ev in res_issue_only.events] == [seq_issue_a]
        assert res_issue_only.latest_event_id == str(seq_issue_a)

        # Subscribed only to unauthorized Project B: zero events, cursor preserved
        res_unauth_proj = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=solo_member,
            channels=[f"project:{proj_b}"],
            last_event_id=seq0,
        )
        assert res_unauth_proj.resync_required is False
        assert res_unauth_proj.events == []
        assert res_unauth_proj.latest_event_id == str(seq0)

    # 3. Standalone and production SSE replay parity for single-project member
    await _assert_sse_mode_parity(
        factory,
        session_service,
        solo_member=solo_member,
        target_a=target_a,
        seq_range=(seq0, seq_issue_a),
    )


async def _assert_sse_mode_parity(
    factory: RLSSessionFactory,
    session_service: SessionService,
    *,
    solo_member: uuid.UUID,
    target_a: _EventTarget,
    seq_range: tuple[int, int],
) -> None:
    """Verify SSE replay parity across standalone and production settings."""
    seq0, seq_issue_a = seq_range
    solo_session = await create_auth_session(
        factory, session_service, principal_id=solo_member, workspace_id=target_a.ws_id
    )
    for mode in ("standalone", "production"):
        dep_mode: Literal["standalone", "production"] = mode
        settings = Settings(
            deployment_mode=dep_mode,
            public_base_url="https://kanban.example"
            if mode == "production"
            else "http://localhost:8000",
            block_cleartext_http=(mode == "production"),
            standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
        )
        mode_app = create_app(settings)
        mode_app.state.session_factory = factory
        mode_app.state.session_service = session_service
        mode_app.state.realtime_hub = RealtimeHub(
            session_factory=factory,
            session_service=session_service,
            ping_interval_s=60.0,
        )
        async with AsyncSSETestClient(
            mode_app,
            f"/sse?channels=project:{target_a.proj_id}",
            headers={
                "Cookie": f"__Host-kb_session={solo_session.cookie_val}",
                "Last-Event-ID": str(seq0),
            },
        ) as client:
            assert client.status_code == 200
            ev = await client.read_event()
            assert int(ev["id"]) == seq_issue_a


@pytest.mark.asyncio
async def test_sec_rltime_011_boundaries_500_vs_501_retention_and_rls(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 4: Exact 500 vs 501 ceiling, retention expiry, multi-batch scan cap, and FORCE RLS."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    proj_a = fixtures["proj_id"]
    issue_a = fixtures["issue_id"]
    target_a = _EventTarget(ws_id=ws_id, proj_id=proj_a, obj_id=issue_a)

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        proj_b, issue_b = await _provision_project_and_issue(
            session, ws_id=ws_id, owner_id=admin_id, key="CAPB", name="Burst B"
        )
        target_b = _EventTarget(ws_id=ws_id, proj_id=proj_b, obj_id=issue_b)
        now = datetime.now(UTC)

        # Retention boundary: one expired (15m10s ago) and one retained (14m50s ago)
        expired_seq = await _insert_outbox_event(
            session, target_a, created_at=now - timedelta(minutes=15, seconds=10)
        )
        retained_anchor = await _insert_outbox_event(
            session, target_a, created_at=now - timedelta(minutes=14, seconds=50)
        )

        # Interleave 1,100 Project B events (requires >2 scan batches at limit=501)
        await _bulk_insert_outbox_events(session, target_b, count=1100, created_at=now)

        # Exactly 500 Project A events after retained_anchor
        _, seq_500 = await _bulk_insert_outbox_events(
            session, target_a, count=DEFAULT_MAX_REPLAY_EVENTS, created_at=now
        )
        await session.commit()

    # Run assertions as non-superuser kanban_app with FORCE ROW LEVEL SECURITY active
    db_name = pg_worker_db.url.database or "kanban_test_master"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    app_factory = RLSSessionFactory(app_engine)
    replayer = OutboxReplayer()
    maya_ctx = RLSContext(
        principal_id=maya_id, workspace_id=ws_id, token_scopes=("realtime",), aal_level=1
    )
    try:
        async with app_factory.session(maya_ctx) as session:
            current_role = (await session.execute(text("SELECT current_user"))).scalar_one()
            assert current_role == "kanban_app"

            # 1. Retention boundary: expired_seq excluded; retained_anchor + 500 = 501 (>500)
            res_from_expired = await replayer.replay_events(
                session,
                workspace_id=ws_id,
                principal_id=maya_id,
                channels=[f"project:{proj_a}"],
                last_event_id=expired_seq - 1,
            )
            assert res_from_expired.resync_required is True
            assert int(res_from_expired.latest_event_id) <= seq_500

            # 2. Exact 500 boundary: 500 authorized events after retained_anchor
            res_500 = await replayer.replay_events(
                session,
                workspace_id=ws_id,
                principal_id=maya_id,
                channels=[f"project:{proj_a}"],
                last_event_id=retained_anchor,
            )
            assert res_500.resync_required is False
            assert len(res_500.events) == DEFAULT_MAX_REPLAY_EVENTS
            assert res_500.latest_event_id == str(seq_500)
            assert all(ev.project_id == proj_a for ev in res_500.events)

            # 3. Direct _fetch_and_filter_events and _check_retention helper coverage
            fetched = await replayer._fetch_and_filter_events(  # noqa: SLF001
                session, ws_id, maya_id, {f"project:{proj_a}"}, retained_anchor
            )
            assert len(fetched) == DEFAULT_MAX_REPLAY_EVENTS
            empty_ret, empty_seq = await replayer._check_retention(  # noqa: SLF001
                session, ws_id, retained_anchor, principal_id=maya_id, channel_set=set()
            )
            assert (empty_ret, empty_seq) == (False, retained_anchor)

        # 4. Exact 501 boundary: add 1 more Project A event -> triggers resync_required=True
        async with factory.session(ctx) as session:
            seq_501 = await _insert_outbox_event(session, target_a, payload={"k": 501})
            await session.commit()

        async with app_factory.session(maya_ctx) as session:
            await _assert_500_vs_501_and_scan_cap(
                session,
                replayer,
                target_a,
                maya_id=maya_id,
                anchors=(retained_anchor, seq_501),
            )
    finally:
        await app_engine.dispose()


async def _assert_500_vs_501_and_scan_cap(
    session: AsyncSession,
    replayer: OutboxReplayer,
    target_a: _EventTarget,
    *,
    maya_id: uuid.UUID,
    anchors: tuple[int, int],
) -> None:
    """Assert 501st authorized event triggers resync and scan-cap fails safely."""
    retained_anchor, seq_501 = anchors
    res_501 = await replayer.replay_events(
        session,
        workspace_id=target_a.ws_id,
        principal_id=maya_id,
        channels=[f"project:{target_a.proj_id}"],
        last_event_id=retained_anchor,
    )
    assert res_501.resync_required is True
    assert res_501.events == []
    assert res_501.latest_event_id == str(seq_501)

    with patch("kanban.realtime.replay._MAX_SCAN_BATCHES", 1):
        res_capped = await replayer.replay_events(
            session,
            workspace_id=target_a.ws_id,
            principal_id=maya_id,
            channels=[f"project:{target_a.proj_id}"],
            last_event_id=retained_anchor,
        )
    assert res_capped.resync_required is True
    assert res_capped.events == []
    assert res_capped.latest_event_id == str(retained_anchor)


@pytest.mark.asyncio
async def test_sec_rltime_011_defensive_branches(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 5: Formatting, wrong-workspace filter, legacy retention, and stalled-cursor guard."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    proj_a = fixtures["proj_id"]
    issue_a = fixtures["issue_id"]
    target_a = _EventTarget(ws_id=ws_id, proj_id=proj_a, obj_id=issue_a)
    replayer = OutboxReplayer()

    evt = ReplayedEvent(
        event_id="123",
        channel=f"project:{proj_a}",
        topic="issue.updated",
        workspace_id=ws_id,
        project_id=proj_a,
        object_id=issue_a,
        payload={"ok": True},
        created_at=datetime.now(UTC),
    )
    assert evt.to_dict()["event_id"] == "123"
    assert "id: 123\n" in evt.to_sse_frame()

    from kanban.realtime.replay import _ReplayScanState  # noqa: PLC0415

    scan_state = _ReplayScanState(
        workspace_id=ws_id,
        principal_id=maya_id,
        channel_set={f"project:{proj_a}"},
    )
    foreign_row = {
        "created_at": datetime.now(UTC),
        "id": uuid.uuid4(),
        "object_id": issue_a,
        "payload": {},
        "project_id": proj_a,
        "seq": 99999,
        "topic": "issue.updated",
        "workspace_id": uuid.uuid4(),
    }
    assert replayer._build_candidate_event(foreign_row, scan_state) is None  # type: ignore[arg-type]  # noqa: SLF001

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        s1 = await _insert_outbox_event(session, target_a, payload={"k": 1})
        resync_low, max_low = await replayer._check_retention(session, ws_id, 0)  # noqa: SLF001
        assert resync_low is True
        assert max_low >= s1

        resync_high, max_high = await replayer._check_retention(session, ws_id, s1)  # noqa: SLF001
        assert resync_high is False
        assert max_high >= s1

    class _StalledCursorMappings:
        def __init__(self, *, stats: bool) -> None:
            self._stats = stats

        def first(self) -> dict[str, Any] | None:
            if self._stats:
                return {"max_seq": 0, "min_seq": 0, "overall_max": 0}
            return None

        def all(self) -> list[dict[str, Any]]:
            return [
                {
                    "created_at": datetime.now(UTC),
                    "id": uuid.uuid4(),
                    "object_id": issue_a,
                    "payload": {},
                    "project_id": proj_a,
                    "seq": 5,
                    "topic": "issue.updated",
                    "workspace_id": ws_id,
                }
            ]

    class _StalledCursorResult:
        def __init__(self, *, stats: bool) -> None:
            self._stats = stats

        def mappings(self) -> _StalledCursorMappings:
            return _StalledCursorMappings(stats=self._stats)

    class _StalledCursorSession:
        async def execute(self, stmt: Any, *_args: Any, **_kwargs: Any) -> _StalledCursorResult:  # noqa: ANN401
            return _StalledCursorResult(stats="get_outbox_retention_stats" in str(stmt))

    stalled_res = await replayer.replay_events(
        _StalledCursorSession(),  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=maya_id,
        channels=[f"project:{proj_a}"],
        last_event_id=10,
    )
    assert stalled_res.resync_required is False
    assert stalled_res.events == []
    assert stalled_res.latest_event_id == "10"

    class _EmptyStatsSession:
        async def execute(self, *_args: Any, **_kwargs: Any) -> _StalledCursorResult:  # noqa: ANN401
            return _StalledCursorResult(stats=False)

    assert await replayer._fetch_retention_stats(_EmptyStatsSession(), ws_id) == (0, 0, 0)  # type: ignore[arg-type]  # noqa: SLF001


async def _setup_restricted_proj_b(
    session: AsyncSession,
    *,
    ws_id: uuid.UUID,
    admin_id: uuid.UUID,
    maya_id: uuid.UUID,
    key: str,
) -> _EventTarget:
    """Create a restricted Project B where Maya has explicit VIEW DENY."""
    proj_b, issue_b = await _provision_project_and_issue(
        session, ws_id=ws_id, owner_id=admin_id, key=key, name=f"Restricted {key}"
    )
    await session.execute(
        text(
            "INSERT INTO effective_resource_access "
            "(object_id, principal_id, workspace_id, allow_mask, deny_mask) "
            "VALUES (:pid, :uid, :ws_id, 0, :deny), (:iid, :uid, :ws_id, 0, :deny) "
            "ON CONFLICT (object_id, principal_id) "
            "DO UPDATE SET allow_mask = 0, deny_mask = :deny"
        ),
        {
            "deny": Capability.VIEW.value,
            "iid": issue_b,
            "pid": proj_b,
            "uid": maya_id,
            "ws_id": ws_id,
        },
    )
    return _EventTarget(ws_id=ws_id, proj_id=proj_b, obj_id=issue_b)


@pytest.mark.asyncio
async def test_sec_rltime_011_retention_full_expiry_zero_retained(
    pg_worker_db: AsyncEngine,
) -> None:
    """Round-2 (b): Authorized full expiry forces resync with 0 retained events on proj_a."""
    factory = RLSSessionFactory(pg_worker_db)
    now = datetime.now(UTC)
    replayer = OutboxReplayer()

    fx = await create_realtime_test_fixtures(factory)
    ws_id = fx["ws_id"]
    admin_id = fx["admin_id"]
    maya_id = fx["maya_id"]
    proj_a = fx["proj_id"]
    target_a = _EventTarget(ws_id=ws_id, proj_id=proj_a, obj_id=fx["issue_id"])
    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    maya_ctx = RLSContext(
        principal_id=maya_id, workspace_id=ws_id, token_scopes=("realtime",), aal_level=1
    )

    async with factory.session(admin_ctx) as session:
        target_b = await _setup_restricted_proj_b(
            session, ws_id=ws_id, admin_id=admin_id, maya_id=maya_id, key="EXPB"
        )
        expired_a_seq = await _insert_outbox_event(
            session, target_a, payload={"msg": "expired-a"}, created_at=now - timedelta(minutes=16)
        )
        await session.commit()

    async with factory.session(maya_ctx) as session:
        for cursor in (expired_a_seq - 1, "0"):
            res_empty_ret = await replayer.replay_events(
                session,
                workspace_id=ws_id,
                principal_id=maya_id,
                channels=[f"project:{proj_a}"],
                last_event_id=cursor,
            )
            assert res_empty_ret.resync_required is True
            assert res_empty_ret.events == []
            assert res_empty_ret.latest_event_id == str(expired_a_seq)

    async with factory.session(admin_ctx) as session:
        recent_b_seq = await _insert_outbox_event(
            session, target_b, payload={"msg": "recent-b"}, created_at=now - timedelta(minutes=2)
        )
        await session.commit()

    async with factory.session(maya_ctx) as session:
        for cursor in (expired_a_seq - 1, "0"):
            res_full = await replayer.replay_events(
                session,
                workspace_id=ws_id,
                principal_id=maya_id,
                channels=[f"project:{proj_a}"],
                last_event_id=cursor,
            )
            assert res_full.resync_required is True
            assert res_full.events == []
            assert res_full.latest_event_id == str(expired_a_seq)
            assert int(res_full.latest_event_id) < recent_b_seq


@pytest.mark.asyncio
async def test_sec_rltime_011_retention_partial_expiry_and_foreign_only_burst(
    pg_worker_db: AsyncEngine,
) -> None:
    """Round-2 (a & c): Partial expiry resyncs while foreign-only expired bursts replay cleanly."""
    factory = RLSSessionFactory(pg_worker_db)
    now = datetime.now(UTC)
    replayer = OutboxReplayer()

    fx = await create_realtime_test_fixtures(factory)
    ws_id = fx["ws_id"]
    admin_id = fx["admin_id"]
    maya_id = fx["maya_id"]
    proj_a = fx["proj_id"]
    target_a = _EventTarget(ws_id=ws_id, proj_id=proj_a, obj_id=fx["issue_id"])
    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    maya_ctx = RLSContext(
        principal_id=maya_id, workspace_id=ws_id, token_scopes=("realtime",), aal_level=1
    )

    async with factory.session(ctx) as session:
        target_b = await _setup_restricted_proj_b(
            session, ws_id=ws_id, admin_id=admin_id, maya_id=maya_id, key="EXPC"
        )
        expired_a_seq = await _insert_outbox_event(
            session, target_a, payload={"msg": "expired-a"}, created_at=now - timedelta(minutes=16)
        )
        _, seq_b_last = await _bulk_insert_outbox_events(
            session, target_b, count=600, created_at=now - timedelta(minutes=16)
        )
        retained_a_seq = await _insert_outbox_event(
            session, target_a, payload={"msg": "retained-a"}, created_at=now - timedelta(minutes=2)
        )
        await session.commit()
    assert retained_a_seq > seq_b_last

    async with factory.session(maya_ctx) as session:
        res_partial = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=maya_id,
            channels=[f"project:{proj_a}"],
            last_event_id=expired_a_seq - 1,
        )
        assert res_partial.resync_required is True
        assert res_partial.events == []
        assert res_partial.latest_event_id == str(retained_a_seq)

        ret_resync, ret_latest = await replayer._check_retention(  # noqa: SLF001
            session,
            ws_id,
            expired_a_seq - 1,
            principal_id=maya_id,
            channel_set={f"project:{proj_a}"},
        )
        assert (ret_resync, ret_latest) == (True, retained_a_seq)

        # (c) Foreign-Only Expired Burst: reconnect at expired_a_seq -> 0 expired proj_a events
        # between expired_a_seq and retained_a_seq; 600 expired proj_b events ignored cleanly.
        res_foreign_only = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=maya_id,
            channels=[f"project:{proj_a}"],
            last_event_id=expired_a_seq,
        )
        assert res_foreign_only.resync_required is False
        assert [int(ev.event_id) for ev in res_foreign_only.events] == [retained_a_seq]
        assert res_foreign_only.latest_event_id == str(retained_a_seq)

        # Scan-cap fail-safe during expired gap scan never leaks foreign seqs
        with patch("kanban.realtime.replay._MAX_SCAN_BATCHES", 1):
            res_expired_cap = await replayer.replay_events(
                session,
                workspace_id=ws_id,
                principal_id=maya_id,
                channels=[f"project:{proj_a}"],
                last_event_id=expired_a_seq,
            )
        assert res_expired_cap.resync_required is True
        assert res_expired_cap.events == []
        assert res_expired_cap.latest_event_id == str(retained_a_seq)


@pytest.mark.asyncio
async def test_sec_rltime_011_expired_gap_without_expired_rows_in_workspace(
    pg_worker_db: AsyncEngine,
) -> None:
    """Seq gap before min_seq caused by another workspace does not falsely trigger resync."""
    factory = RLSSessionFactory(pg_worker_db)
    ws_other_fixtures = await create_realtime_test_fixtures(factory)
    ws_main_fixtures = await create_realtime_test_fixtures(factory)
    now = datetime.now(UTC)

    other_target = _EventTarget(
        ws_id=ws_other_fixtures["ws_id"],
        proj_id=ws_other_fixtures["proj_id"],
        obj_id=ws_other_fixtures["issue_id"],
    )
    main_target = _EventTarget(
        ws_id=ws_main_fixtures["ws_id"],
        proj_id=ws_main_fixtures["proj_id"],
        obj_id=ws_main_fixtures["issue_id"],
    )
    other_ctx = RLSContext(
        principal_id=ws_other_fixtures["admin_id"],
        workspace_id=ws_other_fixtures["ws_id"],
        aal_level=1,
    )
    async with factory.session(other_ctx) as session:
        await _bulk_insert_outbox_events(
            session, other_target, count=5, created_at=now - timedelta(minutes=20)
        )
        await session.commit()

    main_ctx = RLSContext(
        principal_id=ws_main_fixtures["admin_id"],
        workspace_id=ws_main_fixtures["ws_id"],
        aal_level=1,
    )
    async with factory.session(main_ctx) as session:
        anchor = await _insert_outbox_event(
            session, main_target, payload={"step": 1}, created_at=now - timedelta(minutes=2)
        )
        s2 = await _insert_outbox_event(
            session, main_target, payload={"step": 2}, created_at=now - timedelta(minutes=1)
        )
        await session.commit()
    assert anchor > 1

    replayer = OutboxReplayer()
    maya_ctx = RLSContext(
        principal_id=ws_main_fixtures["maya_id"],
        workspace_id=ws_main_fixtures["ws_id"],
        token_scopes=("realtime",),
        aal_level=1,
    )
    async with factory.session(maya_ctx) as session:
        # Cursor=0 scans (0, anchor-1], sees only retained rows >= anchor (batch_rows empty),
        # so zero-cursor resync reports s2 cleanly without expired_missed error.
        res = await replayer.replay_events(
            session,
            workspace_id=ws_main_fixtures["ws_id"],
            principal_id=ws_main_fixtures["maya_id"],
            channels=[f"project:{ws_main_fixtures['proj_id']}"],
            last_event_id="0",
        )
        assert res.resync_required is True
        assert res.events == []
        assert res.latest_event_id == str(s2)
