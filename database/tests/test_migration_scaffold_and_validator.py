# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for migration scaffolding, static/full validator, CLI, and build hygiene."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from database.migrations.cli import main as cli_main
from database.migrations.scaffold import (
    IDENTIFIER_PATTERN,
    MIGRATION_REVISION_PATTERN,
    scaffold_migration,
)
from database.migrations.validator import (
    LEGACY_SILENT_EXCEPTION_EXEMPTIONS,
    LEGACY_TRANSACTION_CONTROL_EXEMPTIONS,
    ValidationIssue,
    _check_ast_sql_calls,
    _check_migration_sql_safety,
    _consume_block_comment,
    _consume_double_quoted,
    _consume_single_quoted,
    _extract_exception_handler_tokens,
    _is_code_dollar_prefix,
    _strip_sql_comments_and_literals,
    validate_migrations_full,
    validate_migrations_static,
)
from database.models import Base

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_repo(
    tmp_path: Path,
    *,
    up_sql: str = "SELECT 1;\n",
    down_sql: str = "SELECT 1;\n",
    rev_id: str = "p1_01_baseline",
    version_py: str | None = None,
) -> tuple[Path, Path]:
    """Create a minimal hermetic Alembic migration repository under tmp_path."""
    db_dir = tmp_path / "database"
    versions_dir = db_dir / "migrations" / "versions"
    sql_dir = db_dir / "migrations" / "sql"
    versions_dir.mkdir(parents=True, exist_ok=True)
    sql_dir.mkdir(parents=True, exist_ok=True)

    if version_py is None:
        version_py = (
            "from collections.abc import Sequence\n"
            "from database.migrations.sqlfile import execute_sql_file\n"
            f'revision: str = "{rev_id}"\n'
            "down_revision: str | None = None\n"
            "branch_labels: str | Sequence[str] | None = None\n"
            "depends_on: str | Sequence[str] | None = None\n"
            "def upgrade() -> None:\n"
            f'    execute_sql_file("{rev_id}.up.sql")\n'
            "def downgrade() -> None:\n"
            f'    execute_sql_file("{rev_id}.down.sql")\n'
        )
    (versions_dir / f"{rev_id}.py").write_text(version_py, encoding="utf-8")
    (sql_dir / f"{rev_id}.up.sql").write_text(up_sql, encoding="utf-8")
    (sql_dir / f"{rev_id}.down.sql").write_text(down_sql, encoding="utf-8")

    alembic_ini = tmp_path / "alembic.ini"
    alembic_ini.write_text(
        f"[alembic]\nscript_location = {db_dir / 'migrations'}\nfile_template = %%(rev)s\n",
        encoding="utf-8",
    )
    return alembic_ini, db_dir


# ---------------------------------------------------------------------------
# Scaffold hardening tests
# ---------------------------------------------------------------------------


def test_scaffold_rejects_bad_identifiers_and_enforces_length(tmp_path: Path) -> None:
    """Validate table/func names against ^[a-z][a-z0-9_]{0,45}$ (idx <= 63 chars)."""
    alembic_ini, db_dir = _make_repo(tmp_path)

    for bad in ("1table", "Upper", "a;DROP TABLE x", "a" * 47, "", "bad-name"):
        with pytest.raises(ValueError, match="Invalid table name"):
            scaffold_migration(
                "p1_02_ok_slug",
                "bad table",
                table=bad,
                alembic_ini_path=alembic_ini,
                base_dir=db_dir,
            )

    with pytest.raises(ValueError, match="Invalid function name"):
        scaffold_migration(
            "p1_02_ok_slug",
            "bad func",
            table="1bad_func",
            template="func",
            alembic_ini_path=alembic_ini,
            base_dir=db_dir,
        )

    # Derived slug from rev_id is also validated
    with pytest.raises(ValueError, match="Invalid table name"):
        scaffold_migration(
            "p1_02_9starts_digit",
            "derived bad",
            alembic_ini_path=alembic_ini,
            base_dir=db_dir,
        )

    # Exact max length (46 chars -> idx_<46>_workspace_id = 63 chars) succeeds
    max_name = "a" * 46
    assert IDENTIFIER_PATTERN.match(max_name) is not None
    assert len(f"idx_{max_name}_workspace_id") == 63
    result = scaffold_migration(
        "p1_02_max_len",
        "max len table",
        table=max_name,
        alembic_ini_path=alembic_ini,
        base_dir=db_dir,
    )
    up_sql = result.up_sql_file.read_text(encoding="utf-8")
    assert f"idx_{max_name}_workspace_id" in up_sql
    assert f"REVOKE ALL ON TABLE {max_name} FROM PUBLIC;" in up_sql
    assert f"ALTER TABLE {max_name} FORCE ROW LEVEL SECURITY;" in up_sql


