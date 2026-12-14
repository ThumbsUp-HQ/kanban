# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-737 (SEC-DBRLS-012, CWE-693).

Covers all 4 mandatory test categories:
1. Authorized Happy-Path Non-Regression (cli --static-only / --db-url, valid SET ROLE,
   bootstrap_cluster advisory lock, valid SQL migration bodies)
2. Exploit / Bypass Closure (SET ROLE SQL injection fail-closed, --db-url not shadowed by
   default=True, COMMIT/BEGIN and silent EXCEPTION WHEN OTHERS rejected, /tmp lock symlink
   attack prevented)
3. Environment & Mode Compatibility Parity (kanban-ctl db parity, offline/missing-DSN guards,
   unset/empty role, JSON output, comment/string literal SQL immunity)
4. Resource, Concurrency & Boundary Limits (AsyncEngine.dispose() in finally on success &
   error, SAVEPOINT-isolated kanban_app FORCE RLS on p6_09/p6_53 tables, concurrent
   bootstrap_cluster serialization and unlock-on-error)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from contextlib import contextmanager
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import asyncpg  # type: ignore[import-untyped]
import pytest
from sqlalchemy import text

from database.bootstrap import BOOTSTRAP_DIR, _to_asyncpg_kwargs, bootstrap_cluster
from database.migrations import env as migrations_env
from database.migrations import sqlfile as migrations_sqlfile
from database.migrations.cli import build_parser
from database.migrations.cli import main as migrations_cli_main
from database.migrations.validator import (
    LEGACY_SILENT_EXCEPTION_EXEMPTIONS,
    LEGACY_TRANSACTION_CONTROL_EXEMPTIONS,
    ValidationIssue,
    _check_ast_sql_calls,
    validate_migrations_full,
    validate_migrations_static,
)
from database.rls.context import RLSContext
from database.session import RLSSessionFactory, create_rls_engine
from database.testing.pg_harness import build_dsn

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sqlalchemy.engine import Connection
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


def _worker_superuser_dsn(pg_worker_db: AsyncEngine) -> str:
    """Build Unix-socket superuser DSN targeting the active worker test DB."""
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    user = os.environ.get("KB_TEST_PGUSER", "kanban_test")
    return build_dsn(database=db_name, host=socket_dir, user=user)


