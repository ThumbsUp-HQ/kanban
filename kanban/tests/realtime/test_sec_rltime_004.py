# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-794 (SEC-RLTIME-004).

Covers:
1. Authorized Happy-Path Non-Regression (Positive): workspace members/admins receive
   allowlisted workspace.updated events, authorized sticky.* events with object_id,
   issue.* / project.* events, and targeted notifications across live WS dispatch and replay.
2. Exploit / Bypass Closure (CWE-863): object-less non-allowlisted events, security.*/
   internal.*/system.*/audit.* topics, sticky.* events without object_id, and workspace
   channels for WORKSPACE_GUEST / disabled / ephemeral / cross-workspace / role-less users
   all fail closed across rls_filter, OutboxReplayer, and RealtimeHub.
3. Environment & Mode Compatibility Parity: standalone and production WS + SSE parity,
   plus helper boundary safety on None / empty / non-string topic inputs.
4. Resource, Concurrency & Boundary Limits: group-inherited WORKSPACE_MEMBER vs
   group-inherited WORKSPACE_GUEST precedence, FORCE RLS isolation, and replay cursor
   advancement past filtered security/object-less rows.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from database.outbox.broker import OutboxEnvelope
from database.session import RLSContext, RLSSessionFactory
from kanban.app import create_app
from kanban.realtime.hub import RealtimeHub, WebSocketConnection
from kanban.realtime.replay import OutboxReplayer
from kanban.realtime.rls_filter import (
    WORKSPACE_ALLOWLISTED_TOPICS,
    authorize_event_recipients,
    authorize_workspace_principals,
    is_excluded_client_topic,
    is_notification_topic,
    requires_object_id,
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
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.auth.sessions.service import SessionService


class _RecordingSocket:
    """Minimal WebSocket stub capturing sent JSON text frames."""

    def __init__(self) -> None:
        """Initialize empty frame and close buffers."""
        self.sent_texts: list[str] = []
        self.closed_code: int | None = None
        self.is_closed = False

    async def send_text(self, data: str) -> None:
        """Append serialized JSON payload."""
        self.sent_texts.append(data)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        """Record socket closure."""
        del reason
        self.closed_code = code
        self.is_closed = True


@dataclass(frozen=True, slots=True)
class _PrincipalSpec:
    """Provisioning options for test principals."""

    name: str
    email: str
    principal_type: str = "USER"
    status: str = "ACTIVE"
    role: str | None = None
    scope_type: str = "workspace"
    project_id: uuid.UUID | None = None


def _make_envelope(
    workspace_id: uuid.UUID,
    topic: str = "workspace.updated",
    *,
    seq: int = 1,
    targets: tuple[uuid.UUID | None, uuid.UUID | None] = (None, None),
    payload: dict[str, Any] | None = None,
) -> OutboxEnvelope:
    """Construct an OutboxEnvelope for SEC-RLTIME-004 tests."""
    project_id, object_id = targets
    return OutboxEnvelope(
        id=uuid.uuid4(),
        seq=seq,
        workspace_id=workspace_id,
        project_id=project_id,
        object_id=object_id,
        topic=topic,
        payload=payload or {},
        created_at=datetime.now(UTC),
    )


async def _provision_user(
    session: AsyncSession,
    ws_id: uuid.UUID,
    spec: _PrincipalSpec,
) -> uuid.UUID:
    """Insert a principal (+ optional user & role_binding) under RLS bootstrap session."""
    pid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, :ptype, :ws_id, :name, :status)"
        ),
        {
            "id": pid,
            "name": spec.name,
            "ptype": spec.principal_type,
            "status": spec.status,
            "ws_id": ws_id,
        },
    )
    if spec.principal_type == "USER":
        await session.execute(
            text(
                "SELECT register_object("
                "'user'::object_kind, :ws_id, NULL, :ckey, :title, :uid, :uid"
                ")"
            ),
            {"ckey": f"usr-{pid.hex}", "title": spec.name, "uid": pid, "ws_id": ws_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
                "VALUES (:id, 'user', 'USER', :ws_id, :email)"
            ),
            {"email": spec.email, "id": pid, "ws_id": ws_id},
        )
    if spec.role is not None:
        await session.execute(
            text(
                "INSERT INTO role_bindings "
                "(workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:ws_id, :pid, :role, :stype, :proj_id)"
            ),
            {
                "pid": pid,
                "proj_id": spec.project_id,
                "role": spec.role,
                "stype": spec.scope_type,
                "ws_id": ws_id,
            },
        )
    return pid