def test_scaffold_escapes_docstring_breakout_and_quotes(tmp_path: Path) -> None:
    """Message containing triple quotes, backslashes, and newlines cannot inject Python."""
    alembic_ini, db_dir = _make_repo(tmp_path)
    evil_msg = 'desc"""\nimport os\nos.system("id")\n"""\\\'tail"'
    result = scaffold_migration(
        "p1_02_safe_msg",
        evil_msg,
        alembic_ini_path=alembic_ini,
        base_dir=db_dir,
    )
    code = result.version_file.read_text(encoding="utf-8")
    tree = ast.parse(code)
    imports = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert len(imports) == 2
    assert isinstance(tree.body[0], ast.Expr)
    assert isinstance(tree.body[0].value, ast.Constant)
    # Static validator must approve the generated version + SQL files
    report = validate_migrations_static(alembic_ini_path=alembic_ini, base_dir=db_dir)
    assert report.valid is True, f"Unexpected issues: {report.issues}"


def test_scaffold_rejects_bad_head_multiple_heads_existing_and_symlinks(tmp_path: Path) -> None:
    """Fail closed on invalid heads, branching heads, existing targets, and symlinks."""
    # Multiple heads
    ini_multi, db_multi = _make_repo(tmp_path / "multi")
    (db_multi / "migrations" / "versions" / "p1_02_branch.py").write_text(
        'revision = "p1_02_branch"\ndown_revision = None\n',
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="2 heads"):
        scaffold_migration("p1_03_next", "x", alembic_ini_path=ini_multi, base_dir=db_multi)

    # Invalid existing head pattern
    ini_badhead, db_badhead = _make_repo(tmp_path / "badhead", rev_id="bad_head_id")
    assert MIGRATION_REVISION_PATTERN.match("bad_head_id") is None
    with pytest.raises(RuntimeError, match="does not match pattern"):
        scaffold_migration("p1_02_next", "x", alembic_ini_path=ini_badhead, base_dir=db_badhead)

    # Existing output file
    ini_exist, db_exist = _make_repo(tmp_path / "exist")
    scaffold_migration("p1_02_dup", "first", alembic_ini_path=ini_exist, base_dir=db_exist)
    with pytest.raises(FileExistsError, match="Target file already exists"):
        scaffold_migration("p1_02_dup", "second", alembic_ini_path=ini_exist, base_dir=db_exist)

    # Dangling symlink on output path
    ini_sym, db_sym = _make_repo(tmp_path / "sym")
    sym_target = db_sym / "migrations" / "sql" / "p1_02_sym.up.sql"
    sym_target.symlink_to(tmp_path / "nonexistent_outside.sql")
    with pytest.raises(ValueError, match="symlink output path"):
        scaffold_migration("p1_02_sym", "sym", alembic_ini_path=ini_sym, base_dir=db_sym)

    # Symlink on directory
    ini_dsym, db_dsym = _make_repo(tmp_path / "dsym")
    tests_parent = db_dsym / "tests"
    outside = tmp_path / "outside_tests"
    outside.mkdir()
    tests_parent.symlink_to(outside)
    with pytest.raises(ValueError, match="symlink directory"):
        scaffold_migration("p1_02_dsym", "dsym", alembic_ini_path=ini_dsym, base_dir=db_dsym)


def test_scaffold_templates_isolated_and_func_default_names(tmp_path: Path) -> None:
    """Verify isolated and func templates work cleanly when table is omitted."""
    ini_iso, db_iso = _make_repo(tmp_path / "iso")
    res_iso = scaffold_migration(
        "p1_02_iso_tbl",
        "iso",
        template="isolated",
        alembic_ini_path=ini_iso,
        base_dir=db_iso,
    )
    assert "REVOKE ALL ON iso_tbl FROM PUBLIC, kanban_app, app_rls_reader;" in (
        res_iso.up_sql_file.read_text(encoding="utf-8")
    )
    assert validate_migrations_static(alembic_ini_path=ini_iso, base_dir=db_iso).valid is True

    ini_fn, db_fn = _make_repo(tmp_path / "fn")
    res_fn = scaffold_migration(
        "p1_02_fn_check",
        "fn",
        template="func",
        alembic_ini_path=ini_fn,
        base_dir=db_fn,
    )
    fn_sql = res_fn.up_sql_file.read_text(encoding="utf-8")
    assert "CREATE OR REPLACE FUNCTION kb_auth.fn_check(" in fn_sql
    assert "SET search_path = pg_catalog, public" in fn_sql
    assert "REVOKE ALL ON FUNCTION kb_auth.fn_check(UUID) FROM PUBLIC;" in fn_sql
    assert validate_migrations_static(alembic_ini_path=ini_fn, base_dir=db_fn).valid is True