def _create_min_migration_repo(
    tmp_path: Path,
    sql_body: str,
    *,
    down_sql: str = "SELECT 1;\n",
) -> tuple[Path, Path]:
    """Create a minimal single-revision Alembic repo in tmp_path for validator tests."""
    db_dir = tmp_path / "database"
    versions_dir = db_dir / "migrations" / "versions"
    sql_dir = db_dir / "migrations" / "sql"
    versions_dir.mkdir(parents=True)
    sql_dir.mkdir(parents=True)

    (versions_dir / "p1_01_test_rev.py").write_text(
        "from database.migrations.sqlfile import execute_sql_file\n"
        'revision = "p1_01_test_rev"\n'
        "down_revision = None\n"
        "def upgrade() -> None:\n"
        '    execute_sql_file("p1_01_test_rev.up.sql")\n'
        "def downgrade() -> None:\n"
        '    execute_sql_file("p1_01_test_rev.down.sql")\n',
        encoding="utf-8",
    )
    (sql_dir / "p1_01_test_rev.up.sql").write_text(sql_body, encoding="utf-8")
    (sql_dir / "p1_01_test_rev.down.sql").write_text(down_sql, encoding="utf-8")

    alembic_ini = tmp_path / "alembic.ini"
    alembic_ini.write_text(
        f"[alembic]\nscript_location = {db_dir / 'migrations'}\nfile_template = %%(rev)s\n",
        encoding="utf-8",
    )
    return alembic_ini, db_dir


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cat1_positive_cli_static_and_live_full_validation(
    pg_worker_db: AsyncEngine,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Category 1 (Positive): --static-only runs static; --db-url runs full validation."""
    # 1. Explicit --static-only succeeds offline
    rc_static = migrations_cli_main(["check-migrations", "--static-only", "--json-out"])
    assert rc_static == 0
    static_payload = json.loads(capsys.readouterr().out)
    assert static_payload["valid"] is True
    assert static_payload["static_only"] is True
    assert len(static_payload["heads"]) == 1
    assert static_payload["heads"][0].startswith("p6_")
    assert static_payload["total_revisions"] >= 120

    # 2. Passing --db-url WITHOUT --static-only executes live validate_migrations_full()
    dsn = _worker_superuser_dsn(pg_worker_db)
    rc_full = await asyncio.to_thread(
        migrations_cli_main,
        ["check-migrations", "--db-url", dsn, "--json-out"],
    )
    assert rc_full == 0
    full_payload = json.loads(capsys.readouterr().out)
    assert full_payload["valid"] is True
    assert full_payload["static_only"] is False
    assert full_payload["issues"] == []


@pytest.mark.asyncio
async def test_cat1_positive_valid_set_role_and_bootstrap_cluster(
    pg_worker_db: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 1 (Positive): valid SET ROLE quotes safely; bootstrap uses PG advisory lock."""
    # 1. Valid role patterns accepted and safely double-quoted
    for role in ("kanban_migrator", "_role_1", "custom-migrator_2"):
        assert migrations_env.validate_migrator_role(role) == role
        assert migrations_env.quote_pg_identifier(role) == f'"{role}"'

    # 2. do_run_migrations executes quoted SET ROLE on a real PostgreSQL connection
    dsn = _worker_superuser_dsn(pg_worker_db)
    engine = create_rls_engine(dsn, pool_size=1, max_overflow=0)
    monkeypatch.setenv("KANBAN_MIGRATOR_SET_ROLE", "kanban_migrator")
    executed_roles: list[str] = []

    @contextmanager
    def _noop_tx() -> Iterator[None]:
        yield

    mock_ctx = MagicMock()
    mock_ctx.begin_transaction.side_effect = _noop_tx

    try:
        async with engine.connect() as conn:

            def _sync_exec(sync_conn: Connection) -> None:
                with patch.object(migrations_env, "context", mock_ctx):
                    migrations_env.do_run_migrations(sync_conn)
                row = sync_conn.execute(text("SELECT current_user")).scalar_one()
                executed_roles.append(str(row))

            await conn.run_sync(_sync_exec)
            await conn.rollback()
    finally:
        await engine.dispose()

    assert executed_roles == ["kanban_migrator"]
    mock_ctx.configure.assert_called_once()
    mock_ctx.run_migrations.assert_called_once()

    # 3. bootstrap_cluster succeeds idempotently without creating /tmp/.kb_bootstrap_cluster.lock
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    user = os.environ.get("KB_TEST_PGUSER", "kanban_test")
    pg_dsn = build_dsn(database="postgres", host=socket_dir, user=user)
    await bootstrap_cluster(pg_dsn)


def test_cat1_positive_valid_plpgsql_and_raise_exceptions_pass_validator(tmp_path: Path) -> None:
    """Category 1 (Positive): valid PL/pgSQL BEGIN...END and RAISE/RETURN handlers pass."""
    sql = """
    DO $$
    DECLARE
        v_prev TEXT := current_user;
    BEGIN
        PERFORM 1;
    EXCEPTION
        WHEN OTHERS THEN
            EXECUTE format('SET LOCAL ROLE %I', v_prev);
            RAISE;
    END $$;

    CREATE OR REPLACE FUNCTION test_valid_fn() RETURNS BOOLEAN
    LANGUAGE plpgsql AS $$
    BEGIN
        RETURN TRUE;
    EXCEPTION
        WHEN OTHERS THEN
            RETURN FALSE;
    END $$;
    """
    alembic_ini, db_dir = _create_min_migration_repo(tmp_path, sql)
    report = validate_migrations_static(alembic_ini_path=alembic_ini, base_dir=db_dir)
    assert report.valid is True, f"Unexpected issues: {report.issues}"


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure (SEC-DBRLS-012 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "malicious_role",
    [
        "kanban_migrator; DROP TABLE users--",
        'kanban_migrator"; SELECT 1--',
        "kanban_migrator\nSET ROLE postgres",
        "kanban_migrator\n",
        "1starts_with_digit",
        "-starts_with_dash",
        "UPPERCASE_ROLE",
        "role with spaces",
        "   ",
        "a" * 64,
    ],
)
def test_cat2_exploit_set_role_sql_injection_rejected_fail_closed(
    malicious_role: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 2 (Exploit): SQL injection and invalid role payloads fail closed."""
    monkeypatch.setenv("KANBAN_MIGRATOR_SET_ROLE", malicious_role)
    mock_conn = MagicMock()

    with pytest.raises(ValueError, match="Invalid KANBAN_MIGRATOR_SET_ROLE"):
        migrations_env.do_run_migrations(mock_conn)

    mock_conn.execute.assert_not_called()

    # sqlfile.execute_sql_file also rejects invalid KANBAN_MIGRATOR_SET_ROLE fail-closed
    mock_bind = MagicMock()
    with (
        patch("database.migrations.sqlfile.op.get_bind", return_value=mock_bind),
        pytest.raises(ValueError, match="Invalid KANBAN_MIGRATOR_SET_ROLE"),
    ):
        migrations_sqlfile.execute_sql_file("p6_53_harden_migration_governance_invariants.up.sql")
    mock_bind.connection.dbapi_connection.driver_connection.execute.assert_not_called()


def test_cat2_exploit_cli_static_only_not_shadowed_by_default() -> None:
    """Category 2 (Exploit): --static-only defaults to False so --db-url enforces live gate."""
    parser = build_parser()
    args = parser.parse_args(["check-migrations", "--db-url", "postgresql+asyncpg://localhost/db"])
    assert args.static_only is False


@pytest.mark.asyncio
async def test_cat2_exploit_live_validation_catches_unprotected_table_when_db_url_passed(
    pg_worker_db: AsyncEngine,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Category 2 (Exploit): check-migrations --db-url detects missing FORCE RLS in live catalog."""
    dsn = _worker_superuser_dsn(pg_worker_db)
    # Create an unprotected table inside pg_worker_db temporarily, run CLI, then clean up
    engine = create_rls_engine(dsn, pool_size=1, max_overflow=0)
    temp_table = f"sec_dbrls_012_probe_{uuid.uuid4().hex[:8]}"
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE TABLE public.{temp_table} (id INT PRIMARY KEY)"))

        rc = await asyncio.to_thread(
            migrations_cli_main,
            ["check-migrations", "--db-url", dsn, "--json-out"],
        )
        assert rc == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["valid"] is False
        assert payload["static_only"] is False
        assert any(
            issue["check"] == "force_rls_catalog" and issue["target"] == temp_table
            for issue in payload["issues"]
        )
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(f"DROP TABLE IF EXISTS public.{temp_table}"))
        await engine.dispose()


@pytest.mark.parametrize(
    "bad_tx_sql",
    [
        "ALTER TYPE object_kind ADD VALUE 'x';\nCOMMIT;\nBEGIN;\nSELECT 1;\n",
        "BEGIN TRANSACTION;\nSELECT 1;\nCOMMIT WORK;\n",
        "START TRANSACTION;\nSELECT 1;\nEND TRANSACTION;\n",
        "ROLLBACK;\n",
        "DO $$ BEGIN COMMIT; END $$;",
    ],
)
def test_cat2_exploit_validator_rejects_transaction_control_sql(
    tmp_path: Path,
    bad_tx_sql: str,
) -> None:
    """Category 2 (Exploit): COMMIT/BEGIN/START TRANSACTION/ROLLBACK fail static gate."""
    alembic_ini, db_dir = _create_min_migration_repo(tmp_path, bad_tx_sql)
    report = validate_migrations_static(alembic_ini_path=alembic_ini, base_dir=db_dir)
    assert report.valid is False
    assert any(issue.check == "transaction_control_in_migration" for issue in report.issues)


@pytest.mark.parametrize(
    "silent_exc_sql",
    [
        "DO $$ BEGIN PERFORM 1; EXCEPTION WHEN OTHERS THEN NULL; END $$;",
        (
            "DO $$ DECLARE v TEXT := current_user; BEGIN PERFORM 1; "
            "EXCEPTION WHEN OTHERS THEN EXECUTE format('SET LOCAL ROLE %I', v); END $$;"
        ),
        "DO $$ BEGIN PERFORM 1; EXCEPTION WHEN division_by_zero OR OTHERS THEN PERFORM 2; END $$;",
    ],
)
def test_cat2_exploit_validator_rejects_silent_exception_when_others(
    tmp_path: Path,
    silent_exc_sql: str,
) -> None:
    """Category 2 (Exploit): silent EXCEPTION WHEN OTHERS without RAISE/RETURN fails."""
    alembic_ini, db_dir = _create_min_migration_repo(tmp_path, silent_exc_sql)
    report = validate_migrations_static(alembic_ini_path=alembic_ini, base_dir=db_dir)
    assert report.valid is False
    assert any(issue.check == "silent_exception_when_others" for issue in report.issues)


@pytest.mark.asyncio
async def test_cat2_exploit_bootstrap_cluster_immune_to_tmp_symlink_lock_attack(
    tmp_path: Path,
) -> None:
    """Category 2 (Exploit): bootstrap_cluster never touches /tmp lock or os.open."""
    victim = tmp_path / "victim.txt"
    victim.write_text("UNTOUCHED", encoding="utf-8")

    # Verify source has zero /tmp lock path or os.open usage
    bootstrap_src = (BOOTSTRAP_DIR / "__init__.py").read_text(encoding="utf-8")
    assert "/tmp/.kb_bootstrap_cluster.lock" not in bootstrap_src
    assert "pg_advisory_lock" in bootstrap_src

    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    user = os.environ.get("KB_TEST_PGUSER", "kanban_test")
    pg_dsn = build_dsn(database="postgres", host=socket_dir, user=user)

    msg = "os.open must never be called by bootstrap_cluster"
    with patch("os.open", side_effect=AssertionError(msg)):
        await bootstrap_cluster(pg_dsn)

    assert victim.read_text(encoding="utf-8") == "UNTOUCHED"


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_cat3_env_mode_parity_static_fallback_and_comments_immunity(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 3 (Parity): --static-only + --db-url stays static; comments/literals are ignored."""
    # 1. --static-only overrides --db-url (does not connect to invalid DB URL)
    rc = migrations_cli_main(
        [
            "check-migrations",
            "--static-only",
            "--db-url",
            "postgresql+asyncpg://nonexistent-host-invalid:5432/no_db",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "OK:" in out

    # 2. Omitting --db-url runs static validation cleanly
    rc_no_url = migrations_cli_main(["check-migrations"])
    assert rc_no_url == 0
    assert "OK:" in capsys.readouterr().out

    # 3. Comments, single-quoted strings, and non-code dollar strings with COMMIT/BEGIN pass
    safe_sql = """
    -- COMMIT; BEGIN; EXCEPTION WHEN OTHERS THEN NULL;
    /* Nested /* COMMIT; */ BEGIN; */
    SELECT 'COMMIT; BEGIN; EXCEPTION WHEN OTHERS THEN NULL;';
    UPDATE agent_definitions
    SET system_instructions_md = $doc$
    # Sample doc
    COMMIT;
    BEGIN;
    EXCEPTION WHEN OTHERS THEN NULL;
    $doc$
    WHERE FALSE;
    """
    alembic_ini, db_dir = _create_min_migration_repo(tmp_path, safe_sql)
    report = validate_migrations_static(alembic_ini_path=alembic_ini, base_dir=db_dir)
    assert report.valid is True, f"Unexpected issues: {report.issues}"

    # 4. Offline mode & missing DSN guards fail closed
    with pytest.raises(RuntimeError, match="Offline mode is disabled"):
        migrations_env.run_migrations_offline()

    monkeypatch.delenv("KANBAN_MIGRATOR_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="KANBAN_MIGRATOR_DATABASE_URL is required"):
        asyncio.run(migrations_env.run_async_migrations())

    # 5. Formatter & unset/empty KANBAN_MIGRATOR_SET_ROLE compatibility
    formatter = migrations_env._AlembicSemanticFormatter("%(message)s")  # noqa: SLF001
    info_rec = logging.LogRecord("alembic", logging.INFO, "", 0, "ok", (), None)
    warn_rec = logging.LogRecord("alembic", logging.WARNING, "", 0, "warn", (), None)
    err_rec = logging.LogRecord("alembic", logging.ERROR, "", 0, "err", (), None)
    already_rec = logging.LogRecord("alembic", logging.INFO, "", 0, "👍 already", (), None)
    assert formatter.format(info_rec).startswith("👍 ")
    assert formatter.format(warn_rec).startswith("⛔ ")
    assert formatter.format(err_rec).startswith("❌ ")
    assert formatter.format(already_rec) == "👍 already"

    monkeypatch.delenv("KANBAN_MIGRATOR_SET_ROLE", raising=False)
    mock_conn = MagicMock()
    mock_ctx = MagicMock()

    @contextmanager
    def _noop_tx() -> Iterator[None]:
        yield

    mock_ctx.begin_transaction.side_effect = _noop_tx
    with patch.object(migrations_env, "context", mock_ctx):
        migrations_env.do_run_migrations(mock_conn)
    executed_sql = [str(c.args[0]) for c in mock_conn.execute.call_args_list]
    assert not any("SET ROLE" in s for s in executed_sql)
    assert migrations_env.quote_pg_identifier('ab"cd') == '"ab""cd"'


def test_cat3_legacy_exemption_sets_are_minimal_and_documented() -> None:
    """Category 3 (Parity): legacy exemption sets cover only the 3 known historical SQL files."""
    expected_tx = frozenset({"p6_09_scm_webhooks_and_outbound_bus.up.sql"})
    expected_exc = frozenset(
        {
            "p2_03_auth_provider_cards.down.sql",
            "p4_18_oauth_mcp_scoping.up.sql",
        }
    )
    assert set(LEGACY_TRANSACTION_CONTROL_EXEMPTIONS) == set(expected_tx)
    assert set(LEGACY_SILENT_EXCEPTION_EXEMPTIONS) == set(expected_exc)


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_cat4_cli_disposes_engine_on_success_and_exception(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Category 4 (Resources): _run_full_validation disposes AsyncEngine on success & error."""
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_session_cm = MagicMock()
    mock_session_cm.__aenter__ = AsyncMock(return_value=MagicMock())
    mock_session_cm.__aexit__ = AsyncMock(return_value=False)

    fake_report = MagicMock()
    fake_report.valid = True
    fake_report.heads = ["p6_53_harden_migration_governance_invariants"]
    fake_report.total_revisions = 120
    fake_report.issues = []

    with (
        patch("database.migrations.cli.create_rls_engine", return_value=mock_engine),
        patch("database.migrations.cli.AsyncSession", return_value=mock_session_cm),
        patch(
            "database.migrations.cli.validate_migrations_full",
            new=AsyncMock(return_value=fake_report),
        ),
    ):
        rc = migrations_cli_main(
            ["check-migrations", "--db-url", "postgresql+asyncpg://u@localhost/db"]
        )
        assert rc == 0
        assert mock_engine.dispose.await_count == 1
        assert "OK:" in capsys.readouterr().out

    mock_engine.dispose.reset_mock()
    with (
        patch("database.migrations.cli.create_rls_engine", return_value=mock_engine),
        patch("database.migrations.cli.AsyncSession", return_value=mock_session_cm),
        patch(
            "database.migrations.cli.validate_migrations_full",
            new=AsyncMock(side_effect=RuntimeError("boom")),
        ),
        pytest.raises(RuntimeError, match="boom"),
    ):
        migrations_cli_main(["check-migrations", "--db-url", "postgresql+asyncpg://u@localhost/db"])

    assert mock_engine.dispose.await_count == 1


@pytest.mark.asyncio
async def test_cat4_savepoint_rls_isolation_on_p6_09_p6_53_tables(
    pg_worker_db: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    """Category 4 (Boundary): SAVEPOINT-isolated kanban_app FORCE RLS holds on p6_09/p6_53."""
    # Verify FORCE RLS catalog bits on all 4 p6_09 tables under current DB
    res = await db_session.execute(
        text(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' "
            "  AND c.relname IN ('scm_artifacts', 'scm_webhook_deliveries', "
            "'webhook_subscriptions', 'webhook_deliveries')"
        )
    )
    rows = res.mappings().all()
    assert len(rows) == 4
    assert all(bool(r["relrowsecurity"]) and bool(r["relforcerowsecurity"]) for r in rows)

    # Verify least-privilege kanban_app + RLSSessionFactory fails closed across workspaces
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_rls_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    factory = RLSSessionFactory(app_engine)
    ctx = RLSContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4())
    try:
        async with factory.session(ctx) as sess:
            for stmt in (
                "SELECT count(*) FROM scm_artifacts",
                "SELECT count(*) FROM scm_webhook_deliveries",
                "SELECT count(*) FROM webhook_subscriptions",
                "SELECT count(*) FROM webhook_deliveries",
            ):
                count = await sess.scalar(text(stmt))
                assert count == 0
    finally:
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_cat4_concurrency_bootstrap_cluster_advisory_lock_and_unlock_on_error() -> None:
    """Category 4 (Concurrency): concurrent bootstrap_cluster calls serialize & unlock."""
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    user = os.environ.get("KB_TEST_PGUSER", "kanban_test")
    pg_dsn = build_dsn(database="postgres", host=socket_dir, user=user)

    # 1. Concurrent runs serialize cleanly without lock errors
    await asyncio.gather(*(bootstrap_cluster(pg_dsn) for _ in range(3)))

    # 2. Verify advisory lock is always unlocked even if SQL execution fails
    mock_conn = MagicMock()
    calls: list[str] = []

    async def _fake_execute(sql: str, *_args: object) -> None:
        calls.append(sql)
        if "CREATE ROLE" in sql or "ALTER ROLE" in sql:
            err_msg = "simulated_sql_error"
            raise RuntimeError(err_msg)

    mock_conn.execute = AsyncMock(side_effect=_fake_execute)
    mock_conn.close = AsyncMock()

    with (
        patch.object(asyncpg, "connect", new=AsyncMock(return_value=mock_conn)),
        pytest.raises(RuntimeError, match="simulated_sql_error"),
    ):
        await bootstrap_cluster("postgresql+asyncpg://postgres@localhost/postgres")

    assert any("pg_advisory_lock" in c for c in calls)
    assert any("pg_advisory_unlock" in c for c in calls)
    mock_conn.close.assert_awaited_once()
    parsed = _to_asyncpg_kwargs("postgresql+asyncpg://postgres@localhost:5432/postgres")
    assert parsed["port"] == 5432


def test_cat4_cli_new_migration_and_failure_reporting(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 4 (Coverage): cover cli new-migration, failure stderr, and sqlfile SET ROLE."""
    alembic_ini, db_dir = _create_min_migration_repo(tmp_path, "SELECT 1;\n")

    # 1. new-migration text output
    rc_new = migrations_cli_main(
        [
            "new-migration",
            "p1_02_added_tbl",
            "-m",
            "Add table",
            "--alembic-ini",
            str(alembic_ini),
            "--base-dir",
            str(db_dir),
        ]
    )
    assert rc_new == 0
    assert "Successfully generated migration 'p1_02_added_tbl'" in capsys.readouterr().out

    # 2. new-migration --json-out
    rc_json = migrations_cli_main(
        [
            "new-migration",
            "p1_03_added_json",
            "-m",
            "Add json table",
            "--alembic-ini",
            str(alembic_ini),
            "--base-dir",
            str(db_dir),
            "--json-out",
        ]
    )
    assert rc_json == 0
    created_payload = json.loads(capsys.readouterr().out)
    assert created_payload["status"] == "created"
    assert created_payload["rev_id"] == "p1_03_added_json"

    # 3. new-migration invalid rev_id returns exit code 2
    rc_err = migrations_cli_main(
        [
            "new-migration",
            "bad_rev",
            "-m",
            "Invalid",
            "--alembic-ini",
            str(alembic_ini),
            "--base-dir",
            str(db_dir),
        ]
    )
    assert rc_err == 2
    assert "Error creating migration" in capsys.readouterr().err

    # 4. check-migrations failure text output (non-json) prints FAILED to stderr
    (db_dir / "migrations" / "sql" / "orphan_bad.sql").write_text("COMMIT;\n", encoding="utf-8")
    rc_fail = migrations_cli_main(
        [
            "check-migrations",
            "--static-only",
            "--alembic-ini",
            str(alembic_ini),
            "--base-dir",
            str(db_dir),
        ]
    )
    assert rc_fail == 1
    err_out = capsys.readouterr().err
    assert "FAILED: Found" in err_out
    assert "sql_file_naming" in err_out

    # 5. sqlfile.execute_sql_file quotes valid KANBAN_MIGRATOR_SET_ROLE before & after SQL
    monkeypatch.setenv("KANBAN_MIGRATOR_SET_ROLE", "kanban_migrator")
    executed_raw: list[str] = []

    async def _fake_raw_exec(sql: str) -> None:
        executed_raw.append(sql)

    mock_bind = MagicMock()
    mock_bind.connection.dbapi_connection.driver_connection.execute = _fake_raw_exec
    with (
        patch("database.migrations.sqlfile.op.get_bind", return_value=mock_bind),
        patch.object(migrations_sqlfile, "await_only", side_effect=asyncio.run),
    ):
        migrations_sqlfile.execute_sql_file("p6_53_harden_migration_governance_invariants.down.sql")

    assert executed_raw[0] == 'SET ROLE "kanban_migrator"'
    assert executed_raw[-1] == 'SET ROLE "kanban_migrator"'


@pytest.mark.asyncio
async def test_cat4_validator_static_edge_cases_and_orm_drift_branches(tmp_path: Path) -> None:
    """Category 4 (Coverage): cover static edge cases and ORM drift branches."""
    db_dir = tmp_path / "database"
    versions_dir = db_dir / "migrations" / "versions"
    sql_dir = db_dir / "migrations" / "sql"
    versions_dir.mkdir(parents=True)
    sql_dir.mkdir(parents=True)

    # Multiple heads + bad rev naming + syntax error + missing SQL + orphaned SQL
    (versions_dir / "__init__.py").write_text("", encoding="utf-8")
    (versions_dir / "bad_rev_a.py").write_text(
        "from database.migrations.sqlfile import execute_sql_file\n"
        'revision = "bad_rev_a"\n'
        "down_revision = None\n"
        "def upgrade() -> None:\n"
        '    execute_sql_file("p1_01_missing.up.sql")\n',
        encoding="utf-8",
    )
    (versions_dir / "p1_02_head_two.py").write_text(
        "from database.migrations.sqlfile import execute_sql_file\n"
        'revision = "p1_02_head_two"\n'
        "down_revision = None\n"
        "def upgrade() -> None:\n"
        '    execute_sql_file("p1_02_head_two.up.sql")\n',
        encoding="utf-8",
    )
    (sql_dir / "p1_02_head_two.up.sql").write_text(
        """
        /* outer /* nested */ comment */
        SELECT 'it''s fine', $unclosed, $a, $$
        ;
        DO $$
        BEGIN
            IF TRUE THEN
                LOOP
                    EXIT;
                END LOOP;
            END IF;
        EXCEPTION
            WHEN OTHERS THEN
                IF TRUE THEN
                    RAISE;
                END IF;
        END $$;
        DO $$
        BEGIN
            PERFORM 1;
        EXCEPTION
            WHEN OTHERS THEN
                NULL;
            WHEN division_by_zero THEN
                RAISE;
        END $$;
        """,
        encoding="utf-8",
    )
    (sql_dir / "p1_02_head_two.down.sql").write_text("-- eof comment", encoding="utf-8")

    alembic_ini = tmp_path / "alembic.ini"
    alembic_ini.write_text(
        f"[alembic]\nscript_location = {db_dir / 'migrations'}\nfile_template = %%(rev)s\n",
        encoding="utf-8",
    )

    report = validate_migrations_static(alembic_ini_path=alembic_ini, base_dir=db_dir)
    assert report.valid is False
    checks = {issue.check for issue in report.issues}
    assert {
        "single_head",
        "revision_id_naming",
        "missing_sql_file",
        "orphaned_sql_file",
        "silent_exception_when_others",
    } <= checks

    # Also test _check_ast_sql_calls syntax error path directly
    broken_py = tmp_path / "broken_syntax.py"
    broken_py.write_text("def broken(:\n", encoding="utf-8")
    syntax_issues: list[ValidationIssue] = []
    _check_ast_sql_calls(broken_py, set(), syntax_issues)
    assert any(i.check == "python_syntax" for i in syntax_issues)

    # Cover validate_migrations_full ORM drift branches
    alembic_ini2, db_dir2 = _create_min_migration_repo(tmp_path / "full", "SELECT 1;\n")
    mock_session = MagicMock()
    rls_res = MagicMock()
    rls_res.mappings.return_value.all.return_value = [
        {"relname": "bad_tbl", "relrowsecurity": False, "relforcerowsecurity": False}
    ]
    cols_res = MagicMock()
    cols_res.mappings.return_value.all.return_value = [
        {"table_name": "workspaces", "column_name": "id", "is_nullable": "YES"},
        {"table_name": "workspaces", "column_name": "extra_col", "is_nullable": "YES"},
    ]
    mock_session.execute = AsyncMock(side_effect=[rls_res, cols_res])

    full_report = await validate_migrations_full(
        mock_session,
        alembic_ini_path=alembic_ini2,
        base_dir=db_dir2,
    )
    assert full_report.valid is False
    full_checks = {issue.check for issue in full_report.issues}
    assert {
        "force_rls_catalog",
        "orm_table_existence",
        "orm_column_drift",
        "orm_nullability_drift",
    } <= full_checks
