# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-RBAC-006 (KAN-739): admin diagnostics isolation."""

from __future__ import annotations

import asyncio
import uuid
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import asyncpg  # type: ignore[import-untyped]
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from database.session import RLSContext, RLSSessionFactory
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.api.request_id import RequestIdMiddleware
from kanban.api.v1 import build_v1_router
from kanban.api.v1.admin.diagnostics import (
    _REALTIME_PROBE_MAX_CONCURRENT,
    _inspect_alembic_heads,
    _run_pg_notify_probe,
)
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    CsrfMiddleware,
)
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.security.keys import KeyMaterial
from kanban.settings import Settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


def _build_test_key_material() -> KeyMaterial:
    return KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="kek-v1",
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )


async def _provision_user(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    email: str,
    display_name: str,
    role: str,
) -> uuid.UUID:
    scope_type = "server" if role == "SERVER_ADMIN" else "workspace"
    principal_id = uuid.uuid4()
    await session.execute(
        text(
            "SELECT register_object('user'::object_kind, :ws_id, NULL, :ckey, :title, :u_id, :u_id)"
        ),
        {
            "ws_id": workspace_id,
            "ckey": f"usr-{principal_id.hex}",
            "title": display_name,
            "u_id": principal_id,
        },
    )
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws_id, :display_name, 'ACTIVE')"
        ),
        {"id": principal_id, "ws_id": workspace_id, "display_name": display_name},
    )
    await session.execute(
        text(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES (:id, 'user', 'USER', :ws_id, :email)"
        ),
        {"id": principal_id, "ws_id": workspace_id, "email": email},
    )
    await session.execute(
        text(
            "INSERT INTO role_bindings "
            "(id, workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:id, :ws_id, :p_id, :role, :scope_type, NULL)"
        ),
        {
            "id": uuid.uuid4(),
            "ws_id": workspace_id,
            "p_id": principal_id,
            "role": role,
            "scope_type": scope_type,
        },
    )
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {"p_id": principal_id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x02" * 32},
    )
    totp_row = (
        (
            await session.execute(
                text("SELECT id FROM totp_factors WHERE principal_id = :p_id"),
                {"p_id": principal_id},
            )
        )
        .mappings()
        .first()
    )
    if totp_row:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": totp_row["id"]},
        )
    return principal_id


async def _setup_multi_tenant_diag_env(
    pg_worker_db: AsyncEngine,
    *,
    hub_snapshot: dict[str, object] | None = None,
) -> tuple[
    FastAPI,
    RLSSessionFactory,
    SessionService,
    uuid.UUID,
    uuid.UUID,
    uuid.UUID,
    uuid.UUID,
    uuid.UUID,
]:
    """Provision two workspaces, SERVER_ADMIN, two WORKSPACE_ADMINs, and an App."""
    factory = RLSSessionFactory(pg_worker_db)
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)

    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()

    async with factory.session(anon_ctx) as sess:
        await _insert_workspace(sess, ws_a, "Tenant A")
        await _insert_workspace(sess, ws_b, "Tenant B")
        server_admin_id = await _provision_user(
            sess,
            ws_a,
            f"sa-{ws_a.hex[:6]}@example.com",
            "Server Admin",
            "SERVER_ADMIN",
        )
        ws_a_admin_id = await _provision_user(
            sess,
            ws_a,
            f"wa-{ws_a.hex[:6]}@example.com",
            "Tenant A Admin",
            "WORKSPACE_ADMIN",
        )
        ws_b_admin_id = await _provision_user(
            sess,
            ws_b,
            f"wb-{ws_b.hex[:6]}@example.com",
            "Tenant B Admin",
            "WORKSPACE_ADMIN",
        )
        await sess.commit()

    km = _build_test_key_material()
    session_service = SessionService(km.session_hmac_key)
    cookie_resolver = SessionCookieResolver(session_service, factory)

    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(CsrfMiddleware, session_hmac_key=km.session_hmac_key)
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.include_router(build_v1_router(), prefix="/api/v1")

    app.state.session_factory = factory
    app.state.principal_resolver = cookie_resolver
    app.state.session_service = session_service
    app.state.key_material = km
    app.state.engine = pg_worker_db
    app.state.settings = Settings(
        deployment_mode="production",
        public_base_url="https://kanban.example",
        database_url=pg_worker_db.url.render_as_string(hide_password=False),
    )

    mock_hub = MagicMock()
    mock_hub.get_diagnostics_snapshot.return_value = hub_snapshot or {
        "hub_running": True,
        "hub_draining": False,
        "broker_listener_connected": True,
        "broker_publisher_connected": True,
        "active_connections_total": 10,
        "ws_connections": 8,
        "sse_connections": 2,
        "workspace_connections": {str(ws_a): 3, str(ws_b): 7},
        "heartbeat_interval_s": 25.0,
        "session_recheck_interval_s": 60.0,
        "replay_retention_minutes": 60,
        "background_tasks": {
            "listener_alive": True,
            "ping_alive": True,
            "session_check_alive": True,
        },
    }
    app.state.realtime_hub = mock_hub

    return (
        app,
        factory,
        session_service,
        ws_a,
        ws_b,
        server_admin_id,
        ws_a_admin_id,
        ws_b_admin_id,
    )