# ---------------------------------------------------------------------------
# Validator hardening tests
# ---------------------------------------------------------------------------


def test_validator_report_serialization_and_static_errors(tmp_path: Path) -> None:
    """Cover ValidationReport serialization and single_head/naming/orphan/syntax checks."""
    ini_ok, db_ok = _make_repo(tmp_path / "ok")
    ok_report = validate_migrations_static(alembic_ini_path=ini_ok, base_dir=db_ok)
    assert ok_report.valid is True
    data = ok_report.to_dict()
    assert data["valid"] is True
    assert json.loads(ok_report.to_json())["heads"] == ["p1_01_baseline"]

    # Bad revision name, bad SQL name, orphan SQL, missing SQL
    bad_ver = (
        "from database.migrations.sqlfile import execute_sql_file\n"
        'revision = "bad_rev"\n'
        "down_revision = None\n"
        "def upgrade() -> None:\n"
        '    execute_sql_file("p1_01_missing.up.sql")\n'
    )
    ini_bad, db_bad = _make_repo(tmp_path / "bad", rev_id="bad_rev", version_py=bad_ver)
    (db_bad / "migrations" / "sql" / "weird.sql").write_text("SELECT 1;\n", encoding="utf-8")
    bad_report = validate_migrations_static(alembic_ini_path=ini_bad, base_dir=db_bad)
    checks = {issue.check for issue in bad_report.issues}
    assert bad_report.valid is False
    assert "revision_id_naming" in checks
    assert "sql_file_naming" in checks
    assert "missing_sql_file" in checks
    assert "orphaned_sql_file" in checks

    # Branching heads
    (db_bad / "migrations" / "versions" / "p1_02_other.py").write_text(
        'revision = "p1_02_other"\ndown_revision = None\n',
        encoding="utf-8",
    )
    branch_report = validate_migrations_static(alembic_ini_path=ini_bad, base_dir=db_bad)
    assert "single_head" in {i.check for i in branch_report.issues}

    # Python syntax error via AST helper directly (Alembic exec_module rejects SyntaxError)
    syn_file = tmp_path / "p1_01_broken.py"
    syn_file.write_text("def broken(:\n", encoding="utf-8")
    syn_issues: list[ValidationIssue] = []
    assert _check_ast_sql_calls(syn_file, set(), syn_issues) == set()
    assert [i.check for i in syn_issues] == ["python_syntax"]


def test_validator_ast_rejects_unsafe_imports_aliases_and_calls(tmp_path: Path) -> None:
    """AST checker rejects non-allowlisted imports, aliases, op.execute, and dynamic calls."""
    cases = [
        ("import os\n", "unsafe_migration_import"),
        ("from os import system as execute_sql_file\n", "unsafe_migration_import"),
        (
            "from database.migrations.sqlfile import execute_sql_file as run_sql\n",
            "unsafe_migration_import",
        ),
        ("from .sqlfile import execute_sql_file\n", "unsafe_migration_import"),
        (
            (
                "from database.migrations.sqlfile import execute_sql_file\n"
                "def upgrade() -> None:\n"
                "    f = 'p1_01_baseline.up.sql'\n"
                "    execute_sql_file(f)\n"
            ),
            "unsafe_migration_call",
        ),
        (
            (
                "from database.migrations.sqlfile import execute_sql_file\n"
                "def upgrade() -> None:\n"
                "    execute_sql_file(name='p1_01_baseline.up.sql')\n"
            ),
            "unsafe_migration_call",
        ),
        ("def upgrade() -> None:\n    op.execute('SELECT 1')\n", "unsafe_migration_call"),
        ("def upgrade() -> None:\n    eval('1+1')\n", "unsafe_migration_call"),
    ]
    for idx, (ver_code, expected_check) in enumerate(cases):
        py_file = tmp_path / f"p1_01_ast_{idx}.py"
        py_file.write_text(ver_code, encoding="utf-8")
        issues: list[ValidationIssue] = []
        _check_ast_sql_calls(py_file, {"p1_01_baseline.up.sql"}, issues)
        checks = {i.check for i in issues}
        assert expected_check in checks, f"case {idx}: expected {expected_check}, got {checks}"