async def _register_sticky(
    session: AsyncSession,
    ws_id: uuid.UUID,
    creator_id: uuid.UUID,
    viewers: list[uuid.UUID],
) -> uuid.UUID:
    """Register a workspace sticky object and grant VIEW in effective_resource_access."""
    sid = uuid.uuid4()
    await session.execute(
        text(
            "SELECT register_object("
            "'sticky'::object_kind, :ws_id, NULL, :ckey, 'Workspace Sticky', :aid, :sid"
            ")"
        ),
        {"aid": creator_id, "ckey": f"STK-{sid.hex[:8]}", "sid": sid, "ws_id": ws_id},
    )
    for viewer_id in viewers:
        await session.execute(
            text(
                "INSERT INTO effective_resource_access "
                "(object_id, principal_id, workspace_id, allow_mask, deny_mask) "
                "VALUES (:oid, :pid, :ws_id, :allow, 0) "
                "ON CONFLICT (object_id, principal_id) DO UPDATE SET allow_mask = :allow"
            ),
            {"allow": Capability.VIEW.value, "oid": sid, "pid": viewer_id, "ws_id": ws_id},
        )
    return sid


async def _insert_outbox_row(
    session: AsyncSession,
    ws_id: uuid.UUID,
    topic: str,
    *,
    targets: tuple[uuid.UUID | None, uuid.UUID | None] = (None, None),
    payload: dict[str, Any] | None = None,
) -> int:
    """Insert an outbox_events row and return its monotonic sequence number."""
    project_id, object_id = targets
    seq_val = await session.scalar(
        text(
            "INSERT INTO outbox_events (topic, workspace_id, project_id, object_id, payload) "
            "VALUES (:topic, :ws_id, :pid, :oid, CAST(:payload AS jsonb)) "
            "RETURNING seq"
        ),
        {
            "oid": object_id,
            "payload": json.dumps(payload or {}),
            "pid": project_id,
            "topic": topic,
            "ws_id": ws_id,
        },
    )
    return int(seq_val or 0)


async def _provision_group_membership(
    session: AsyncSession,
    ws_id: uuid.UUID,
    member_id: uuid.UUID,
    group_name: str,
    role: str,
) -> None:
    """Create a group, bind a workspace role to it, and add member_id to it."""
    gid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:gid, 'GROUP', :ws_id, :name, 'ACTIVE')"
        ),
        {"gid": gid, "name": group_name, "ws_id": ws_id},
    )
    await session.execute(
        text(
            "INSERT INTO groups (id, principal_type, workspace_id, name) "
            "VALUES (:gid, 'GROUP', :ws_id, :name)"
        ),
        {"gid": gid, "name": group_name, "ws_id": ws_id},
    )
    await session.execute(
        text(
            "INSERT INTO principal_group_edges (member_id, group_id, workspace_id) "
            "VALUES (:mid, :gid, :ws_id)"
        ),
        {"gid": gid, "mid": member_id, "ws_id": ws_id},
    )
    await session.execute(
        text(
            "INSERT INTO role_bindings "
            "(workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws_id, :gid, :role, 'workspace', NULL)"
        ),
        {"gid": gid, "role": role, "ws_id": ws_id},
    )


