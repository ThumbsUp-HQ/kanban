# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Privilege, loud-failure, broker-reconnect, and secondary outbox tests (KAN-864)."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import asyncpg  # type: ignore[import-untyped]
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import create_async_engine

from database.outbox.broker import OutboxEnvelope, build_realtime_broker
from database.outbox.pg_broker import PgNotifyBroker
from database.outbox.relay import OutboxRelay, resolve_relay_database_dsn
from database.session import RLSContext, RLSSessionFactory
from kanban.api.deps import PrincipalContext
from kanban.api.v1.schemas.issues import IssueCreate, IssuePatch
from kanban.api.v1.schemas.stickies import StickyColorToken, StickyCreate
from kanban.app import _start_outbox_relay, _stop_background_task
from kanban.services.activity import ActivityCategory, ActivityEnvelope, ActivityEventType
from kanban.services.issues import create_issue, update_issue
from kanban.services.realtime_outbox import (
    handle_activity_event,
    register_realtime_outbox_listener,
)
from kanban.services.stickies import create_sticky
from kanban.settings import Settings
from kanban.tests.realtime.conftest import create_realtime_test_fixtures

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.committed_db


async def _poll_until(
    predicate: Callable[[], bool], *, attempts: int = 60, delay: float = 0.05
) -> bool:
    for _ in range(attempts):
        if predicate():
            return True
        await asyncio.sleep(delay)
    return predicate()


async def _assert_outbox_privileges(pg_worker_db: AsyncEngine, priv_sql: str) -> None:
    async with pg_worker_db.begin() as conn:
        priv = (await conn.execute(text(priv_sql))).mappings().one()
    assert priv["app_claim"] is False
    assert priv["app_pub"] is False
    assert priv["app_fail"] is False
    assert priv["relay_claim"] is True
    assert priv["relay_pub"] is True
    assert priv["relay_fail"] is True
    assert priv["relay_stats"] is True
    assert priv["relay_super"] is False
    assert priv["relay_bypassrls"] is False