def test_validator_lexer_handles_escapes_identifiers_and_dollar_blocks() -> None:
    """Cover comments, E'...' escapes, double-quoted identifiers, and dollar-quote edge cases."""
    assert _consume_block_comment("/* a /* b */ c */x", 0) == (17, 0)
    assert _consume_block_comment("/* a\nb */x", 0) == (9, 1)
    assert _consume_single_quoted("'a''b\nc'x", 0, allow_backslash=False) == (8, 1)
    assert _consume_single_quoted("'unterminated\n", 0, allow_backslash=False) == (14, 1)
    assert _consume_single_quoted("'a\\'b\n\\n'x", 0, allow_backslash=True) == (9, 1)
    assert _consume_single_quoted("'trailing\\", 0, allow_backslash=True) == (10, 0)
    assert _consume_double_quoted('"col""name\n"x', 0) == (12, 1)
    assert _consume_double_quoted('"unterminated', 0) == (13, 0)

    assert _is_code_dollar_prefix([]) is False
    assert _is_code_dollar_prefix(["SELECT 1;"]) is False
    assert _is_code_dollar_prefix(["DO "]) is True
    assert _is_code_dollar_prefix(["DO LANGUAGE plpgsql "]) is True
    assert _is_code_dollar_prefix(["EXECUTE "]) is True
    assert _is_code_dollar_prefix(["AS "]) is True
    assert _is_code_dollar_prefix(["SET x = "]) is False
    assert _is_code_dollar_prefix(["x" * 140 + " DO "]) is True

    # E'...' escape cannot hide trailing COMMIT; and identifier ending in e is preserved
    stripped = _strip_sql_comments_and_literals(
        "SELECT E'foo\\' ; -- not comment\nbar', foo_e'x', \"co--m'm$\", $1, $open_tag\n-- eof"
    )
    assert "COMMIT" not in stripped
    assert "_ident_" in stripped
    assert "$1" in stripped
    assert "$open_tag" in stripped

    # Dollar blocks with DO LANGUAGE plpgsql and EXECUTE $q$ are parsed recursively
    sql_exec = "DO LANGUAGE plpgsql $$ BEGIN EXECUTE $q$ SELECT 'COMMIT;' ; $q$; END $$;"
    assert "COMMIT" not in _strip_sql_comments_and_literals(sql_exec)

    sql_bad_exec = "DO LANGUAGE plpgsql $$ BEGIN EXECUTE $q$ COMMIT; $q$; END $$;"
    assert "COMMIT;" in _strip_sql_comments_and_literals(sql_bad_exec)