async def _assert_fail_closed_topic_matrix(
    session: AsyncSession,
    ws_id: uuid.UUID,
    targets: tuple[uuid.UUID, uuid.UUID],
    candidates: list[uuid.UUID],
    admin_id: uuid.UUID,
) -> None:
    """Assert unallowlisted object-less, excluded security, and null-sticky topics fail closed."""
    proj_id, issue_id = targets
    for bad_topic in ("issue.updated", "project.updated", "admin.secret", ""):
        env = _make_envelope(
            ws_id,
            bad_topic,
            seq=200,
            payload={"recipient_principal_id": str(admin_id)},
        )
        assert await authorize_event_recipients(session, env, candidates) == set()

    env_no_topic = type(
        "RawEnv",
        (),
        {
            "topic": None,
            "workspace_id": ws_id,
            "project_id": None,
            "object_id": None,
            "payload": {"recipient_principal_id": str(admin_id)},
        },
    )()
    assert await authorize_event_recipients(session, env_no_topic, candidates) == set()

    for sec_topic in (
        "security.session_revoked",
        "security.principal_deactivated",
        "internal.rebalance",
        "system.gc",
        "audit.tamper",
    ):
        sec_env = _make_envelope(
            ws_id,
            sec_topic,
            seq=201,
            targets=(proj_id, issue_id),
            payload={
                "recipient_principal_id": str(admin_id),
                "session_id": str(uuid.uuid4()),
            },
        )
        assert await authorize_event_recipients(session, sec_env, candidates) == set()

    for stk_topic in ("sticky.created", "sticky.updated", "sticky.deleted"):
        stk_null = _make_envelope(ws_id, stk_topic, seq=202, targets=(proj_id, None))
        assert await authorize_event_recipients(session, stk_null, candidates) == set()


async def _assert_hub_workspace_guards(
    hub: RealtimeHub,
    session: AsyncSession,
    ws_id: uuid.UUID,
    ws_slug: str,
    denied_ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID],
) -> None:
    """Assert guest, disabled, ephemeral, and role-less workspace subscription boundaries."""
    guest_id, disabled_id, ephemeral_id, unauth_id = denied_ids
    other_ws_id = uuid.uuid4()
    for bad_pid in (guest_id, disabled_id, ephemeral_id):
        assert await hub.resolve_channel(session, ws_id, bad_pid, f"workspace:{ws_id}") is None
        assert await hub.resolve_channel(session, ws_id, bad_pid, f"workspace:{ws_slug}") is None
        assert await hub.resolve_channel(session, ws_id, bad_pid, "workspace:stickies") is None

        sock = _RecordingSocket()
        conn = WebSocketConnection(
            id=uuid.uuid4(),
            websocket=sock,  # type: ignore[arg-type]
            workspace_id=ws_id,
            principal_id=bad_pid,
            session_id=uuid.uuid4(),
        )
        await hub.handle_subscribe(
            session,
            conn,
            "req-bad",
            [f"workspace:{ws_id}", f"workspace:{ws_slug}", "workspace:stickies"],
        )
        frames = [json.loads(raw) for raw in sock.sent_texts]
        assert [f["type"] for f in frames] == ["subscribe_error"] * 3
        assert [f["code"] for f in frames] == ["NOT_FOUND"] * 3
        assert {f["channel"] for f in frames} == {
            f"workspace:{ws_id}",
            f"workspace:{ws_slug}",
            "workspace:stickies",
        }
        assert conn.subscribed_channels == set()

    assert await hub.resolve_channel(session, ws_id, unauth_id, "workspace:stickies") is None
    assert await hub.resolve_channel(session, ws_id, unauth_id, f"workspace:{other_ws_id}") is None
    sock_u = _RecordingSocket()
    conn_u = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=sock_u,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=unauth_id,
        session_id=uuid.uuid4(),
    )
    await hub.handle_subscribe(
        session, conn_u, "req-u", ["workspace:stickies", f"workspace:{ws_id}"]
    )
    frames_u = [json.loads(raw) for raw in sock_u.sent_texts]
    assert frames_u[0] == {
        "code": "NOT_FOUND",
        "channel": "workspace:stickies",
        "req_id": "req-u",
        "type": "subscribe_error",
    }
    assert frames_u[1] == {
        "channels": [f"workspace:{ws_id}"],
        "req_id": "req-u",
        "type": "subscribe_ack",
    }


