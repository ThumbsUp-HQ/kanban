# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Integration tests for truthful cross-workspace Admin Diagnostics realtime telemetry (KAN-864)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from database.outbox.relay import OutboxRelay
from database.session import RLSContext, RLSSessionFactory
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.api.request_id import RequestIdMiddleware
from kanban.api.v1 import build_v1_router
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, CsrfMiddleware
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.realtime.hub import RealtimeHub
from kanban.security.keys import KeyMaterial
from kanban.settings import Settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

pytestmark = pytest.mark.committed_db


async def _provision_user(
    session: AsyncSession,
    *,
    ws_id: uuid.UUID,
    role: str | None,
    display_name: str,
) -> uuid.UUID:
    uid = uuid.uuid4()
    await session.execute(
        text("SELECT register_object('user'::object_kind, :ws, NULL, :ck, :title, :uid, :uid)"),
        {"ws": ws_id, "ck": f"usr-{uid.hex}", "title": display_name, "uid": uid},
    )
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws, :name, 'ACTIVE')"
        ),
        {"id": uid, "ws": ws_id, "name": display_name},
    )
    await session.execute(
        text(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES (:id, 'user', 'USER', :ws, :email)"
        ),
        {"id": uid, "ws": ws_id, "email": f"{uid.hex[:8]}@example.com"},
    )
    if role is not None:
        await session.execute(
            text(
                "INSERT INTO role_bindings "
                "(id, workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:id, :ws, :uid, :role, :scope, NULL)"
            ),
            {
                "id": uuid.uuid4(),
                "ws": ws_id,
                "uid": uid,
                "role": role,
                "scope": "server" if role == "SERVER_ADMIN" else "workspace",
            },
        )
        await session.execute(
            text(
                "INSERT INTO local_admin_credentials (principal_id, username, password_hash) "
                "VALUES (:p_id, :username, '$argon2id$fake')"
            ),
            {"p_id": uid, "username": f"adm-{uid.hex[:10]}"},
        )
        await session.execute(
            text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
            {"p_id": uid, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x02" * 32},
        )
        totp_row = (
            (
                await session.execute(
                    text("SELECT id FROM totp_factors WHERE principal_id = :p_id"),
                    {"p_id": uid},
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
    return uid


async def _seed_workspaces_and_outbox(
    pg_worker_db: AsyncEngine,
    factory: RLSSessionFactory,
) -> dict[str, uuid.UUID]:
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with factory.session(anon_ctx) as sess:
        for wid, name in ((ws_a, "WS A"), (ws_b, "WS B")):
            await sess.execute(
                text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
                {"id": wid, "slug": f"diag-rt-{wid.hex[:8]}", "name": name},
            )
        sa_id = await _provision_user(sess, ws_id=ws_a, role="SERVER_ADMIN", display_name="SA")
        wa_a_id = await _provision_user(sess, ws_id=ws_a, role="WORKSPACE_ADMIN", display_name="WA")
        wb_id = await _provision_user(sess, ws_id=ws_b, role="WORKSPACE_ADMIN", display_name="WB")
        mem_id = await _provision_user(sess, ws_id=ws_a, role=None, display_name="Member")
        await sess.commit()

    async with pg_worker_db.begin() as conn:
        for idx in range(2):
            await conn.execute(
                text(
                    "INSERT INTO outbox_events (id, workspace_id, topic, payload) "
                    "VALUES (:id, :ws, 'issue.created', :pl)"
                ),
                {"id": uuid.uuid4(), "ws": ws_a, "pl": f'{{"n":{idx}}}'},
            )
        for idx in range(5):
            await conn.execute(
                text(
                    "INSERT INTO outbox_events (id, workspace_id, topic, payload, created_at) "
                    "VALUES (:id, :ws, 'issue.updated', :pl, "
                    "clock_timestamp() - interval '30 seconds')"
                ),
                {"id": uuid.uuid4(), "ws": ws_b, "pl": f'{{"n":{idx}}}'},
            )
        await conn.execute(
            text(
                "INSERT INTO outbox_events (id, workspace_id, topic, payload, dead_lettered_at) "
                "VALUES (:id, :ws, 'issue.deleted', '{}'::jsonb, clock_timestamp())"
            ),
            {"id": uuid.uuid4(), "ws": ws_b},
        )
    return {"ws_a": ws_a, "ws_b": ws_b, "sa": sa_id, "wa_a": wa_a_id, "wb": wb_id, "mem": mem_id}


def _set_auth(client: httpx.AsyncClient, cookie_val: str, csrf: str) -> None:
    client.cookies.set(SESSION_COOKIE_NAME, cookie_val)
    client.cookies.set(CSRF_COOKIE_NAME, csrf)
    client.headers[CSRF_HEADER_NAME] = csrf


async def _cleanup_diagnostics_data(
    pg_worker_db: AsyncEngine,
    ws_a: uuid.UUID,
    ws_b: uuid.UUID,
) -> None:
    async with pg_worker_db.begin() as conn:
        for sql in (
            "DELETE FROM outbox_events WHERE workspace_id IN (:a, :b)",
            "DELETE FROM role_bindings WHERE workspace_id IN (:a, :b)",
            (
                "DELETE FROM totp_factors WHERE principal_id IN "
                "(SELECT id FROM principals WHERE workspace_id IN (:a, :b))"
            ),
            (
                "DELETE FROM local_admin_credentials WHERE principal_id IN "
                "(SELECT id FROM principals WHERE workspace_id IN (:a, :b))"
            ),
            "DELETE FROM users WHERE workspace_id IN (:a, :b)",
            "DELETE FROM principals WHERE workspace_id IN (:a, :b)",
            "DELETE FROM objects WHERE workspace_id IN (:a, :b)",
            "DELETE FROM workspaces WHERE id IN (:a, :b)",
        ):
            await conn.execute(text(sql), {"a": ws_a, "b": ws_b})


def _build_diag_test_app(
    pg_worker_db: AsyncEngine,
    factory: RLSSessionFactory,
    session_service: SessionService,
    km: KeyMaterial,
) -> tuple[FastAPI, RealtimeHub, OutboxRelay]:
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(CsrfMiddleware, session_hmac_key=km.session_hmac_key)
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.include_router(build_v1_router(), prefix="/api/v1")
    app.state.session_factory = factory
    app.state.principal_resolver = SessionCookieResolver(session_service, factory)
    app.state.session_service = session_service
    app.state.settings = Settings(
        deployment_mode="production", public_base_url="https://kanban.example"
    )
    app.state.engine = pg_worker_db

    mock_broker = MagicMock()
    mock_broker.kind = "pg_notify"
    mock_broker.get_diagnostics_snapshot.return_value = {
        "listener_connected": True,
        "publisher_connected": True,
    }
    app.state.broker = mock_broker
    mock_scheduler = MagicMock()
    mock_scheduler.get_diagnostics_snapshot.return_value = {"jobs": []}
    app.state.job_scheduler = mock_scheduler

    hub = RealtimeHub(session_factory=factory, session_service=session_service)
    app.state.realtime_hub = hub
    stopped_relay = OutboxRelay(
        engine=pg_worker_db, listen_dsn=str(pg_worker_db.url), broker=mock_broker
    )
    stopped_relay._running = False  # noqa: SLF001
    stopped_relay._last_error = (  # noqa: SLF001
        "ProgrammingError: permission denied for function claim_outbox_batch"
    )
    app.state.outbox_relay = stopped_relay
    return app, hub, stopped_relay


async def _create_test_sessions(
    factory: RLSSessionFactory,
    session_service: SessionService,
    ids: dict[str, uuid.UUID],
) -> dict[str, tuple[str, str]]:
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with factory.session(anon_ctx) as sess:
        out: dict[str, tuple[str, str]] = {}
        for key, ws_key in (("sa", "ws_a"), ("wa_a", "ws_a"), ("wb", "ws_b"), ("mem", "ws_a")):
            issued = await session_service.create_after_login(
                sess,
                principal_id=ids[key],
                workspace_id=ids[ws_key],
                aal_level=2,
                mfa_pending=False,
            )
            out[key] = (issued.cookie_val, issued.csrf_token)
        await sess.commit()
    return out


async def _assert_redaction_and_external_relay(
    client: httpx.AsyncClient,
    app: FastAPI,
    stopped_relay: OutboxRelay,
    tokens: dict[str, tuple[str, str]],
) -> None:
    """Assert last_error credential redaction, WORKSPACE_ADMIN masking, and external relay mode."""
    stopped_relay._running = True  # noqa: SLF001
    stopped_relay._last_error = (  # noqa: SLF001
        "ConnectionError: postgresql://kanban_relay:supersecret@pg:5432/kanban "
        "password=anothersecret " + ("x" * 600)
    )
    _set_auth(client, *tokens["sa"])
    res_err_sa = await client.get("/api/v1/admin/diagnostics")
    err_sa = res_err_sa.json()["realtime"]["last_error"]
    assert err_sa is not None
    assert "supersecret" not in err_sa
    assert "anothersecret" not in err_sa
    assert "://***@" in err_sa
    assert "password=***" in err_sa
    assert len(err_sa) <= 512
    assert res_err_sa.json()["subsystems"]["realtime_hub_outbox"]["status"] == "unhealthy"

    _set_auth(client, *tokens["wa_a"])
    res_err_wa = await client.get("/api/v1/admin/diagnostics")
    assert (
        res_err_wa.json()["realtime"]["last_error"]
        == "Outbox relay unavailable (contact Server Admin)"
    )

    stopped_relay._running = False  # noqa: SLF001
    stopped_relay._last_error = None  # noqa: SLF001
    _set_auth(client, *tokens["sa"])
    res_stopped = await client.get("/api/v1/admin/diagnostics")
    assert res_stopped.json()["subsystems"]["realtime_hub_outbox"]["status"] == "unhealthy"

    app.state.outbox_relay = None
    app.state.outbox_relay_error = None
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("KANBAN_RUN_IN_PROCESS_RELAY", "false")
        res_ext = await client.get("/api/v1/admin/diagnostics")
        assert res_ext.json()["realtime"]["outbox_relay_running"] is False
        assert res_ext.json()["subsystems"]["realtime_hub_outbox"]["status"] == "unhealthy"


@pytest.mark.asyncio
async def test_diagnostics_cross_workspace_outbox_counts_and_stopped_relay_health(
    pg_worker_db: AsyncEngine,
) -> None:
    """SERVER_ADMIN sees global outbox telemetry; stopped relay marks unhealthy."""
    factory = RLSSessionFactory(pg_worker_db)
    km = KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="kek-v1",
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )
    session_service = SessionService(km.session_hmac_key)
    ids = await _seed_workspaces_and_outbox(pg_worker_db, factory)
    ws_a, ws_b = ids["ws_a"], ids["ws_b"]
    app, hub, stopped_relay = _build_diag_test_app(pg_worker_db, factory, session_service, km)
    await hub.start()

    try:
        tokens = await _create_test_sessions(factory, session_service, ids)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            _set_auth(client, *tokens["sa"])
            res_sa = await client.get("/api/v1/admin/diagnostics")
            assert res_sa.status_code == 200
            body_sa = res_sa.json()
            rt = body_sa["realtime"]
            assert rt["outbox_relay_running"] is False
            assert rt["outbox_pending_count"] >= 7
            assert rt["outbox_dead_letter_count"] >= 1
            assert rt["oldest_pending_age_seconds"] is not None
            assert rt["oldest_pending_age_seconds"] >= 25.0
            assert "claim_outbox_batch" in (rt["last_error"] or "")
            assert body_sa["subsystems"]["realtime_hub_outbox"]["status"] == "unhealthy"
            assert (
                body_sa["subsystems"]["realtime_hub_outbox"]["details"]["outbox_relay_running"]
                is False
            )

            _set_auth(client, *tokens["wa_a"])
            body_wa = (await client.get("/api/v1/admin/diagnostics")).json()
            assert body_wa["realtime"]["outbox_pending_count"] == 2
            assert body_wa["realtime"]["outbox_dead_letter_count"] == 0

            _set_auth(client, *tokens["wb"])
            body_wb = (await client.get("/api/v1/admin/diagnostics")).json()
            assert body_wb["realtime"]["outbox_pending_count"] == 5
            assert body_wb["realtime"]["outbox_dead_letter_count"] == 1

            stopped_relay._running = True  # noqa: SLF001
            stopped_relay._last_error = None  # noqa: SLF001
            _set_auth(client, *tokens["sa"])
            res_running_with_lag = await client.get("/api/v1/admin/diagnostics")
            assert (
                res_running_with_lag.json()["subsystems"]["realtime_hub_outbox"]["status"]
                == "degraded"
            )
            assert res_running_with_lag.json()["realtime"]["outbox_relay_running"] is True
            assert res_running_with_lag.json()["realtime"]["last_error"] is None

            await _assert_redaction_and_external_relay(client, app, stopped_relay, tokens)

            _set_auth(client, *tokens["mem"])
            assert (await client.get("/api/v1/admin/diagnostics")).status_code == 403
    finally:
        await hub.drain(timeout_seconds=1.0)
        await _cleanup_diagnostics_data(pg_worker_db, ws_a, ws_b)


@pytest.mark.asyncio
async def test_diagnostics_least_privilege_kanban_app_role_cross_workspace(
    pg_worker_db: AsyncEngine,
) -> None:
    """Under real NOSUPERUSER NOBYPASSRLS kanban_app role, SERVER_ADMIN sees all workspaces."""
    super_factory = RLSSessionFactory(pg_worker_db)
    km = KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="kek-v1",
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )
    session_service = SessionService(km.session_hmac_key)
    ids = await _seed_workspaces_and_outbox(pg_worker_db, super_factory)
    ws_a, ws_b = ids["ws_a"], ids["ws_b"]

    app_role = f"diag_app_{uuid.uuid4().hex[:8]}"
    app_pw = f"pw_{uuid.uuid4().hex}"
    db_name = str(pg_worker_db.url.database)
    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text(
                f"CREATE ROLE {app_role} LOGIN INHERIT IN ROLE kanban_app "
                f"NOSUPERUSER NOBYPASSRLS PASSWORD '{app_pw}'"
            )
        )
        await conn.execute(text(f"GRANT CONNECT ON DATABASE {db_name} TO {app_role}"))
        await conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {app_role}"))

    app_url = pg_worker_db.url.set(username=app_role, password=app_pw)
    app_engine = create_async_engine(app_url)
    app_factory = RLSSessionFactory(app_engine)
    app, hub, _relay = _build_diag_test_app(app_engine, app_factory, session_service, km)
    await hub.start()

    try:
        tokens = await _create_test_sessions(super_factory, session_service, ids)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            _set_auth(client, *tokens["sa"])
            res_sa = await client.get("/api/v1/admin/diagnostics")
            assert res_sa.status_code == 200
            rt_sa = res_sa.json()["realtime"]
            assert rt_sa["outbox_relay_running"] is False
            assert rt_sa["outbox_pending_count"] >= 7
            assert rt_sa["outbox_dead_letter_count"] >= 1
            assert rt_sa["oldest_pending_age_seconds"] is not None

            _set_auth(client, *tokens["wa_a"])
            res_wa = await client.get("/api/v1/admin/diagnostics")
            assert res_wa.status_code == 200
            assert res_wa.json()["realtime"]["outbox_pending_count"] == 2
            assert res_wa.json()["realtime"]["outbox_dead_letter_count"] == 0
    finally:
        await hub.drain(timeout_seconds=1.0)
        await app_engine.dispose()
        async with pg_worker_db.begin() as conn:
            await conn.execute(text(f"REVOKE ALL ON SCHEMA public FROM {app_role}"))
            await conn.execute(text(f"REVOKE ALL ON DATABASE {db_name} FROM {app_role}"))
            await conn.execute(text(f"DROP ROLE IF EXISTS {app_role}"))
        await _cleanup_diagnostics_data(pg_worker_db, ws_a, ws_b)