def test_validator_sql_safety_tx_exception_and_null_rules(tmp_path: Path) -> None:
    """Verify tx control, silent/info-only EXCEPTION, IF EXISTS depth, and bare NULL checks."""
    # 1. DO LANGUAGE plpgsql and EXECUTE $q$ containing COMMIT;
    f_tx = tmp_path / "p9_01_tx.up.sql"
    f_tx.write_text(
        "DO LANGUAGE plpgsql $$ BEGIN EXECUTE $q$ COMMIT; $q$; END $$;\n",
        encoding="utf-8",
    )
    tx_issues: list[ValidationIssue] = []
    _check_migration_sql_safety(f_tx.name, f_tx, tx_issues)
    assert [i.check for i in tx_issues] == ["transaction_control_in_migration"]

    # 2. RAISE NOTICE/INFO/WARNING/LOG/DEBUG do NOT satisfy EXCEPTION WHEN OTHERS
    for level in ("NOTICE", "INFO", "WARNING", "LOG", "DEBUG"):
        f_exc = tmp_path / f"p9_02_{level.lower()}.up.sql"
        f_exc.write_text(
            f"DO $$ BEGIN PERFORM 1; EXCEPTION WHEN OTHERS THEN RAISE {level} 'x'; END $$;\n",
            encoding="utf-8",
        )
        issues: list[ValidationIssue] = []
        _check_migration_sql_safety(f_exc.name, f_exc, issues)
        assert [i.check for i in issues] == ["silent_exception_when_others"], level

    # 3. Bare RAISE; and RETURN satisfy EXCEPTION WHEN OTHERS
    for stmt in ("RAISE;", "RAISE EXCEPTION 'boom';", "RETURN FALSE;"):
        f_ok = tmp_path / "p9_03_ok.up.sql"
        f_ok.write_text(
            f"DO $$ BEGIN PERFORM 1; EXCEPTION WHEN OTHERS THEN {stmt} END $$;\n",
            encoding="utf-8",
        )
        issues_ok: list[ValidationIssue] = []
        _check_migration_sql_safety(f_ok.name, f_ok, issues_ok)
        assert issues_ok == [], stmt

    # 4. IF [NOT] EXISTS and END IF/LOOP/CASE inside handler do not bleed past END;
    handler_tokens = _extract_exception_handler_tokens(
        " DROP TABLE IF EXISTS foo; CREATE TABLE IF NOT EXISTS bar (id int); "
        "IF true THEN LOOP EXIT; END LOOP; END IF; "
        "CASE 1 WHEN 1 THEN PERFORM 1; END CASE; END; RAISE EXCEPTION 'outside';"
    )
    assert "OUTSIDE" not in handler_tokens
    assert "RAISE" not in handler_tokens

    # Multiple WHEN clauses terminate handler cleanly
    when_tokens = _extract_exception_handler_tokens(" PERFORM 1; WHEN unique_violation THEN RAISE;")
    assert "RAISE" not in when_tokens

    # 5. Bare = NULL without SET or predicate keyword is rejected (last_pred_idx == -1 fix)
    f_null = tmp_path / "p9_04_bare_null.up.sql"
    f_null.write_text("v_ok := (a = NULL);\n", encoding="utf-8")
    null_issues: list[ValidationIssue] = []
    _check_migration_sql_safety(f_null.name, f_null, null_issues)
    assert [i.check for i in null_issues] == ["null_comparison_in_migration"]


def test_validator_sql_safety_secdef_grants_and_exemptions(tmp_path: Path) -> None:
    """Verify SECURITY DEFINER search_path, .up.sql GRANT TO PUBLIC, and legacy exemptions."""
    f_sd1 = tmp_path / "p9_05_sd_create.up.sql"
    f_sd1.write_text(
        "CREATE OR REPLACE FUNCTION kb_auth.bad() RETURNS void LANGUAGE plpgsql "
        "SECURITY DEFINER AS $$ BEGIN RETURN; END $$;\n",
        encoding="utf-8",
    )
    sd1_issues: list[ValidationIssue] = []
    _check_migration_sql_safety(f_sd1.name, f_sd1, sd1_issues)
    assert [i.check for i in sd1_issues] == ["security_definer_missing_search_path"]

    f_sd2 = tmp_path / "p9_06_sd_alter.up.sql"
    f_sd2.write_text("ALTER FUNCTION kb_auth.bad() SECURITY DEFINER;\n", encoding="utf-8")
    sd2_issues: list[ValidationIssue] = []
    _check_migration_sql_safety(f_sd2.name, f_sd2, sd2_issues)
    assert [i.check for i in sd2_issues] == ["security_definer_missing_search_path"]

    f_grant_up = tmp_path / "p9_07_grant.up.sql"
    f_grant_up.write_text(
        "GRANT EXECUTE ON FUNCTION public.f() TO kanban_app, PUBLIC;\n",
        encoding="utf-8",
    )
    grant_up_issues: list[ValidationIssue] = []
    _check_migration_sql_safety(f_grant_up.name, f_grant_up, grant_up_issues)
    assert [i.check for i in grant_up_issues] == ["grant_to_public_in_migration"]

    f_grant_down = tmp_path / "p9_07_grant.down.sql"
    f_grant_down.write_text(
        "GRANT EXECUTE ON FUNCTION public.f() TO PUBLIC;\n",
        encoding="utf-8",
    )
    grant_down_issues: list[ValidationIssue] = []
    _check_migration_sql_safety(f_grant_down.name, f_grant_down, grant_down_issues)
    assert grant_down_issues == []

    for name in LEGACY_TRANSACTION_CONTROL_EXEMPTIONS:
        f_leg = tmp_path / name
        f_leg.write_text("COMMIT; BEGIN;\n", encoding="utf-8")
        leg_issues: list[ValidationIssue] = []
        _check_migration_sql_safety(f_leg.name, f_leg, leg_issues)
        assert leg_issues == []
    for name in LEGACY_SILENT_EXCEPTION_EXEMPTIONS:
        f_leg = tmp_path / name
        f_leg.write_text(
            "DO $$ BEGIN EXCEPTION WHEN OTHERS THEN RAISE NOTICE 'old'; END $$;\n",
            encoding="utf-8",
        )
        leg_issues = []
        _check_migration_sql_safety(f_leg.name, f_leg, leg_issues)
        assert leg_issues == []