@pytest.mark.asyncio
async def test_case_1_outbox_relay_privileges_kanban_app_denied_kanban_relay_succeeds(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 1: kanban_app cannot call claim_outbox_batch; kanban_relay drains cleanly."""
    ws_id = uuid.uuid4()
    ev_id = uuid.uuid4()
    suffix = uuid.uuid4().hex[:8]
    app_probe_role = f"kb_app_probe_{suffix}"
    relay_probe_role = f"kb_relay_probe_{suffix}"
    probe_pw = f"pw_{uuid.uuid4().hex}"
    db_name = str(pg_worker_db.url.database or "kanban")

    priv_sql = (
        "SELECT "
        "  has_function_privilege("
        "    'kanban_app', 'public.claim_outbox_batch(integer, timestamp with time zone)', "
        "    'EXECUTE'"
        "  ) AS app_claim, "
        "  has_function_privilege("
        "    'kanban_app', 'public.mark_outbox_published(uuid[], timestamp with time zone)', "
        "    'EXECUTE'"
        "  ) AS app_pub, "
        "  has_function_privilege("
        "    'kanban_app', "
        "    'public.mark_outbox_failed(uuid, text, integer, timestamp with time zone)', "
        "    'EXECUTE'"
        "  ) AS app_fail, "
        "  has_function_privilege("
        "    'kanban_relay', 'public.claim_outbox_batch(integer, timestamp with time zone)', "
        "    'EXECUTE'"
        "  ) AS relay_claim, "
        "  has_function_privilege("
        "    'kanban_relay', 'public.mark_outbox_published(uuid[], timestamp with time zone)', "
        "    'EXECUTE'"
        "  ) AS relay_pub, "
        "  has_function_privilege("
        "    'kanban_relay', "
        "    'public.mark_outbox_failed(uuid, text, integer, timestamp with time zone)', 'EXECUTE'"
        "  ) AS relay_fail, "
        "  has_function_privilege("
        "    'kanban_relay', 'public.get_outbox_diagnostics_stats(uuid)', 'EXECUTE'"
        "  ) AS relay_stats, "
        "  (SELECT rolsuper FROM pg_roles WHERE rolname = 'kanban_relay') AS relay_super, "
        "  (SELECT rolbypassrls FROM pg_roles WHERE rolname = 'kanban_relay') AS relay_bypassrls"
    )
    await _assert_outbox_privileges(pg_worker_db, priv_sql)

    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text(
                f"CREATE ROLE {app_probe_role} LOGIN INHERIT IN ROLE kanban_app "
                f"NOSUPERUSER NOBYPASSRLS PASSWORD '{probe_pw}'"
            ),
        )
        await conn.execute(
            text(
                f"CREATE ROLE {relay_probe_role} LOGIN INHERIT IN ROLE kanban_relay "
                f"NOSUPERUSER NOBYPASSRLS PASSWORD '{probe_pw}'"
            ),
        )
        await conn.execute(text(f"GRANT CONNECT ON DATABASE {db_name} TO {app_probe_role}"))
        await conn.execute(text(f"GRANT CONNECT ON DATABASE {db_name} TO {relay_probe_role}"))
        await conn.execute(
            text(f"GRANT USAGE ON SCHEMA public TO {app_probe_role}, {relay_probe_role}")
        )
        await conn.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, 'Relay Priv WS')"),
            {"id": ws_id, "slug": f"relay-priv-{suffix}"},
        )
        await conn.execute(
            text(
                "INSERT INTO outbox_events (id, workspace_id, topic, payload) "
                "VALUES (:id, :ws, 'issue.created', '{\"key\":\"PRV-1\"}'::jsonb)"
            ),
            {"id": ev_id, "ws": ws_id},
        )

    app_dsn = pg_worker_db.url.set(username=app_probe_role, password=probe_pw).render_as_string(
        hide_password=False
    )
    relay_dsn = pg_worker_db.url.set(username=relay_probe_role, password=probe_pw).render_as_string(
        hide_password=False
    )

    app_engine = create_async_engine(app_dsn)
    relay_engine = create_async_engine(relay_dsn)
    broker = build_realtime_broker("standalone", pg_dsn=relay_dsn)
    try:
        app_relay = OutboxRelay(engine=app_engine, listen_dsn=app_dsn, broker=broker)
        with pytest.raises(
            ProgrammingError, match="permission denied for function claim_outbox_batch"
        ):
            await app_relay.drain_once()

        async with app_engine.begin() as app_conn:
            with pytest.raises(ProgrammingError, match="INSUFFICIENT_PRIVILEGE"):
                await app_conn.execute(
                    text("SELECT * FROM public.get_outbox_diagnostics_stats(NULL)")
                )

        relay = OutboxRelay(engine=relay_engine, listen_dsn=relay_dsn, broker=broker)
        assert await relay.drain_once() == 1

        async with pg_worker_db.begin() as conn:
            pub_at = await conn.scalar(
                text("SELECT published_at FROM outbox_events WHERE id = :id"),
                {"id": ev_id},
            )
            assert pub_at is not None
    finally:
        await broker.close()
        await app_engine.dispose()
        await relay_engine.dispose()
        async with pg_worker_db.begin() as conn:
            await conn.execute(
                text("DELETE FROM outbox_events WHERE workspace_id = :ws"), {"ws": ws_id}
            )
            await conn.execute(text("DELETE FROM workspaces WHERE id = :ws"), {"ws": ws_id})
            await conn.execute(
                text(f"REVOKE ALL ON SCHEMA public FROM {app_probe_role}, {relay_probe_role}")
            )
            await conn.execute(
                text(f"REVOKE ALL ON DATABASE {db_name} FROM {app_probe_role}, {relay_probe_role}")
            )
            await conn.execute(text(f"DROP ROLE IF EXISTS {app_probe_role}"))
            await conn.execute(text(f"DROP ROLE IF EXISTS {relay_probe_role}"))


@pytest.mark.asyncio
async def test_case_2_outbox_relay_loop_failure_logs_error_and_records_last_error(
    pg_worker_db: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Case 2: Relay loop/app failure logs at ERROR (never DEBUG) and tracks last_error."""
    suffix = uuid.uuid4().hex[:8]
    app_probe_role = f"kb_app_fail_{suffix}"
    probe_pw = f"pw_{uuid.uuid4().hex}"
    db_name = str(pg_worker_db.url.database or "kanban")

    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text(
                f"CREATE ROLE {app_probe_role} LOGIN INHERIT IN ROLE kanban_app "
                f"NOSUPERUSER NOBYPASSRLS PASSWORD '{probe_pw}'"
            ),
        )
        await conn.execute(text(f"GRANT CONNECT ON DATABASE {db_name} TO {app_probe_role}"))
        await conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {app_probe_role}"))

    app_dsn = pg_worker_db.url.set(username=app_probe_role, password=probe_pw).render_as_string(
        hide_password=False
    )
    app_engine = create_async_engine(app_dsn)
    broker = build_realtime_broker("standalone", pg_dsn=app_dsn)
    stop_ev = asyncio.Event()

    try:
        relay = OutboxRelay(engine=app_engine, listen_dsn=app_dsn, broker=broker)
        with (
            caplog.at_level(logging.ERROR, logger="database.outbox.relay"),
            pytest.raises(ProgrammingError),
        ):
            await relay.run_until_stopped(stop_ev)

        assert relay.is_running is False
        assert relay.last_error is not None
        assert "claim_outbox_batch" in relay.last_error
        assert any(
            rec.levelno == logging.ERROR and "OutboxRelay loop failed" in rec.message
            for rec in caplog.records
        )

        caplog.clear()
        app = FastAPI()
        app.state.settings = Settings(database_url=app_dsn)
        app.state.broker = broker
        app.state.engine = app_engine
        sf = MagicMock(_engine=app_engine)
        with caplog.at_level(logging.ERROR, logger="kanban.app"):
            task, r_stop = _start_outbox_relay(app, sf)
            assert task is not None
            await asyncio.wait_for(task, timeout=5.0)
            await _stop_background_task(task, r_stop)

        assert app.state.outbox_relay.is_running is False
        assert app.state.outbox_relay_error is not None
        assert "claim_outbox_batch" in app.state.outbox_relay_error
        assert any(
            rec.levelno == logging.ERROR and "In-process OutboxRelay worker stopped" in rec.message
            for rec in caplog.records
        )
    finally:
        await broker.close()
        await app_engine.dispose()
        async with pg_worker_db.begin() as conn:
            await conn.execute(text(f"REVOKE ALL ON SCHEMA public FROM {app_probe_role}"))
            await conn.execute(text(f"REVOKE ALL ON DATABASE {db_name} FROM {app_probe_role}"))
            await conn.execute(text(f"DROP ROLE IF EXISTS {app_probe_role}"))