@pytest.mark.asyncio
async def test_sec_rltime_004_authorized_happy_path_workspace_stickies_and_replay(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 1: Authorized workspace members receive allowlisted workspace & sticky events."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]  # PROJECT_ADMIN only (no workspace role)
    proj_id = fixtures["proj_id"]
    issue_id = fixtures["issue_id"]

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        ws_member_id = await _provision_user(
            session,
            ws_id,
            _PrincipalSpec(
                name="Workspace Member",
                email="wsmember@example.com",
                role="WORKSPACE_MEMBER",
            ),
        )
        sticky_id = await _register_sticky(session, ws_id, admin_id, [admin_id, ws_member_id])

        candidates = [admin_id, ws_member_id, maya_id]
        ws_env = _make_envelope(ws_id, "workspace.updated", seq=10)
        assert await authorize_event_recipients(session, ws_env, candidates) == {
            admin_id,
            ws_member_id,
        }

        sticky_env = _make_envelope(ws_id, "sticky.created", seq=11, targets=(None, sticky_id))
        assert await authorize_event_recipients(session, sticky_env, candidates) == {
            admin_id,
            ws_member_id,
        }

        issue_env = _make_envelope(ws_id, "issue.updated", seq=12, targets=(proj_id, issue_id))
        assert await authorize_event_recipients(session, issue_env, candidates) == {
            admin_id,
            ws_member_id,
            maya_id,
        }

        notif_env = _make_envelope(
            ws_id,
            "notification.created",
            seq=13,
            payload={"recipient_principal_id": str(maya_id)},
        )
        assert await authorize_event_recipients(session, notif_env, candidates) == {maya_id}

        start_seq = await _insert_outbox_row(
            session, ws_id, "workspace.updated", payload={"name": "Before"}
        )
        seq_ws = await _insert_outbox_row(
            session, ws_id, "workspace.updated", payload={"name": "After"}
        )
        seq_stk = await _insert_outbox_row(
            session,
            ws_id,
            "sticky.created",
            targets=(None, sticky_id),
            payload={"title": "Sticky Note"},
        )
        seq_notif = await _insert_outbox_row(
            session,
            ws_id,
            "notification.created",
            payload={"recipient_principal_id": str(ws_member_id), "title": "Ping"},
        )
        await session.commit()

        replayer = OutboxReplayer()
        replayed_member = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=ws_member_id,
            channels=[f"workspace:{ws_id}", "workspace:stickies", "notifications:self"],
            last_event_id=start_seq,
        )
        assert [int(ev.event_id) for ev in replayed_member.events] == [seq_ws, seq_stk, seq_notif]
        assert replayed_member.events[1].channel == "workspace:stickies"
        assert replayed_member.events[2].channel == "notifications:self"

    hub = RealtimeHub(session_factory=factory, session_service=session_service)
    sockets = (_RecordingSocket(), _RecordingSocket(), _RecordingSocket())
    for pid, sock in zip((admin_id, ws_member_id, maya_id), sockets, strict=True):
        await hub.register_connection(
            WebSocketConnection(
                id=uuid.uuid4(),
                websocket=sock,  # type: ignore[arg-type]
                workspace_id=ws_id,
                principal_id=pid,
                session_id=uuid.uuid4(),
                subscribed_channels={f"workspace:{ws_id}", "workspace:stickies"},
            )
        )

    async with factory.session(ctx) as session:
        await hub.dispatch_envelope(session, _make_envelope(ws_id, "workspace.updated", seq=100))
        await hub.dispatch_envelope(
            session,
            _make_envelope(ws_id, "sticky.created", seq=101, targets=(None, sticky_id)),
        )
    await asyncio.sleep(0.02)

    assert [json.loads(raw)["event_id"] for raw in sockets[0].sent_texts] == ["100", "101"]
    assert [json.loads(raw)["event_id"] for raw in sockets[1].sent_texts] == ["100", "101"]
    assert sockets[2].sent_texts == []