async def test_validate_migrations_full_detects_rls_and_orm_drift(tmp_path: Path) -> None:
    """Mocked live catalog check catches missing FORCE RLS, missing table, column & null drift."""
    ini, db_dir = _make_repo(tmp_path)

    sample_table = next(iter(Base.metadata.tables.keys()))
    sample_cols = Base.metadata.tables[sample_table].columns
    col_rows = [
        {
            "table_name": sample_table,
            "column_name": col.name,
            "is_nullable": "NO" if col.nullable else "YES",
        }
        for col in sample_cols
    ]
    col_rows.append(
        {"table_name": sample_table, "column_name": "extra_db_col", "is_nullable": "YES"}
    )

    rls_result = MagicMock()
    rls_result.mappings.return_value.all.return_value = [
        {"relname": sample_table, "relrowsecurity": True, "relforcerowsecurity": False}
    ]
    cols_result = MagicMock()
    cols_result.mappings.return_value.all.return_value = col_rows

    session = AsyncMock()
    session.execute.side_effect = [rls_result, cols_result]

    report = await validate_migrations_full(session, alembic_ini_path=ini, base_dir=db_dir)
    assert report.static_only is False
    assert report.valid is False
    checks = {i.check for i in report.issues}
    assert "force_rls_catalog" in checks
    assert "orm_table_existence" in checks
    assert "orm_column_drift" in checks
    assert "orm_nullability_drift" in checks


# ---------------------------------------------------------------------------
# CLI hardening tests
# ---------------------------------------------------------------------------


