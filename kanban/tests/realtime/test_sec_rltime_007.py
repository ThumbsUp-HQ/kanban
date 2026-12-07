# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security tests for SEC-RLTIME-007 (KAN-645).

Covers:
1. Authorized happy-path non-regression: active WS/SSE connections remain connected after
   background session recheck, HTTP resolve_session continues sliding idle expiry, and
   workspace-matching security events close connections promptly.
2. Exploit / bypass closure (`CWE-613`):
   - `_session_recheck_loop` uses non-sliding `check_session_readonly` so idle WebSocket/SSE
     connections do NOT extend `last_seen_at` or `idle_expires_at`, and closes sockets once
     `idle_expires_at` elapses.
   - Deactivated principals (`principals.status = 'DISABLED'`) are evicted by both
     `_session_recheck_loop` and `SessionService.resolve_session` even without outbox delivery.
   - `handle_security_event` safely ignores malformed/non-UUID/surrogate payloads and scopes
     both `principal_id` and `session_id` revocations strictly to `envelope.workspace_id`.
3. Environment & mode compatibility parity (WS & SSE connections, missing token_sha256).
4. Resource, concurrency & per-connection error isolation under SAVEPOINT `kanban_app` RLS.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from database.outbox.broker import OutboxEnvelope
from database.session import RLSContext, RLSSessionFactory
from kanban.realtime.hub import (
    WS_CLOSE_UNAUTHENTICATED,
    RealtimeHub,
    SSEConnection,
    WebSocketConnection,
)
from kanban.tests.realtime.conftest import (
    create_auth_session,
    create_realtime_test_fixtures,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.auth.sessions.service import SessionService


class _RecordingWebSocket:
    """In-memory WebSocket double recording sent text and close frame."""

    def __init__(self) -> None:
        self.sent_texts: list[str] = []
        self.closed_code: int | None = None
        self.closed_reason: str | None = None
        self.is_closed: bool = False

    async def accept(self) -> None:
        return

    async def send_text(self, text_payload: str) -> None:
        self.sent_texts.append(text_payload)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed_code = code
        self.closed_reason = reason
        self.is_closed = True


def _token_sha(issued_cookie_token: bytes) -> bytes:
    """Compute SHA-256 digest matching sessions.token_sha256."""
    return hashlib.sha256(issued_cookie_token).digest()


def _ws_closed(sock: _RecordingWebSocket) -> bool:
    """Read WebSocket double closed flag without literal-type narrowing."""
    return sock.is_closed


async def _exec_sys(
    engine: AsyncEngine,
    sql: str,
    params: dict[str, Any],
) -> None:
    """Execute privileged SQL directly via AsyncEngine transaction for fixture state setup."""
    async with engine.begin() as conn:
        await conn.execute(text(sql), params)


async def _fetch_session_timestamps(
    engine: AsyncEngine,
    session_id: uuid.UUID,
) -> tuple[datetime, datetime]:
    """Fetch (last_seen_at, idle_expires_at) directly from sessions table."""
    async with engine.begin() as conn:
        row = (
            await conn.execute(
                text("SELECT last_seen_at, idle_expires_at FROM sessions WHERE id = :sid"),
                {"sid": session_id},
            )
        ).first()
        assert row is not None
        return row[0], row[1]


def _make_ws_conn(
    ws_id: uuid.UUID,
    principal_id: uuid.UUID,
    session_id: uuid.UUID,
    token_sha256: bytes | None = None,
    subscribed_channels: set[str] | None = None,
) -> tuple[WebSocketConnection, _RecordingWebSocket]:
    """Build a WebSocketConnection paired with a RecordingWebSocket double."""
    sock = _RecordingWebSocket()
    conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=sock,  # type: ignore[arg-type]
        workspace_id=ws_id,
        principal_id=principal_id,
        session_id=session_id,
        token_sha256=token_sha256,
        subscribed_channels=subscribed_channels or set(),
    )
    return conn, sock