@pytest.mark.asyncio
async def test_sec_rltime_004_exploit_closure_fail_closed_objectless_and_security_events(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2: Fail-closed RLS on object-less, excluded security, and guest/disabled paths."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    other_id = fixtures["other_id"]
    proj_id = fixtures["proj_id"]
    issue_id = fixtures["issue_id"]

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        guest_id = await _provision_user(
            session,
            ws_id,
            _PrincipalSpec(
                name="Workspace Guest", email="guest@example.com", role="WORKSPACE_GUEST"
            ),
        )
        unauth_id = await _provision_user(
            session,
            ws_id,
            _PrincipalSpec(name="Roleless User", email="roleless@example.com"),
        )
        disabled_id = await _provision_user(
            session,
            ws_id,
            _PrincipalSpec(
                name="Disabled Member",
                email="disabled@example.com",
                status="DISABLED",
                role="WORKSPACE_MEMBER",
            ),
        )
        ephemeral_id = await _provision_user(
            session,
            ws_id,
            _PrincipalSpec(
                name="Script Ephemeral",
                email="script@example.com",
                principal_type="SCRIPT_EPHEMERAL",
                role="WORKSPACE_MEMBER",
            ),
        )
        ws_slug = str(
            (
                await session.execute(
                    text("SELECT slug FROM workspaces WHERE id = :ws_id"),
                    {"ws_id": ws_id},
                )
            ).scalar_one()
        )
        await session.execute(
            text(
                "INSERT INTO effective_resource_access "
                "(object_id, principal_id, workspace_id, allow_mask, deny_mask) "
                "VALUES (:oid, :pid, :ws_id, :allow, 0) "
                "ON CONFLICT (object_id, principal_id) DO UPDATE SET allow_mask = :allow"
            ),
            {"allow": Capability.VIEW.value, "oid": issue_id, "pid": guest_id, "ws_id": ws_id},
        )

        candidates = [admin_id, maya_id, other_id, guest_id, unauth_id, disabled_id, ephemeral_id]
        await _assert_fail_closed_topic_matrix(
            session, ws_id, (proj_id, issue_id), candidates, admin_id
        )

        assert "workspace.updated" in WORKSPACE_ALLOWLISTED_TOPICS
        ws_env = _make_envelope(ws_id, "workspace.updated", seq=203)
        assert await authorize_event_recipients(session, ws_env, candidates) == {admin_id}

        anchor = await _insert_outbox_row(
            session, ws_id, "issue.updated", targets=(proj_id, issue_id)
        )
        await _insert_outbox_row(
            session, ws_id, "security.session_revoked", payload={"session_id": str(uuid.uuid4())}
        )
        await _insert_outbox_row(
            session,
            ws_id,
            "security.principal_deactivated",
            payload={"principal_id": str(admin_id)},
        )
        await _insert_outbox_row(session, ws_id, "internal.worker_tick")
        await _insert_outbox_row(session, ws_id, "sticky.created", targets=(proj_id, None))
        await _insert_outbox_row(
            session, ws_id, "issue.created", payload={"recipient_principal_id": str(admin_id)}
        )
        await _insert_outbox_row(
            session, ws_id, "workspace.updated", payload={"title": "WS Change"}
        )
        await session.commit()

        replayer = OutboxReplayer()
        admin_replayed = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=admin_id,
            channels=[f"workspace:{ws_id}", "workspace:stickies", "notifications:self"],
            last_event_id=anchor,
        )
        assert [ev.topic for ev in admin_replayed.events] == ["workspace.updated"]

        for restricted_pid in (maya_id, other_id, guest_id, unauth_id, disabled_id):
            restricted = await replayer.replay_events(
                session,
                workspace_id=ws_id,
                principal_id=restricted_pid,
                channels=[f"workspace:{ws_id}", "workspace:stickies", "notifications:self"],
                last_event_id=anchor,
            )
            assert restricted.events == []

        hub = RealtimeHub(session_factory=factory, session_service=session_service)
        await _assert_hub_workspace_guards(
            hub, session, ws_id, ws_slug, (guest_id, disabled_id, ephemeral_id, unauth_id)
        )