async def _insert_workspace(session: AsyncSession, ws_id: uuid.UUID, name: str) -> None:
    """Insert a minimal workspace row."""
    await session.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
        {"id": ws_id, "slug": f"ws-{ws_id.hex[:10]}", "name": name},
    )


async def _set_aal2_cookies(
    client: httpx.AsyncClient,
    factory: RLSSessionFactory,
    session_service: SessionService,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
) -> None:
    await _set_session_cookies(
        client,
        factory,
        session_service,
        (principal_id, workspace_id, 2),
    )


async def _set_session_cookies(
    client: httpx.AsyncClient,
    factory: RLSSessionFactory,
    session_service: SessionService,
    identity: tuple[uuid.UUID, uuid.UUID, int],
) -> None:
    principal_id, workspace_id, aal_level = identity
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with factory.session(anon_ctx) as sess:
        created = await session_service.create_after_login(
            sess,
            principal_id=principal_id,
            workspace_id=workspace_id,
            aal_level=aal_level,
            mfa_pending=False,
        )
        await sess.commit()
    client.cookies.set(SESSION_COOKIE_NAME, created.cookie_val)
    client.cookies.set(CSRF_COOKIE_NAME, created.csrf_token)
    client.headers[CSRF_HEADER_NAME] = created.csrf_token


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_1_server_admin_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
) -> None:
    """Authorized SERVER_ADMIN sees full multi-tenant realtime telemetry and runs pooled probe."""
    (
        app,
        factory,
        session_service,
        ws_a,
        ws_b,
        server_admin_id,
        _,
        _,
    ) = await _setup_multi_tenant_diag_env(pg_worker_db)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _set_aal2_cookies(
            client,
            factory,
            session_service,
            principal_id=server_admin_id,
            workspace_id=ws_a,
        )

        res = await client.get("/api/v1/admin/diagnostics")
        assert res.status_code == 200
        body = res.json()

        assert body["realtime"]["active_connections_total"] == 10
        assert body["realtime"]["ws_connections"] == 8
        assert body["realtime"]["sse_connections"] == 2
        assert body["realtime"]["workspace_connections"] == {str(ws_a): 3, str(ws_b): 7}
        assert body["subsystems"]["realtime_hub_outbox"]["details"]["active_connections"] == 10
        assert body["database"]["alembic_head_current"] is True

        probe_res = await client.post("/api/v1/admin/diagnostics/probes/realtime")
        assert probe_res.status_code == 200
        probe_body = probe_res.json()
        assert probe_body["success"] is True
        assert probe_body["notify_rtt_ms"] is not None
        assert probe_body["channel"].startswith("kb_diag_")


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2_cross_tenant_isolation_probe_restriction_and_fail_closed_alembic(
    pg_worker_db: AsyncEngine,
) -> None:
    """SEC-RBAC-006: isolate tenant workspace_connections, lock probe, fail closed alembic."""
    (
        app,
        factory,
        session_service,
        ws_a,
        ws_b,
        _,
        ws_a_admin_id,
        ws_b_admin_id,
    ) = await _setup_multi_tenant_diag_env(pg_worker_db)

    ws_empty = uuid.uuid4()
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with factory.session(anon_ctx) as sess:
        await _insert_workspace(sess, ws_empty, "Tenant Empty")
        ws_empty_admin_id = await _provision_user(
            sess,
            ws_empty,
            f"wc-{ws_empty.hex[:6]}@example.com",
            "Tenant Empty Admin",
            "WORKSPACE_ADMIN",
        )
        await sess.commit()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Tenant A WORKSPACE_ADMIN only sees Tenant A connections (no Tenant B leak)
        await _set_aal2_cookies(
            client,
            factory,
            session_service,
            principal_id=ws_a_admin_id,
            workspace_id=ws_a,
        )
        res_a = await client.get("/api/v1/admin/diagnostics")
        assert res_a.status_code == 200
        body_a = res_a.json()
        assert body_a["realtime"]["workspace_connections"] == {str(ws_a): 3}
        assert str(ws_b) not in res_a.text
        assert body_a["realtime"]["active_connections_total"] == 3
        assert body_a["realtime"]["ws_connections"] == 0
        assert body_a["realtime"]["sse_connections"] == 0
        assert body_a["subsystems"]["realtime_hub_outbox"]["details"]["active_connections"] == 3

        # 2. Tenant B WORKSPACE_ADMIN only sees Tenant B connections
        await _set_aal2_cookies(
            client,
            factory,
            session_service,
            principal_id=ws_b_admin_id,
            workspace_id=ws_b,
        )
        res_b = await client.get("/api/v1/admin/diagnostics")
        assert res_b.status_code == 200
        body_b = res_b.json()
        assert body_b["realtime"]["workspace_connections"] == {str(ws_b): 7}
        assert str(ws_a) not in res_b.text
        assert body_b["realtime"]["active_connections_total"] == 7

        # 3. Empty workspace WORKSPACE_ADMIN sees {} and 0
        await _set_aal2_cookies(
            client,
            factory,
            session_service,
            principal_id=ws_empty_admin_id,
            workspace_id=ws_empty,
        )
        res_c = await client.get("/api/v1/admin/diagnostics")
        assert res_c.status_code == 200
        body_c = res_c.json()
        assert body_c["realtime"]["workspace_connections"] == {}
        assert body_c["realtime"]["active_connections_total"] == 0

        # 4. WORKSPACE_ADMIN cannot trigger POST /probes/realtime -> 403
        res_probe_forbidden = await client.post("/api/v1/admin/diagnostics/probes/realtime")
        assert res_probe_forbidden.status_code == 403
        assert res_probe_forbidden.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 5. _inspect_alembic_heads fails closed on DB exception AND empty db_heads
    err_session = AsyncMock()
    err_session.execute.side_effect = RuntimeError("DB failure")
    is_curr_err, _, _ = await _inspect_alembic_heads(err_session)
    assert is_curr_err is False

    empty_session = AsyncMock()
    empty_result = MagicMock()
    empty_result.fetchall.return_value = []
    empty_session.execute.return_value = empty_result
    is_curr_empty, code_heads, db_heads = await _inspect_alembic_heads(empty_session)
    assert is_curr_empty is False
    assert isinstance(code_heads, list)
    assert db_heads == []


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_3_environment_mode_parity_synthetic_and_fallback_dsn(
    pg_worker_db: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Synthetic standalone mode and fallback asyncpg.connect with timeout work cleanly."""
    (
        app,
        factory,
        session_service,
        ws_a,
        _,
        server_admin_id,
        _,
        _,
    ) = await _setup_multi_tenant_diag_env(pg_worker_db)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. AAL1 SERVER_ADMIN rejected fail-closed on /probes/realtime
        await _set_session_cookies(
            client,
            factory,
            session_service,
            (server_admin_id, ws_a, 1),
        )
        res_aal1 = await client.post("/api/v1/admin/diagnostics/probes/realtime")
        assert res_aal1.status_code == 403
        assert res_aal1.json()["code"] in ("AAL2_REQUIRED", "MFA_ENROLLMENT_REQUIRED")

        # 2. Standalone/synthetic mode (no database_url) succeeds deterministically
        await _set_aal2_cookies(
            client,
            factory,
            session_service,
            principal_id=server_admin_id,
            workspace_id=ws_a,
        )
        monkeypatch.delenv("DATABASE_URL", raising=False)
        app.state.settings = Settings(database_url=None, public_base_url="https://kanban.example")
        res_synth = await client.post("/api/v1/admin/diagnostics/probes/realtime")
        assert res_synth.status_code == 200
        assert res_synth.json()["success"] is True
        assert res_synth.json()["notify_rtt_ms"] == 0.85

        # 3. Direct fallback path: failure & bounded timeout + clean success/close
        with patch.object(asyncpg, "connect", side_effect=OSError("Connection refused")) as m_conn:
            rtt_fail = await _run_pg_notify_probe(
                None,
                "postgresql://kanban_test@localhost/postgres",
                "kb_diag_fallback",
            )
            assert rtt_fail is None
            m_conn.assert_awaited_once()
            _, kwargs = m_conn.call_args
            assert kwargs.get("timeout") == 2.0

        listeners: dict[str, object] = {}
        mock_conn = AsyncMock()
        mock_conn.is_closed = MagicMock(return_value=False)

        async def _add_listener(ch: str, cb: object) -> None:
            listeners[ch] = cb

        async def _execute_notify(_sql: str, ch: str, payload: str) -> None:
            cb = listeners.get(ch)
            if callable(cb):
                cb(mock_conn, 1, ch, payload)

        mock_conn.add_listener.side_effect = _add_listener
        mock_conn.execute.side_effect = _execute_notify
        with patch.object(asyncpg, "connect", return_value=mock_conn):
            rtt_ok = await _run_pg_notify_probe(
                None,
                "postgresql://kanban_test@localhost/postgres",
                "kb_diag_fallback_ok",
            )
            assert rtt_ok is not None
            assert rtt_ok >= 0.0
            mock_conn.remove_listener.assert_awaited_once()
            mock_conn.close.assert_awaited_once()


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_4_realtime_probe_concurrency_cap_and_timeout_bounds(
    pg_worker_db: AsyncEngine,
) -> None:
    """Concurrent /probes/realtime requests beyond cap fail closed with 429 and release cleanly."""
    wide_engine = create_async_engine(
        pg_worker_db.url.render_as_string(hide_password=False),
        pool_size=6,
        max_overflow=0,
    )
    try:
        (
            app,
            factory,
            session_service,
            ws_a,
            _,
            server_admin_id,
            _,
            _,
        ) = await _setup_multi_tenant_diag_env(wide_engine)

        entered = asyncio.Event()
        release_gate = asyncio.Event()
        in_flight = 0

        async def _slow_probe(_engine: object, _dsn: str, _channel: str) -> float:
            nonlocal in_flight
            in_flight += 1
            if in_flight >= _REALTIME_PROBE_MAX_CONCURRENT:
                entered.set()
            try:
                await release_gate.wait()
                return 1.25
            finally:
                in_flight -= 1

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await _set_aal2_cookies(
                client,
                factory,
                session_service,
                principal_id=server_admin_id,
                workspace_id=ws_a,
            )

            with patch(
                "kanban.api.v1.admin.diagnostics._run_pg_notify_probe", side_effect=_slow_probe
            ):
                # Occupy all permitted probe slots concurrently
                held_tasks = [
                    asyncio.create_task(client.post("/api/v1/admin/diagnostics/probes/realtime"))
                    for _ in range(_REALTIME_PROBE_MAX_CONCURRENT)
                ]
                await asyncio.wait_for(entered.wait(), timeout=2.0)

                # Excess concurrent request hits concurrency cap and fails closed with 429
                res_excess = await client.post("/api/v1/admin/diagnostics/probes/realtime")
                assert res_excess.status_code == 429
                assert res_excess.json()["code"] == "PROBE_CONCURRENCY_LIMIT"

                # Release in-flight probes and confirm clean completion
                release_gate.set()
                held_responses = await asyncio.gather(*held_tasks)
                for resp in held_responses:
                    assert resp.status_code == 200
                    assert resp.json()["success"] is True

            # Semaphore permits are fully restored after release
            res_after = await client.post("/api/v1/admin/diagnostics/probes/realtime")
            assert res_after.status_code == 200
            assert res_after.json()["success"] is True
    finally:
        await wide_engine.dispose()