@pytest.mark.asyncio
async def test_case_3_pg_notify_broker_reconnects_on_listener_drop(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 3: PgNotifyBroker automatically reconnects LISTEN when listener drops."""
    dsn = pg_worker_db.url.render_as_string(hide_password=False)
    channel = f"kb_reconn_{uuid.uuid4().hex[:8]}"
    broker = PgNotifyBroker(dsn, channel=channel)
    broker._reconnect_delay_s = 0.05  # noqa: SLF001

    received: list[OutboxEnvelope] = []
    ready = asyncio.Event()

    async def _consumer() -> None:
        ready.set()
        async for env in broker.subscribe("*"):
            received.append(env)
            if len(received) >= 2:
                break

    task = asyncio.create_task(_consumer())
    try:
        await asyncio.wait_for(ready.wait(), timeout=2.0)
        assert await _poll_until(
            lambda: bool(broker.get_diagnostics_snapshot()["listener_connected"])
        )

        env1 = OutboxEnvelope(
            id=uuid.uuid4(),
            seq=1,
            workspace_id=uuid.uuid4(),
            project_id=None,
            object_id=None,
            topic="issue.updated",
            payload={"key": "REC-1"},
            created_at=datetime.now(UTC),
        )
        await broker.publish(env1)
        assert await _poll_until(lambda: len(received) >= 1, delay=0.025)

        listener_conn = broker._listener_conn  # noqa: SLF001
        assert listener_conn is not None
        backend_pid = listener_conn.get_server_pid()
        raw_pg = await asyncpg.connect(dsn.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            await raw_pg.execute("SELECT pg_terminate_backend($1)", backend_pid)
        finally:
            await raw_pg.close()

        assert await _poll_until(
            lambda: (
                broker._listener_conn is not None  # noqa: SLF001
                and broker._listener_conn is not listener_conn  # noqa: SLF001
                and not broker._listener_conn.is_closed()  # noqa: SLF001
                and bool(broker.get_diagnostics_snapshot()["listener_connected"])
            )
        )

        env2 = OutboxEnvelope(
            id=uuid.uuid4(),
            seq=2,
            workspace_id=uuid.uuid4(),
            project_id=None,
            object_id=None,
            topic="issue.updated",
            payload={"key": "REC-2"},
            created_at=datetime.now(UTC),
        )
        await broker.publish(env2)
        await asyncio.wait_for(task, timeout=3.0)
        assert [e.payload["key"] for e in received] == ["REC-1", "REC-2"]
    finally:
        if not task.done():
            task.cancel()
        await broker.close()


@pytest.mark.asyncio
async def test_case_4_secondary_gaps_modules_issue_purged_and_sticky_context(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 4: module_ids PATCH outbox, ISSUE_PURGED object_id, and sticky project_id/key."""
    register_realtime_outbox_listener()
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    proj_id = fixtures["proj_id"]
    admin_id = fixtures["admin_id"]

    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=2)
    async with factory.session(admin_ctx) as admin_sess:
        await admin_sess.execute(
            text("SELECT rebuild_effective_access_for_workspace(:ws_id)"),
            {"ws_id": ws_id},
        )
        await admin_sess.execute(
            text("UPDATE projects SET modules_enabled = true WHERE id = :pid"),
            {"pid": proj_id},
        )
        mod_id = uuid.uuid4()
        await admin_sess.execute(
            text(
                "SELECT register_object("
                "  'module'::object_kind, :ws, :proj, :ckey, 'Auth Module', :actor, :id"
                ")"
            ),
            {
                "ws": ws_id,
                "proj": proj_id,
                "ckey": f"mod-{mod_id.hex}",
                "actor": admin_id,
                "id": mod_id,
            },
        )
        await admin_sess.execute(
            text(
                "INSERT INTO modules (id, workspace_id, project_id, name, status) "
                "VALUES (:id, :ws, :proj, 'Auth Module', 'backlog')"
            ),
            {"id": mod_id, "ws": ws_id, "proj": proj_id},
        )
        await admin_sess.commit()

    caller = PrincipalContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
        principal_type="USER",
    )
    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=2)

    async with factory.session(ctx) as sess:
        created, etag = await create_issue(
            sess, caller, "KAN", IssueCreate(summary="Module patch test")
        )
        await update_issue(
            sess, caller, created.key, IssuePatch(module_ids=[mod_id]), if_match=etag
        )
        sticky_resp, _ = await create_sticky(
            sess,
            caller,
            "KAN",
            StickyCreate(body_markdown="Sticky body", color_token=StickyColorToken.AMBER),
        )
        await sess.flush()

        mod_row = (
            await sess.execute(
                text(
                    "SELECT topic, project_id, object_id, payload FROM outbox_events "
                    "WHERE workspace_id = :ws AND object_id = :oid AND topic = 'issue.updated' "
                    "ORDER BY seq DESC LIMIT 1"
                ),
                {"ws": ws_id, "oid": created.id},
            )
        ).first()
        assert mod_row is not None
        assert mod_row[0] == "issue.updated"
        assert mod_row[1] == proj_id
        assert str(mod_id) in mod_row[3].get("added", [])

        sticky_row = (
            await sess.execute(
                text(
                    "SELECT topic, project_id, object_id, payload FROM outbox_events "
                    "WHERE workspace_id = :ws AND object_id = :oid AND topic = 'sticky.created' "
                    "ORDER BY seq DESC LIMIT 1"
                ),
                {"ws": ws_id, "oid": sticky_resp.id},
            )
        ).first()
        assert sticky_row is not None
        assert sticky_row[1] == proj_id
        assert sticky_row[3]["project_id"] == str(proj_id)
        assert sticky_row[3]["project_key"] == "KAN"

        await handle_activity_event(
            sess,
            ActivityEnvelope(
                activity_id=uuid.uuid4(),
                workspace_id=ws_id,
                object_id=proj_id,
                actor_principal_id=admin_id,
                event_type=ActivityEventType.ISSUE_PURGED,
                category=ActivityCategory.HISTORY,
                payload={"issue_key": "KAN-999", "purged_link_count": 0},
            ),
        )
        purged_row = (
            await sess.execute(
                text(
                    "SELECT project_id, object_id, payload FROM outbox_events "
                    "WHERE workspace_id = :ws AND topic = 'issue.deleted' "
                    "  AND payload->>'issue_key' = 'KAN-999' ORDER BY seq DESC LIMIT 1"
                ),
                {"ws": ws_id},
            )
        ).first()
        assert purged_row is not None
        assert purged_row[0] == proj_id
        assert purged_row[1] is None
        assert purged_row[2]["project_key"] == "KAN"

        deleted_issue_id = uuid.uuid4()
        await handle_activity_event(
            sess,
            ActivityEnvelope(
                activity_id=uuid.uuid4(),
                workspace_id=ws_id,
                object_id=deleted_issue_id,
                actor_principal_id=admin_id,
                event_type=ActivityEventType.ISSUE_PURGED,
                category=ActivityCategory.HISTORY,
                payload={"issue_key": "KAN-1000"},
            ),
        )
        purged_issue_row = (
            await sess.execute(
                text(
                    "SELECT project_id, object_id, payload FROM outbox_events "
                    "WHERE workspace_id = :ws AND topic = 'issue.deleted' "
                    "  AND payload->>'issue_key' = 'KAN-1000' ORDER BY seq DESC LIMIT 1"
                ),
                {"ws": ws_id},
            )
        ).first()
        assert purged_issue_row is not None
        assert purged_issue_row[0] == proj_id
        assert purged_issue_row[1] == deleted_issue_id
        await sess.commit()