def test_cli_new_migration_and_check_migrations_flags(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover new-migration, static-only fallback warning, --full fail-closed, and full mock."""
    ini, db_dir = _make_repo(tmp_path)

    # new-migration text output
    rc = cli_main(
        [
            "new-migration",
            "p1_02_cli_a",
            "-m",
            "cli test",
            "--alembic-ini",
            str(ini),
            "--base-dir",
            str(db_dir),
        ]
    )
    assert rc == 0
    assert "Successfully generated migration 'p1_02_cli_a'" in capsys.readouterr().out

    # new-migration --json-out
    rc = cli_main(
        [
            "new-migration",
            "p1_03_cli_b",
            "-m",
            "cli json",
            "--alembic-ini",
            str(ini),
            "--base-dir",
            str(db_dir),
            "--json-out",
        ]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["status"] == "created"

    # new-migration invalid rev_id -> exit 2
    rc = cli_main(
        [
            "new-migration",
            "bad_id",
            "-m",
            "bad",
            "--alembic-ini",
            str(ini),
            "--base-dir",
            str(db_dir),
        ]
    )
    assert rc == 2
    assert "Error creating migration:" in capsys.readouterr().err

    # check-migrations without --db-url or --static-only emits stderr notice
    rc = cli_main(["check-migrations", "--alembic-ini", str(ini), "--base-dir", str(db_dir)])
    captured = capsys.readouterr()
    assert rc == 0
    assert "OK:" in captured.out
    assert "Static-only check: --db-url not provided" in captured.err

    # check-migrations --json-out
    rc = cli_main(
        [
            "check-migrations",
            "--static-only",
            "--json-out",
            "--alembic-ini",
            str(ini),
            "--base-dir",
            str(db_dir),
        ]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True

    # --full + --static-only fails closed (exit 2)
    rc = cli_main(["check-migrations", "--full", "--static-only"])
    assert rc == 2
    assert "cannot be combined" in capsys.readouterr().err

    # --full / --require-db without --db-url or DATABASE_URL fails closed (exit 2)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    rc = cli_main(["check-migrations", "--require-db"])
    assert rc == 2
    assert "requires --db-url or DATABASE_URL" in capsys.readouterr().err

    # --full with DATABASE_URL runs full validation
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_session_cm = MagicMock()
    mock_session_cm.__aenter__ = AsyncMock(return_value=AsyncMock())
    mock_session_cm.__aexit__ = AsyncMock(return_value=False)

    fake_report = validate_migrations_static(alembic_ini_path=ini, base_dir=db_dir)
    fake_report.static_only = False

    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u@localhost/db")
    with (
        patch("database.migrations.cli.create_rls_engine", return_value=mock_engine),
        patch("database.migrations.cli.AsyncSession", return_value=mock_session_cm),
        patch(
            "database.migrations.cli.validate_migrations_full",
            new=AsyncMock(return_value=fake_report),
        ),
    ):
        rc = cli_main(
            [
                "check-migrations",
                "--full",
                "--alembic-ini",
                str(ini),
                "--base-dir",
                str(db_dir),
            ]
        )
    assert rc == 0
    assert "OK:" in capsys.readouterr().out

    # --db-url explicit failing report prints FAILED to stderr
    fake_fail = validate_migrations_static(alembic_ini_path=ini, base_dir=db_dir)
    fake_fail.valid = False
    fake_fail.issues = [
        ValidationIssue(check="force_rls_catalog", severity="error", message="missing FORCE RLS")
    ]
    with (
        patch("database.migrations.cli.create_rls_engine", return_value=mock_engine),
        patch("database.migrations.cli.AsyncSession", return_value=mock_session_cm),
        patch(
            "database.migrations.cli.validate_migrations_full",
            new=AsyncMock(return_value=fake_fail),
        ),
    ):
        rc = cli_main(
            [
                "check-migrations",
                "--db-url",
                "postgresql+asyncpg://u@localhost/db",
                "--alembic-ini",
                str(ini),
                "--base-dir",
                str(db_dir),
            ]
        )
    assert rc == 1
    assert "FAILED: Found 1" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# .dockerignore & Makefile supply-chain invariants
# ---------------------------------------------------------------------------


def test_dockerignore_hardening_and_required_build_files() -> None:
    """Verify nested secret/artifact exclusions while preserving Docker build inputs."""
    lines = {
        line.strip()
        for line in (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    required_entries = {
        "**/.env*",
        "**/*.pem",
        "**/*.key",
        "**/keyring.json",
        "**/TOOLS.md",
        "**/.local",
        "**/dist",
        "**/build",
        "!kanban/web/build",
        "!kanban/web/build/**",
        "cosign.key",
        ".secret-scan-baseline.json",
        "security/",
        "scripts/",
        ".forgejo/",
        ".github/",
        "**/*.p12",
        "**/*.pfx",
        "**/*.jks",
        "**/id_rsa*",
        "**/id_ed25519*",
        "**/*.kbbak",
        "**/*.dump",
        "**/*.sqlite*",
        "**/.ci-tmp",
        ".kb-pgsock",
        "coverage.xml",
        ".coverage*",
        "**/coverage",
    }
    missing = required_entries - lines
    assert not missing, f"Missing .dockerignore rules: {sorted(missing)}"

    # Ensure build-critical paths are never ignored
    for forbidden in (".npmrc", "license-allowlist.toml", "deploy/seccomp", "deploy/standalone"):
        assert not any(forbidden in entry for entry in lines), f"Must not ignore {forbidden}"


def test_makefile_uses_env_export_and_temp_compose_staging() -> None:
    """Verify Makefile avoids shell interpolation of REV/MSG/IMAGE and repo secret writes."""
    text = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "db-new-migration: export REV := $(value REV)" in text
    assert "db-new-migration: export MSG := $(value MSG)" in text
    assert '"--message=$$MSG" -- "$$REV"' in text
    assert "image-check-no-secrets: export IMAGE := $(value IMAGE)" in text
    assert '-- "$$IMAGE"' in text
    assert "$(REV)" not in text.replace("export REV := $(value REV)", "")
    assert '"$(MSG)"' not in text
    assert '"$(IMAGE)"' not in text
    assert "deploy/ci/Dockerfile.ci-base" in text
    assert "umask 077" in text
    assert "mktemp -d" in text
    assert "trap 'rm -rf \"$$staging\"' EXIT" in text
    assert '"$$staging/docker-compose.yml"' in text
    assert '"$$staging/deploy/compose/docker-compose.yml"' in text
    # Must never write placeholder secrets directly into repo deploy/secrets/
    assert "> deploy/secrets/" not in text
    assert "mkdir -p deploy/secrets" not in text