@pytest.mark.asyncio
async def test_sec_rltime_007_authorized_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 1: Authorized connections stay open on recheck; active HTTP calls still slide idle."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]

    issued = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    tok_sha = _token_sha(issued.token)

    stale_seen = datetime.now(UTC) - timedelta(seconds=120)
    await _exec_sys(
        pg_worker_db,
        "UPDATE sessions SET last_seen_at = :seen WHERE id = :sid",
        {"seen": stale_seen, "sid": issued.session_id},
    )

    hub = RealtimeHub(session_factory=factory, session_service=session_service)
    conn, mock_ws = _make_ws_conn(
        ws_id,
        admin_id,
        issued.session_id,
        tok_sha,
        {f"workspace:{ws_id}"},
    )
    assert await hub.register_connection(conn) is True

    try:
        # 1. Background session recheck leaves active user connected WITHOUT sliding idle timeout
        await hub.run_session_recheck_tick()
        assert not _ws_closed(mock_ws)
        assert hub.get_connection(conn.id) is conn

        seen_after, idle_after = await _fetch_session_timestamps(pg_worker_db, issued.session_id)
        assert seen_after == stale_seen
        assert idle_after == issued.idle_expires_at

        # 2. Normal HTTP SessionService.resolve_session still slides last_seen_at & idle_expires_at,
        # and AAL2 touch/drop RPCs keep check_session_readonly non-sliding.
        ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
        async with factory.session(ctx) as db_sess:
            resolved = await session_service.resolve_session(db_sess, tok_sha)
            assert resolved is not None
            assert resolved.last_seen_at > stale_seen
            assert resolved.idle_expires_at > issued.idle_expires_at

            elevated = await session_service.elevate_aal(
                db_sess, old_session_id=issued.session_id, new_aal=2
            )
            elevated_sha = _token_sha(elevated.token)
            conn.token_sha256 = elevated_sha
            conn.session_id = elevated.session_id

            aal2_ok, aal2_exp = await session_service.touch_aal2(
                db_sess, elevated.session_id, force=True
            )
            assert aal2_ok is True
            assert aal2_exp is not None
            missing_ok, missing_exp = await session_service.touch_aal2(db_sess, uuid.uuid4())
            assert missing_ok is False
            assert missing_exp is None
            assert await session_service.drop_aal2(db_sess, elevated.session_id) is True

            readonly_elev = await session_service.check_session_readonly(db_sess, elevated_sha)
            assert readonly_elev is not None
            assert readonly_elev.aal_level == 1

            # Verify resolve_session returns None for nonexistent token
            assert await session_service.resolve_session(db_sess, b"\x00" * 32) is None

        # 3. Same-workspace security.principal_deactivated still closes matching connection cleanly
        await hub.handle_security_event(
            OutboxEnvelope(
                id=uuid.uuid4(),
                seq=1,
                workspace_id=ws_id,
                project_id=None,
                object_id=None,
                topic="security.principal_deactivated",
                payload={"principal_id": str(admin_id)},
                created_at=datetime.now(UTC),
            )
        )
        assert _ws_closed(mock_ws)
        assert mock_ws.closed_code == WS_CLOSE_UNAUTHENTICATED
        assert mock_ws.closed_reason == "SESSION_REVOKED"
        assert hub.get_connection(conn.id) is None
    finally:
        await hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
