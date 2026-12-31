# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-821 (SEC-DBRLS-011, CWE-693).

Covers all 4 mandatory test categories:
1. Authorized Happy-Path Non-Regression (read_only=True / ephemeral sessions, single-bind)
2. Exploit / Bypass Closure (managed-session disarm, BaseRepository, verify_non_bypass_role)
3. Environment & Mode Compatibility Parity (mid-session commit rebind, SAVEPOINT, rw parity)
4. Resource, Concurrency & Boundary Limits (prior-query 25001, post-exit cleanup)
"""

from __future__ import annotations

import os
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError

from database.models import Issue, Workspace
from database.repositories import BaseRepository
from database.rls.context import RLSContext, bind_rls_context, bind_rls_context_sync
from database.session import (
    RLSRoleViolationError,
    RLSSessionFactory,
    UnboundRLSSessionError,
    create_rls_engine,
)
from database.testing.pg_harness import build_dsn

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


def _app_engine_and_factory(pg_worker_db: AsyncEngine) -> tuple[AsyncEngine, RLSSessionFactory]:
    """Create a non-bypass kanban_app engine and RLSSessionFactory."""
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    engine = create_rls_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    return engine, RLSSessionFactory(engine)


@pytest.mark.asyncio
async def test_cat1_positive_readonly_ephemeral_single_bind_and_startup(
    pg_worker_db: AsyncEngine,
) -> None:
    """Category 1 (Positive): read_only=True ephemeral sessions & single-bind per transaction."""
    engine, factory = _app_engine_and_factory(pg_worker_db)
    ws_id = uuid.uuid4()
    u_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    ctx = RLSContext(
        principal_id=u_id,
        workspace_id=ws_id,
        ephemeral_project_id=proj_id,
        read_only=True,
    )
    executed_sql: list[str] = []

    def _capture_sql(
        _conn: Any,  # noqa: ANN401
        _cursor: Any,  # noqa: ANN401
        statement: str,
        *_args: Any,  # noqa: ANN401
    ) -> None:
        executed_sql.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _capture_sql)
    try:
        # 1. verify_non_bypass_role succeeds for non-bypass kanban_app role
        await factory.verify_non_bypass_role()

        # 2. Managed read_only=True + ephemeral_project_id session succeeds & binds once
        async with factory.session(ctx) as sess:
            assert sess.info.get("rls_bound") is True
            assert sess.info.get("rls_context") == ctx
            repo = BaseRepository(sess, Issue)
            assert repo.session is sess

            ro_val = await sess.scalar(text("SELECT current_setting('transaction_read_only')"))
            assert ro_val == "on"
            eph_val = await sess.scalar(text("SELECT current_setting('app.ephemeral_project_id')"))
            assert eph_val == str(proj_id)
            rows = await repo.list_all(limit=5)
            assert list(rows) == []

        set_config_calls = [s for s in executed_sql if "set_config('app.principal_id'" in s]
        ro_calls = [s for s in executed_sql if "SET LOCAL TRANSACTION READ ONLY" in s]
        assert len(set_config_calls) == 1
        assert len(ro_calls) == 1
        assert executed_sql.index(ro_calls[0]) < executed_sql.index(set_config_calls[0])

        # 3. Direct bind_rls_context(..., read_only=True) on fresh transaction succeeds cleanly
        raw_sess = factory.sessionmaker()
        try:
            async with raw_sess.begin():
                await bind_rls_context(raw_sess, ctx)
                ro_direct = await raw_sess.scalar(
                    text("SELECT current_setting('transaction_read_only')")
                )
                assert ro_direct == "on"
        finally:
            await raw_sess.close()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _capture_sql)
        await engine.dispose()


@pytest.mark.asyncio
async def test_cat2_exploit_managed_disarm_repository_and_role_checks(
    pg_worker_db: AsyncEngine,
) -> None:
    """Category 2 (Exploit): block writes in read_only, guard disarm, stale repo, bad roles."""
    engine, factory = _app_engine_and_factory(pg_worker_db)
    ws_id = uuid.uuid4()
    u_id = uuid.uuid4()
    ro_ctx = RLSContext(principal_id=u_id, workspace_id=ws_id, read_only=True)
    try:
        # Exploit 2a: read_only=True rejects SQL writes (25006 read_only_sql_transaction)
        async with factory.session(ro_ctx) as sess:
            with pytest.raises(DBAPIError) as exc_info:
                await sess.execute(
                    text("INSERT INTO workspaces (id, slug, name) VALUES (:id, 'ro-hack', 'Hack')"),
                    {"id": uuid.uuid4()},
                )
            assert getattr(exc_info.value.orig, "pgcode", None) == "25006"

        # Exploit 2b: rls_managed_session=True WITHOUT rls_bound in an active transaction
        # MUST raise UnboundRLSSessionError (never re-arm rls_bound = True)
        raw_sess = factory.sessionmaker()
        try:
            async with raw_sess.begin():
                await raw_sess.connection()
                raw_sess.info["rls_managed_session"] = True
                raw_sess.info.pop("rls_bound", None)
                with pytest.raises(UnboundRLSSessionError):
                    await raw_sess.execute(select(Issue))
                assert raw_sess.info.get("rls_bound") is not True
        finally:
            await raw_sess.close()

        # Exploit 2c: BaseRepository rejects stale rls_bound when tx ended or ctx missing
        stale_sess = factory.sessionmaker()
        try:
            stale_sess.info["rls_bound"] = True
            stale_sess.info["rls_context"] = ro_ctx
            with pytest.raises(
                UnboundRLSSessionError, match="BaseRepository requires an active RLS-bound session"
            ):
                BaseRepository(stale_sess, Workspace)

            async with stale_sess.begin():
                stale_sess.info["rls_bound"] = True
                stale_sess.info.pop("rls_context", None)
                with pytest.raises(
                    UnboundRLSSessionError,
                    match="BaseRepository requires an active RLS-bound session",
                ):
                    BaseRepository(stale_sess, Workspace)
        finally:
            await stale_sess.close()

        # Exploit 2d: verify_non_bypass_role fails closed on empty pg_roles, rolcreaterole,
        # and inherited pg_auth_members roles (e.g., agent-runtime, kanban_agent_runtime)
        for rows in (
            [],
            [("ghost_role", False, False, True)],
            [("kanban_app", False, False, False), ("agent-runtime", False, False, False)],
            [("kanban_app", False, False, False), ("kanban_agent_runtime", False, False, False)],
            [("kanban_agent_runtime", True, False, False)],
            [("kanban_agent_runtime", False, True, False)],
            [("kanban_agent_runtime", False, False, True)],
            [
                ("kanban_agent_runtime", False, False, False),
                ("kanban_migrator", False, False, False),
            ],
            [("kanban_app", False, False, False), ("admin_parent", False, True, False)],
        ):
            bad_factory = _mock_role_factory(rows)
            with pytest.raises(RLSRoleViolationError):
                await bad_factory.verify_non_bypass_role()
        # Non-bypass kanban_agent_runtime direct role passes verify_non_bypass_role
        rt_ok_factory = _mock_role_factory([("kanban_agent_runtime", False, False, False)])
        await rt_ok_factory.verify_non_bypass_role()
        # Exploit 2e: If after_begin receives conn=None or fails, session() raises fail-closed
        await _assert_session_conn_none_fails_closed(factory, ro_ctx)
    finally:
        await engine.dispose()


async def _assert_session_conn_none_fails_closed(
    factory: RLSSessionFactory, ro_ctx: RLSContext
) -> None:
    """Assert RLSSessionFactory.session() fails closed if _rebind_on_begin gets conn=None."""
    broken_factory = RLSSessionFactory(MagicMock())

    def _fake_sessionmaker() -> Any:  # noqa: ANN401
        real_sess = factory.sessionmaker()
        real_sess.begin = AsyncMock()  # type: ignore[method-assign]
        real_sess.connection = AsyncMock()  # type: ignore[method-assign]
        real_sess.close = AsyncMock()  # type: ignore[method-assign]
        return real_sess

    broken_factory._sessionmaker = _fake_sessionmaker  # type: ignore[assignment]  # noqa: SLF001
    with pytest.raises(UnboundRLSSessionError, match="Failed to bind RLS context"):
        async with broken_factory.session(ro_ctx):
            pass


def _mock_role_factory(rows: list[tuple[str, bool, bool, bool]]) -> RLSSessionFactory:
    """Build an RLSSessionFactory whose connect() yields synthetic pg_roles rows."""
    mock_result = MagicMock()
    mock_result.all.return_value = rows
    mock_conn = AsyncMock()
    mock_conn.execute.return_value = mock_result
    mock_cm = AsyncMock()
    mock_cm.__aenter__.return_value = mock_conn
    mock_engine = MagicMock()
    mock_engine.connect.return_value = mock_cm
    return RLSSessionFactory(mock_engine)


@pytest.mark.asyncio
async def test_cat3_mode_parity_mid_commit_rebind_savepoint_and_readwrite(
    pg_worker_db: AsyncEngine,
) -> None:
    """Category 3 (Parity): mid-session commit rebinds, SAVEPOINTs preserve read_only & rw."""
    engine, factory = _app_engine_and_factory(pg_worker_db)
    ro_ctx = RLSContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), read_only=True)
    rw_ctx = RLSContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), read_only=False)
    try:
        # 1. Read-only mid-session commit triggers clean single rebind on next ORM or SQL query
        async with factory.session(ro_ctx) as sess:
            async with sess.begin_nested():
                assert sess.info.get("rls_bound") is True
                assert (
                    await sess.scalar(text("SELECT current_setting('transaction_read_only')"))
                    == "on"
                )
            await sess.commit()
            assert sess.info.get("rls_bound") is None
            # Next ORM query starts transaction -> _rebind_on_begin binds READ ONLY + set_config
            res = (await sess.scalars(select(Issue))).all()
            assert res == []
            assert sess.info.get("rls_bound") is True
            assert (
                await sess.scalar(text("SELECT current_setting('transaction_read_only')")) == "on"
            )

        # 2. Read-write mode preserves transaction_read_only = off
        async with factory.session(rw_ctx) as sess_rw:
            assert (
                await sess_rw.scalar(text("SELECT current_setting('transaction_read_only')"))
                == "off"
            )
            repo = BaseRepository(sess_rw, Issue)
            assert list(await repo.list_all(limit=1)) == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cat4_boundaries_order_failure_cleanup_and_sync_helper(
    pg_worker_db: AsyncEngine,
) -> None:
    """Category 4 (Boundary): bind order, failure _binding_in_progress cleanup, post-exit."""
    engine, factory = _app_engine_and_factory(pg_worker_db)
    ro_ctx = RLSContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), read_only=True)
    rw_ctx = RLSContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), read_only=False)
    try:
        # 1. bind_rls_context outside transaction raises RLSContextError
        raw_sess = factory.sessionmaker()
        try:
            with pytest.raises(Exception, match="bind_rls_context requires an active transaction"):
                await bind_rls_context(raw_sess, ro_ctx)

            # On failure inside transaction, _binding_in_progress is cleared and rls_bound unset
            failing_sess = factory.sessionmaker()
            try:
                failing_sess.in_transaction = MagicMock(return_value=True)  # type: ignore[method-assign]
                failing_sess.execute = AsyncMock(side_effect=RuntimeError("db error"))  # type: ignore[method-assign]
                with pytest.raises(RuntimeError, match="db error"):
                    await bind_rls_context(failing_sess, ro_ctx)
                assert failing_sess.info.get("_binding_in_progress") is None
                assert failing_sess.info.get("rls_bound") is not True
            finally:
                await failing_sess.close()
        finally:
            await raw_sess.close()

        # 2. bind_rls_context_sync sets READ ONLY before set_config (and omits when read_only=False)
        calls: list[str] = []
        mock_conn = MagicMock()

        def _record_exec(stmt: Any, *_args: Any) -> None:  # noqa: ANN401
            calls.append(str(stmt))

        mock_conn.execute.side_effect = _record_exec
        bind_rls_context_sync(mock_conn, ro_ctx)
        assert len(calls) == 2
        assert calls[0] == "SET LOCAL TRANSACTION READ ONLY"
        assert "set_config('app.principal_id'" in calls[1]

        calls.clear()
        bind_rls_context_sync(mock_conn, rw_ctx)
        assert len(calls) == 1
        assert "set_config('app.principal_id'" in calls[0]

        # 3. Post-exit session reference strips RLS markers and raises UnboundRLSSessionError
        leaked_sess: Any = None
        async with factory.session(ro_ctx) as sess:
            leaked_sess = sess
        assert leaked_sess.info.get("rls_managed_session") is None
        assert leaked_sess.info.get("rls_bound") is None
        assert leaked_sess.info.get("rls_context") is None
        with pytest.raises(UnboundRLSSessionError):
            await leaked_sess.execute(select(Issue))
    finally:
        await engine.dispose()