@pytest.mark.asyncio
async def test_sec_rltime_004_mode_parity_standalone_production_ws_sse_and_helpers(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 3: Standalone/production WS + SSE parity and topic/helper boundary inputs."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        member_id = await _provision_user(
            session,
            ws_id,
            _PrincipalSpec(
                name="Mode Parity Member",
                email="paritymember@example.com",
                role="WORKSPACE_MEMBER",
            ),
        )
        guest_id = await _provision_user(
            session,
            ws_id,
            _PrincipalSpec(
                name="Mode Parity Guest",
                email="parityguest@example.com",
                role="WORKSPACE_GUEST",
            ),
        )
        sticky_id = await _register_sticky(session, ws_id, admin_id, [admin_id, member_id])
        anchor = await _insert_outbox_row(
            session, ws_id, "workspace.updated", payload={"phase": "anchor"}
        )
        await _insert_outbox_row(
            session, ws_id, "security.session_revoked", payload={"session_id": str(uuid.uuid4())}
        )
        await _insert_outbox_row(
            session, ws_id, "sticky.created", targets=(fixtures["proj_id"], None)
        )
        seq_sticky = await _insert_outbox_row(
            session,
            ws_id,
            "sticky.created",
            targets=(None, sticky_id),
            payload={"title": "Visible Sticky"},
        )
        await session.commit()

    member_sess = await create_auth_session(
        factory, session_service, principal_id=member_id, workspace_id=ws_id
    )
    guest_sess = await create_auth_session(
        factory, session_service, principal_id=guest_id, workspace_id=ws_id
    )

    for mode in ("standalone", "production"):
        settings = Settings(
            deployment_mode=mode,
            public_base_url="https://kanban.example",
            standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
        )
        app = create_app(settings)
        app.state.session_factory = factory
        app.state.session_service = session_service
        app.state.broker = None
        app.state.realtime_hub = RealtimeHub(
            broker=None,
            session_factory=factory,
            session_service=session_service,
            ping_interval_s=10.0,
        )

        async with AsyncWebSocketTestClient(
            app,
            headers={
                "Cookie": f"__Host-kb_session={member_sess.cookie_val}",
                "Origin": "https://kanban.example",
            },
        ) as ws_member:
            await ws_member.send_text(
                json.dumps(
                    {
                        "op": "subscribe",
                        "req_id": f"m-{mode}",
                        "channels": ["workspace:stickies"],
                        "last_event_id": str(anchor),
                    }
                )
            )
            ack = await ws_member.receive_json()
            assert ack["channels"] == ["workspace:stickies"]
            ev = await ws_member.receive_json()
            assert int(ev["event_id"]) == seq_sticky

        async with AsyncWebSocketTestClient(
            app,
            headers={
                "Cookie": f"__Host-kb_session={guest_sess.cookie_val}",
                "Origin": "https://kanban.example",
            },
        ) as ws_guest:
            await ws_guest.send_text(
                json.dumps(
                    {
                        "op": "subscribe",
                        "req_id": f"g-{mode}",
                        "channels": [f"workspace:{ws_id}", "workspace:stickies"],
                        "last_event_id": str(anchor),
                    }
                )
            )
            err1 = await ws_guest.receive_json()
            err2 = await ws_guest.receive_json()
            assert [err1["type"], err2["type"]] == ["subscribe_error", "subscribe_error"]
            assert [err1["code"], err2["code"]] == ["NOT_FOUND", "NOT_FOUND"]
            assert {err1["channel"], err2["channel"]} == {
                f"workspace:{ws_id}",
                "workspace:stickies",
            }

        # SSE parity: member receives only seq_sticky (security.* and null-object_id dropped)
        async with AsyncSSETestClient(
            app,
            path=f"/sse?channels=workspace:stickies&last_event_id={anchor}",
            headers={"Cookie": f"__Host-kb_session={member_sess.cookie_val}"},
        ) as sse:
            assert sse.status_code == 200
            sse_ev = await sse.read_event()
            assert int(sse_ev["id"]) == seq_sticky

    assert is_excluded_client_topic("Security.Session_Revoked") is True
    assert is_excluded_client_topic("INTERNAL.flush") is True
    assert is_excluded_client_topic(None) is False
    assert is_excluded_client_topic("") is False
    assert requires_object_id("Sticky.Updated") is True
    assert requires_object_id(None) is False
    assert is_notification_topic("notification.mentioned") is True
    assert is_notification_topic(None) is False

    async with factory.session(ctx) as session:
        assert (
            await authorize_workspace_principals(
                session, workspace_id=ws_id, candidate_principals=[]
            )
            == set()
        )