async def test_sec_rltime_007_idle_expiry_and_disabled_principal_eviction(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 2a: Idle sessions expire on schedule and deactivated principals are evicted."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]

    idle_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    idle_sha = _token_sha(idle_sess.token)
    old_seen = datetime.now(UTC) - timedelta(minutes=5)
    tight_idle_exp = datetime.now(UTC) + timedelta(minutes=2)
    await _exec_sys(
        pg_worker_db,
        "UPDATE sessions SET last_seen_at = :seen, idle_expires_at = :exp WHERE id = :sid",
        {"seen": old_seen, "exp": tight_idle_exp, "sid": idle_sess.session_id},
    )

    maya_sess = await create_auth_session(
        factory, session_service, principal_id=maya_id, workspace_id=ws_id
    )
    maya_sha = _token_sha(maya_sess.token)

    hub = RealtimeHub(session_factory=factory, session_service=session_service)
    conn_idle, ws_idle = _make_ws_conn(ws_id, admin_id, idle_sess.session_id, idle_sha)
    conn_maya, ws_maya = _make_ws_conn(ws_id, maya_id, maya_sess.session_id, maya_sha)
    await hub.register_connection(conn_idle)
    await hub.register_connection(conn_maya)

    try:
        for _ in range(3):
            await hub.run_session_recheck_tick()

        seen_now, idle_now = await _fetch_session_timestamps(pg_worker_db, idle_sess.session_id)
        assert seen_now == old_seen
        assert idle_now == tight_idle_exp
        assert not _ws_closed(ws_idle)

        # Deactivate Maya directly in principals WITHOUT emitting outbox event
        await _exec_sys(
            pg_worker_db,
            "UPDATE principals SET status = 'DISABLED' WHERE id = :pid",
            {"pid": maya_id},
        )
        await _exec_sys(
            pg_worker_db,
            "UPDATE sessions SET idle_expires_at = :past WHERE id = :sid",
            {"past": datetime.now(UTC) - timedelta(seconds=1), "sid": idle_sess.session_id},
        )

        await hub.run_session_recheck_tick()
        assert _ws_closed(ws_idle)
        assert ws_idle.closed_code == WS_CLOSE_UNAUTHENTICATED
        assert ws_idle.closed_reason == "SESSION_EXPIRED"
        assert hub.get_connection(conn_idle.id) is None

        assert _ws_closed(ws_maya)
        assert ws_maya.closed_code == WS_CLOSE_UNAUTHENTICATED
        assert ws_maya.closed_reason == "SESSION_EXPIRED"
        assert hub.get_connection(conn_maya.id) is None

        ctx = RLSContext(principal_id=maya_id, workspace_id=ws_id, aal_level=1)
        async with factory.session(ctx) as db_sess:
            assert await session_service.resolve_session(db_sess, maya_sha) is None
            assert await session_service.check_session_readonly(db_sess, maya_sha) is None
    finally:
        await hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
async def test_sec_rltime_007_security_event_uuid_and_workspace_scoping() -> None:
    """Case 2b: handle_security_event ignores malformed IDs and scopes to workspace_id."""
    ws_id = uuid.uuid4()
    other_ws_id = uuid.uuid4()
    principal_id = uuid.uuid4()
    session_id = uuid.uuid4()

    hub = RealtimeHub()
    conn, sock = _make_ws_conn(ws_id, principal_id, session_id)
    await hub.register_connection(conn)

    try:
        for bad_payload in (
            {"principal_id": "not-a-uuid", "session_id": True},
            {"principal_id": 12345, "session_id": "\ud800"},
            {},
        ):
            await hub.handle_security_event(
                OutboxEnvelope(
                    id=uuid.uuid4(),
                    seq=2,
                    workspace_id=ws_id,
                    project_id=None,
                    object_id=None,
                    topic="security.principal_deactivated",
                    payload=bad_payload,
                    created_at=datetime.now(UTC),
                )
            )

        for cross_payload in (
            {"principal_id": str(principal_id)},
            {"session_id": str(session_id)},
        ):
            await hub.handle_security_event(
                OutboxEnvelope(
                    id=uuid.uuid4(),
                    seq=3,
                    workspace_id=other_ws_id,
                    project_id=None,
                    object_id=None,
                    topic="security.principal_deactivated",
                    payload=cross_payload,
                    created_at=datetime.now(UTC),
                )
            )

        assert not _ws_closed(sock)
        assert hub.get_connection(conn.id) is conn

        # UUID instance accepted when workspace_id matches
        await hub.handle_security_event(
            OutboxEnvelope(
                id=uuid.uuid4(),
                seq=4,
                workspace_id=ws_id,
                project_id=None,
                object_id=None,
                topic="security.session_revoked",
                payload={"session_id": session_id},
                created_at=datetime.now(UTC),
            )
        )
        assert _ws_closed(sock)
        assert sock.closed_code == WS_CLOSE_UNAUTHENTICATED
        assert hub.get_connection(conn.id) is None
    finally:
        await hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
async def test_sec_rltime_007_mode_parity_sse_and_optional_token_handling(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 3: SSE connections enforce non-sliding recheck, mfa_pending eviction, and no-token."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]

    active_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    mfa_ctx = RLSContext(principal_id=maya_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(mfa_ctx) as db_sess:
        mfa_sess = await session_service.create_after_login(
            db_sess,
            principal_id=maya_id,
            workspace_id=ws_id,
            aal_level=1,
            mfa_pending=True,
        )

    hub = RealtimeHub(session_factory=factory, session_service=session_service)
    sse_active = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=admin_id,
        session_id=active_sess.session_id,
        token_sha256=_token_sha(active_sess.token),
    )
    sse_mfa = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=maya_id,
        session_id=mfa_sess.session_id,
        token_sha256=_token_sha(mfa_sess.token),
    )
    conn_tokenless, _ = _make_ws_conn(ws_id, admin_id, uuid.uuid4(), token_sha256=None)
    await hub.register_connection(sse_active)
    await hub.register_connection(sse_mfa)
    await hub.register_connection(conn_tokenless)

    try:
        # Unconfigured hub returns cleanly without mutating connections
        unconfigured_hub = RealtimeHub()
        await unconfigured_hub.register_connection(conn_tokenless)
        await unconfigured_hub.run_session_recheck_tick()
        assert unconfigured_hub.get_connection(conn_tokenless.id) is conn_tokenless
        await unconfigured_hub.drain(timeout_seconds=0.1)

        await hub.run_session_recheck_tick()

        assert hub.get_connection(sse_active.id) is sse_active
        assert sse_active.queue.empty()
        assert hub.get_connection(conn_tokenless.id) is conn_tokenless

        assert hub.get_connection(sse_mfa.id) is None
        assert sse_mfa.queue.get_nowait() is None
    finally:
        await hub.drain(timeout_seconds=0.2)


@pytest.mark.asyncio
async def test_sec_rltime_007_per_connection_error_isolation_and_boundaries(
    pg_worker_db: AsyncEngine,
    session_service: SessionService,
) -> None:
    """Case 4: Recheck loop isolates per-connection errors and enforces workspace boundaries."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]

    good_sess = await create_auth_session(
        factory, session_service, principal_id=admin_id, workspace_id=ws_id
    )
    exp_sess = await create_auth_session(
        factory, session_service, principal_id=maya_id, workspace_id=ws_id
    )
    await _exec_sys(
        pg_worker_db,
        "UPDATE sessions SET revoked_at = clock_timestamp() WHERE id = :sid",
        {"sid": exp_sess.session_id},
    )

    bad_tok = b"\xff" * 32

    class _SelectiveErrorSessionService:
        def __init__(self, real: SessionService) -> None:
            self._real = real

        async def check_session_readonly(
            self,
            session: AsyncSession,
            token_sha256: bytes,
        ) -> Any:  # noqa: ANN401
            if token_sha256 == bad_tok:
                err_msg = "simulated per-connection DB failure"
                raise RuntimeError(err_msg)
            return await self._real.check_session_readonly(session, token_sha256)

    hub = RealtimeHub(
        session_factory=factory,
        session_service=_SelectiveErrorSessionService(session_service),  # type: ignore[arg-type]
    )
    conn_good, ws_good = _make_ws_conn(
        ws_id, admin_id, good_sess.session_id, _token_sha(good_sess.token)
    )
    conn_err, ws_err = _make_ws_conn(ws_id, admin_id, uuid.uuid4(), bad_tok)
    conn_revoked, ws_revoked = _make_ws_conn(
        ws_id, maya_id, exp_sess.session_id, _token_sha(exp_sess.token)
    )
    conn_mismatch, ws_mismatch = _make_ws_conn(
        uuid.uuid4(), admin_id, good_sess.session_id, _token_sha(good_sess.token)
    )

    for c in (conn_err, conn_good, conn_revoked, conn_mismatch):
        await hub.register_connection(c)

    try:
        await hub.run_session_recheck_tick()
        assert ws_good.is_closed is False
        assert hub.get_connection(conn_good.id) is conn_good
        assert ws_err.is_closed is False
        assert hub.get_connection(conn_err.id) is conn_err
        assert ws_revoked.is_closed is True
        assert ws_revoked.closed_code == WS_CLOSE_UNAUTHENTICATED
        assert hub.get_connection(conn_revoked.id) is None
        assert ws_mismatch.is_closed is True
        assert ws_mismatch.closed_code == WS_CLOSE_UNAUTHENTICATED
        assert hub.get_connection(conn_mismatch.id) is None

        # CancelledError from check_session_readonly propagates through start() / background loop
        class _CancellingService:
            async def check_session_readonly(self, _session: object, _token_sha256: bytes) -> None:
                raise asyncio.CancelledError

        cancel_hub = RealtimeHub(
            session_factory=factory,
            session_service=_CancellingService(),  # type: ignore[arg-type]
            session_check_interval_s=0.01,
        )
        await cancel_hub.register_connection(conn_good)
        await cancel_hub.start()
        await asyncio.sleep(0.03)
        await cancel_hub.drain(timeout_seconds=0.1)
    finally:
        await hub.drain(timeout_seconds=0.2)
