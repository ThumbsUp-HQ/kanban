# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-644 (SEC-RLTIME-006).

Covers:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (Unicode superscript/Arabic-Indic issue digits,
   >64-bit BIGINT sequence/cursor overflow, JSON-escaped UTF-16 lone surrogates
   in WS & SSE, and SSE post-register exception slot-leak prevention)
3. Environment & Mode Compatibility Parity (standalone & production WS/SSE)
4. Resource, Concurrency & Boundary Limits (exact 64-bit BIGINT boundaries and
   16-slot exhaustion immunity on repeated SSE errors)
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from database.session import RLSContext, RLSSessionFactory
from kanban.api.sse import handle_sse_endpoint
from kanban.api.ws import handle_ws_connection
from kanban.app import create_app
from kanban.realtime.hub import MAX_PG_INT32, WS_CLOSE_UNAUTHENTICATED, RealtimeHub
from kanban.realtime.replay import MAX_PG_BIGINT, OutboxReplayer
from kanban.settings import Settings
from kanban.tests.realtime.conftest import (
    AsyncSSETestClient,
    AsyncWebSocketTestClient,
    build_realtime_test_app,
    create_auth_session,
    create_realtime_test_fixtures,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.auth.sessions.service import SessionService


def _build_ws_app(
    factory: RLSSessionFactory,
    service: SessionService,
    *,
    mode: str = "production",
) -> tuple[Any, RealtimeHub]:
    """Create FastAPI test app configured for WS & SSE validation tests."""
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
async def test_sec_rltime_006_authorized_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 1: Valid issue keys, clean Unicode, and valid BIGINT cursors work unchanged."""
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
                        '\'{"title":"\U0001f44d OK"}\'::jsonb) RETURNING seq'
                    ),
                    {"oid": issue_id, "pid": proj_id, "ws_id": ws_id},
                )
            ).scalar_one()
        )
        await session.commit()

    app, _ = _build_ws_app(factory, session_service)
    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )

    async with AsyncWebSocketTestClient(
        app,
        headers={
            "Cookie": f"__Host-kb_session={admin_sess.cookie_val}",
            "Origin": "https://kanban.example",
        },
    ) as ws:
        # Valid human issue key + valid surrogate-free emoji req_id + valid cursor
        await ws.send_text(
            json.dumps(
                {
                    "op": "subscribe",
                    "req_id": "ok-\U0001f44d",
                    "channels": ["issue:KAN-1"],
                    "last_event_id": str(seq0),
                }
            )
        )
        ack = await ws.receive_json()
        assert ack == {
            "channels": ["issue:KAN-1"],
            "req_id": "ok-\U0001f44d",
            "type": "subscribe_ack",
        }

        ev = await ws.receive_json()
        assert ev["type"] == "event"
        assert ev["event_id"] == str(seq1)


@pytest.mark.asyncio
async def test_sec_rltime_006_rejects_unicode_digits_bigint_overflow_and_lone_surrogates(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2a: Superscript/non-ASCII digits, >64-bit ints, and JSON surrogates fail closed."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]

    app, hub = _build_ws_app(factory, session_service)
    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)

    # 1. Direct resolve_channel & OutboxReplayer defense against Unicode digits & BIGINT overflow
    async with factory.session(admin_ctx) as session:
        for hostile_chan in (
            "issue:KAN-\u00b2",
            "issue:KAN-\u0661\u0662\u0663",
            "issue:KAN-99999999999999999999999",
            f"issue:KAN-{MAX_PG_INT32 + 1}",
            f"issue:KAN-{MAX_PG_BIGINT}",
            "issue:KAN-0",
            "issue:\ud800",
        ):
            assert await hub.resolve_channel(session, ws_id, admin_id, hostile_chan) is None

        replayer = OutboxReplayer()
        for bad_cursor in (
            "\u00b2",
            "99999999999999999999999",
            str(MAX_PG_BIGINT + 1),
            "1_0",
            "\ud800",
            True,
        ):
            res = await replayer.replay_events(
                session,
                workspace_id=ws_id,
                principal_id=admin_id,
                channels=[f"issue:{fixtures['issue_id']}"],
                last_event_id=bad_cursor,
            )
            assert res.resync_required is True
            assert res.events == []

    # 2. WebSocket rejects JSON-escaped lone surrogates & raw surrogates without crashing loop
    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    async with AsyncWebSocketTestClient(
        app,
        headers={
            "Cookie": f"__Host-kb_session={admin_sess.cookie_val}",
            "Origin": "https://kanban.example",
        },
    ) as ws:
        # 2a. JSON-escaped lone surrogate in channel name
        await ws.send_text('{"op":"subscribe","req_id":"surr-1","channels":["issue:\\uD800"]}')
        err1 = await ws.receive_json()
        assert err1["type"] == "error"
        assert err1["code"] == "INVALID_UTF8_SURROGATE"
        assert err1["req_id"] == "surr-1"

        # 2b. JSON-escaped lone surrogate in req_id must NOT be echoed back
        await ws.send_text('{"op":"subscribe","req_id":"\\uDFFF","channels":["project:KAN"]}')
        err2 = await ws.receive_json()
        assert err2["type"] == "error"
        assert err2["code"] == "INVALID_UTF8_SURROGATE"
        assert "req_id" not in err2

        # 2c. Raw lone surrogate string delivered directly in ASGI text payload
        await ws.in_q.put({"text": '{"op":"ping","val":"\ud800"}', "type": "websocket.receive"})
        err3 = await ws.receive_json()
        assert err3["type"] == "error"
        assert err3["code"] == "INVALID_UTF8_SURROGATE"

        # 2d. Hostile superscript/overflow subscribe frames keep WS loop healthy
        await ws.send_text(
            json.dumps(
                {
                    "op": "subscribe",
                    "req_id": "bad-seq",
                    "channels": ["issue:KAN-\u00b2", "issue:KAN-99999999999999999999999"],
                    "last_event_id": "99999999999999999999999",
                }
            )
        )
        sub_err1 = await ws.receive_json()
        sub_err2 = await ws.receive_json()
        assert sub_err1["code"] == "NOT_FOUND"
        assert sub_err2["code"] == "NOT_FOUND"

        # 2e. Legitimate subscribe after hostile frames still succeeds cleanly
        await ws.send_text(
            json.dumps(
                {
                    "op": "subscribe",
                    "req_id": "after-hostile",
                    "channels": ["project:KAN"],
                    "last_event_id": str(MAX_PG_BIGINT),
                }
            )
        )
        ack = await ws.receive_json()
        assert ack["type"] == "subscribe_ack"
        assert ack["channels"] == ["project:KAN"]

    # 3. Surrogate mcp_session header rejected before registration
    closed_calls: list[tuple[int, str]] = []

    class SurrogateHeaderWebSocket:
        def __init__(self) -> None:
            self.app = app
            self.headers = {
                "cookie": f"__Host-kb_session={admin_sess.cookie_val}",
                "origin": "https://kanban.example",
                "x-kb-mcp-session": "bad-\ud800",
            }
            self.query_params: dict[str, str] = {}

        async def close(self, code: int = 1000, reason: str = "") -> None:
            closed_calls.append((code, reason))

    await handle_ws_connection(SurrogateHeaderWebSocket())  # type: ignore[arg-type]
    assert closed_calls == [(WS_CLOSE_UNAUTHENTICATED, "INVALID_UTF8_SURROGATE")]


@pytest.mark.asyncio
async def test_sec_rltime_006_sse_surrogate_rejection_and_zero_slot_leak(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2b & 4: /sse rejects lone surrogates (422) and never leaks connection slots."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]

    app, hub = build_realtime_test_app(factory, session_service)
    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )

    # 1. /sse rejects lone surrogates in query parameters / Last-Event-ID with 422 and 0 slots
    fake_req = SimpleNamespace(
        app=app,
        headers={"cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
        query_params={"channels": "issue:\ud800", "last_event_id": "0"},
    )
    resp = await handle_sse_endpoint(fake_req)  # type: ignore[arg-type]
    assert resp.status_code == 422
    assert json.loads(bytes(resp.body))["code"] == "INVALID_UTF8_SURROGATE"
    assert hub.active_connection_count == 0

    fake_req_cursor = SimpleNamespace(
        app=app,
        headers={
            "cookie": f"__Host-kb_session={admin_sess.cookie_val}",
            "last-event-id": "\udfff",
        },
        query_params={"channels": "project:KAN"},
    )
    resp_cursor = await handle_sse_endpoint(fake_req_cursor)  # type: ignore[arg-type]
    assert resp_cursor.status_code == 422
    assert json.loads(bytes(resp_cursor.body))["code"] == "INVALID_UTF8_SURROGATE"
    assert hub.active_connection_count == 0

    # 2. Simulate unhandled DB exception inside /sse channel resolution (>16 times):
    #    must unregister connection slot every time so valid /sse still connects!
    class PostAuthFailFactory:
        def __init__(self) -> None:
            self.calls = 0

        def session(self, ctx: RLSContext) -> Any:  # noqa: ANN401
            self.calls += 1
            if self.calls % 2 == 0:
                msg = "simulated post-register channel resolve failure"
                raise RuntimeError(msg)
            return factory.session(ctx)

    fail_app, fail_hub = _build_ws_app(factory, session_service)
    fail_app.state.session_factory = PostAuthFailFactory()
    for _ in range(20):
        with pytest.raises(RuntimeError, match="simulated post-register"):
            async with AsyncSSETestClient(
                fail_app,
                path="/sse?channels=project:KAN",
                headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
            ) as err_client:
                assert err_client.status_code == 500
        assert fail_hub.active_connection_count == 0

    # 3. After 20 post-register failures, a valid SSE connection succeeds (no slot leak!)
    fail_app.state.session_factory = factory
    async with AsyncSSETestClient(
        fail_app,
        path="/sse?channels=project:KAN",
        headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
    ) as ok_sse:
        assert ok_sse.status_code == 200
        assert fail_hub.active_connection_count == 1
    assert fail_hub.active_connection_count == 0


@pytest.mark.asyncio
async def test_sec_rltime_006_mode_parity_and_bigint_boundaries(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 3 & 4: Standalone/production parity and exact 32-bit/64-bit integer boundaries."""
    # Exact _parse_issue_sequence_id boundary checks (PostgreSQL int4 sequence_id)
    assert RealtimeHub._parse_issue_sequence_id("1") == 1  # noqa: SLF001
    assert RealtimeHub._parse_issue_sequence_id(str(MAX_PG_INT32)) == MAX_PG_INT32  # noqa: SLF001
    assert RealtimeHub._parse_issue_sequence_id(str(MAX_PG_INT32 + 1)) is None  # noqa: SLF001
    assert RealtimeHub._parse_issue_sequence_id(str(MAX_PG_BIGINT)) is None  # noqa: SLF001
    assert RealtimeHub._parse_issue_sequence_id("0") is None  # noqa: SLF001
    assert RealtimeHub._parse_issue_sequence_id("\u00b2") is None  # noqa: SLF001
    assert RealtimeHub._parse_issue_sequence_id("") is None  # noqa: SLF001

    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]

    # Standalone mode parity for WS + SSE
    app_std, _ = _build_ws_app(factory, session_service, mode="standalone")
    admin_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    async with AsyncWebSocketTestClient(
        app_std,
        headers={
            "Cookie": f"__Host-kb_session={admin_sess.cookie_val}",
            "Origin": "http://localhost:5173",
        },
    ) as ws:
        await ws.send_text(
            json.dumps(
                {
                    "op": "subscribe",
                    "req_id": "std-edge",
                    "channels": [
                        "issue:KAN-1",
                        f"issue:KAN-{MAX_PG_INT32}",
                        f"issue:KAN-{MAX_PG_BIGINT}",
                    ],
                    "last_event_id": str(MAX_PG_BIGINT),
                }
            )
        )
        err_max32 = await ws.receive_json()
        err_max64 = await ws.receive_json()
        assert err_max32["code"] == "NOT_FOUND"
        assert err_max64["code"] == "NOT_FOUND"
        ack = await ws.receive_json()
        assert ack["type"] == "subscribe_ack"
        assert ack["channels"] == ["issue:KAN-1"]

    async with AsyncSSETestClient(
        app_std,
        path=f"/sse?channels=issue:KAN-1,issue:KAN-0&last_event_id={MAX_PG_BIGINT}",
        headers={"Cookie": f"__Host-kb_session={admin_sess.cookie_val}"},
    ) as sse:
        assert sse.status_code == 200