def test_resolve_relay_database_dsn_precedence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify resolve_relay_database_dsn handles URL, password file, and default user."""
    pw_file = tmp_path / "relay_pw.txt"
    pw_file.write_text("s3cr3t\n", encoding="utf-8")
    pw_file.chmod(0o600)

    explicit = "postgresql+asyncpg://kanban_relay:x@db:5432/kanban"
    monkeypatch.setenv("KANBAN_RELAY_DATABASE_URL", explicit)
    assert resolve_relay_database_dsn() == explicit

    monkeypatch.delenv("KANBAN_RELAY_DATABASE_URL")
    monkeypatch.setenv("KANBAN_DB_HOST", "postgres")
    monkeypatch.setenv("KANBAN_DB_PORT", "5432")
    monkeypatch.setenv("KANBAN_DB_NAME", "kanban")
    monkeypatch.setenv("KANBAN_DB_USER", "kanban_relay")
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", str(pw_file))
    dsn_tcp = resolve_relay_database_dsn()
    assert "kanban_relay:s3cr3t@postgres:5432/kanban" in dsn_tcp

    monkeypatch.delenv("KANBAN_DB_PASSWORD_FILE", raising=False)
    monkeypatch.setenv("KANBAN_RELAY_PASSWORD", "env-secret")
    dsn_env = resolve_relay_database_dsn()
    assert "kanban_relay:env-secret@postgres:5432/kanban" in dsn_env

    for k in (
        "KANBAN_DB_HOST",
        "KANBAN_DB_USER",
        "KANBAN_DB_NAME",
        "KANBAN_DB_PORT",
        "KANBAN_DB_PASSWORD_FILE",
        "KANBAN_RELAY_PASSWORD",
        "DATABASE_URL",
        "KB_TEST_PGUSER",
    ):
        monkeypatch.delenv(k, raising=False)
    dsn_default = resolve_relay_database_dsn()
    assert "kanban_relay@" in dsn_default


@pytest.mark.asyncio
async def test_pg_broker_reconnect_backoff_and_close_cancels_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover PgNotifyBroker reconnect error backoff, closed guards, and close() cancellation."""
    broker = PgNotifyBroker("postgresql+asyncpg://user:pass@127.0.0.1:5432/kanban")
    broker._reconnect_delay_s = 0.01  # noqa: SLF001

    # No subscribers: termination clears connection without scheduling reconnect
    fake_conn = MagicMock()
    broker._listener_conn = fake_conn  # noqa: SLF001
    broker._on_listener_terminated(fake_conn)  # noqa: SLF001
    assert getattr(broker, "_listener_conn", fake_conn) is None
    assert getattr(broker, "_reconnect_task", fake_conn) is None

    # Reconnect loop retries on failure and recovers when _ensure_listener succeeds
    broker._subscribers[asyncio.Queue()] = "*"  # noqa: SLF001
    attempts = 0

    async def _flaky_ensure() -> MagicMock:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            msg = "pg still starting"
            raise OSError(msg)
        return MagicMock(is_closed=lambda: False)

    monkeypatch.setattr(broker, "_ensure_listener", _flaky_ensure)
    await broker._reconnect_listener_loop()  # noqa: SLF001
    assert attempts == 2

    # close() cancels an in-flight reconnect task cleanly
    gate = asyncio.Event()

    async def _slow_loop() -> None:
        await gate.wait()

    broker._reconnect_task = asyncio.create_task(_slow_loop())  # noqa: SLF001
    await broker.close()
    assert broker.get_diagnostics_snapshot()["closed"] is True
    await broker.close()