@pytest.mark.asyncio
async def test_sec_rltime_004_boundaries_group_inheritance_and_replay_cursor_limits(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 4: Group role inheritance precedence, FORCE RLS queries, and replay cursor limits."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    proj_id = fixtures["proj_id"]
    issue_id = fixtures["issue_id"]

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        member_via_grp = await _provision_user(
            session,
            ws_id,
            _PrincipalSpec(name="Group Member", email="grpmember@example.com"),
        )
        await _provision_group_membership(
            session, ws_id, member_via_grp, "WS Members", "WORKSPACE_MEMBER"
        )

        # Group-inherited WORKSPACE_GUEST blocks workspace.* even when combined with PROJECT_ADMIN
        guest_via_grp = await _provision_user(
            session,
            ws_id,
            _PrincipalSpec(
                name="Group Guest",
                email="grpguest@example.com",
                role="PROJECT_ADMIN",
                scope_type="project",
                project_id=proj_id,
            ),
        )
        await _provision_group_membership(
            session, ws_id, guest_via_grp, "External Guests", "WORKSPACE_GUEST"
        )

        ws_env = _make_envelope(ws_id, "workspace.updated", seq=50)
        authorized = await authorize_event_recipients(
            session, ws_env, [admin_id, member_via_grp, guest_via_grp]
        )
        assert authorized == {admin_id, member_via_grp}

        hub = RealtimeHub(session_factory=factory)
        assert (
            await hub.resolve_channel(session, ws_id, member_via_grp, "workspace:stickies")
            is not None
        )
        assert (
            await hub.resolve_channel(session, ws_id, guest_via_grp, "workspace:stickies") is None
        )
        assert (
            await hub.resolve_channel(session, ws_id, guest_via_grp, f"workspace:{ws_id}") is None
        )

        anchor = await _insert_outbox_row(
            session, ws_id, "issue.updated", targets=(proj_id, issue_id)
        )
        for _ in range(5):
            await _insert_outbox_row(
                session,
                ws_id,
                "security.session_revoked",
                payload={"session_id": str(uuid.uuid4())},
            )
            await _insert_outbox_row(session, ws_id, "sticky.updated", targets=(proj_id, None))
        seq_after = await _insert_outbox_row(
            session, ws_id, "issue.updated", targets=(proj_id, issue_id)
        )
        await session.commit()

        replayer = OutboxReplayer(max_events=20)
        replayed = await replayer.replay_events(
            session,
            workspace_id=ws_id,
            principal_id=admin_id,
            channels=[f"issue:{issue_id}"],
            last_event_id=anchor,
        )
        assert [int(ev.event_id) for ev in replayed.events] == [seq_after]
        assert int(replayed.latest_event_id) == seq_after