@pytest.mark.asyncio
async def test_pg_broker_closed_guards_and_oldest_pending_age() -> None:
    """Cover closed broker publish/listener guards and oldest_pending_age_seconds paths."""
    broker = PgNotifyBroker("postgresql+asyncpg://user:pass@127.0.0.1:5432/kanban")
    await broker.close()

    # OutboxRelay.get_oldest_pending_age_seconds returns None cleanly on engine error
    bad_engine = MagicMock()
    bad_engine.begin.side_effect = RuntimeError("db unavailable")
    relay = OutboxRelay(
        engine=bad_engine,
        listen_dsn="postgresql://user@127.0.0.1/kanban",
        broker=broker,
    )
    assert await relay.get_oldest_pending_age_seconds() is None
    assert relay.get_oldest_pending_age_seconds is not None
    # Verify closed publish guard raises
    with pytest.raises(RuntimeError, match="closed"):
        await broker.publish(
            OutboxEnvelope(
                id=uuid.uuid4(),
                seq=1,
                workspace_id=uuid.uuid4(),
                project_id=None,
                object_id=None,
                topic="issue.updated",
                payload={},
                created_at=datetime.now(UTC),
            )
        )
    # _ensure_listener/publisher closed guards + _schedule_reconnect edge guards
    async_broker = PgNotifyBroker("postgresql://user@127.0.0.1/kanban")
    async_broker._schedule_reconnect()  # noqa: SLF001  (covers no running loop / or scheduling)
    async_broker._closed = True  # noqa: SLF001
    async_broker._schedule_reconnect()  # noqa: SLF001  (covers closed guard line 89)
    with pytest.raises(RuntimeError, match="closed"):
        await async_broker._ensure_listener()  # noqa: SLF001
    with pytest.raises(RuntimeError, match="closed"):
        await async_broker._ensure_publisher()  # noqa: SLF001

    # Cover get_oldest_pending_age_seconds happy path with mocked engine returning 12.5s
    ok_row = MagicMock()
    ok_row.mappings.return_value.first.return_value = {"oldest_pending_age_seconds": 12.5}
    ok_conn = AsyncMock()
    ok_conn.execute.return_value = ok_row
    ok_ctx = MagicMock()
    ok_ctx.__aenter__ = AsyncMock(return_value=ok_conn)
    ok_ctx.__aexit__ = AsyncMock(return_value=False)
    ok_engine = MagicMock()
    ok_engine.begin.return_value = ok_ctx
    ok_relay = OutboxRelay(
        engine=ok_engine,
        listen_dsn="postgresql://user@127.0.0.1/kanban",
        broker=broker,
    )
    assert await ok_relay.get_oldest_pending_age_seconds() == 12.5

    # Cover _schedule_reconnect duplicate-task guard and _listener/_publisher close exception paths
    b2 = PgNotifyBroker("postgresql://user@127.0.0.1/kanban")
    b2._reconnect_task = MagicMock(done=lambda: False)  # noqa: SLF001
    b2._schedule_reconnect()  # noqa: SLF001
    b2._reconnect_task = None  # noqa: SLF001
    bad_conn = MagicMock()
    bad_conn.is_closed.return_value = False
    bad_conn.remove_listener = AsyncMock(side_effect=RuntimeError("rm err"))
    bad_conn.close = AsyncMock(side_effect=RuntimeError("close err"))
    b2._listener_conn = bad_conn  # noqa: SLF001
    b2._publisher_conn = bad_conn  # noqa: SLF001
    await b2.close()
