# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""CLI unit tests for `kanban-ctl db audit-rls` (KAN-855)."""

from __future__ import annotations

import argparse
import json
import os
from typing import TYPE_CHECKING

from database.testing.pg_harness import build_dsn
from kanban.cli import ctl
from kanban.cli import db as cli_db
from kanban.security.lemmas.rls_prover import RlsEquivalenceReport, RlsVerdict

if TYPE_CHECKING:
    from pathlib import Path

    import pytest
    from sqlalchemy.ext.asyncio import AsyncEngine


def _test_migrator_dsn(db_name: str) -> str:
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    user = os.environ.get("KB_TEST_PGUSER", "kanban_test")
    return build_dsn(database=db_name, host=socket_dir, user=user)


def test_normalize_async_db_url_variants() -> None:
    """Verify postgres:// and postgresql:// URLs normalize cleanly to postgresql+asyncpg://."""
    assert (
        cli_db._normalize_async_db_url("postgres://localhost/kb")  # noqa: SLF001
        == "postgresql+asyncpg://localhost/kb"
    )
    assert (
        cli_db._normalize_async_db_url("postgresql://localhost/kb")  # noqa: SLF001
        == "postgresql+asyncpg://localhost/kb"
    )
    assert (
        cli_db._normalize_async_db_url("postgresql+asyncpg://localhost/kb")  # noqa: SLF001
        == "postgresql+asyncpg://localhost/kb"
    )


def test_ctl_db_audit_rls_live_json_stdout_and_file(
    pg_worker_db: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """`kanban-ctl db audit-rls --equivalence --json-out -` exits 0 with valid kb-pgrls-audit/v1."""
    assert pg_worker_db.url.database is not None
    dsn = _test_migrator_dsn(pg_worker_db.url.database)
    monkeypatch.setenv("KANBAN_MIGRATOR_DATABASE_URL", dsn)

    rc = ctl.main(["db", "audit-rls", "--equivalence", "--json-out", "-"])
    out = capsys.readouterr()
    assert rc == 0, f"stderr={out.err}"
    payload = json.loads(out.out)
    assert payload["schema_version"] == "kb-pgrls-audit/v1"
    assert payload["overall_verdict"] == "PROVEN"
    assert payload["all_proven"] is True
    assert payload["counts"]["LEAK"] == 0
    assert payload["counts"]["POSSIBLE"] == 0
    assert payload["counts"]["UNKNOWN"] == 0
    assert payload["equivalence_probes_executed"] is True

    # File JSON output + human-readable lines
    out_file = tmp_path / "pgrls" / "audit.json"
    rc_file = ctl.main(["db", "audit-rls", "--no-equivalence", "--json-out", str(out_file)])
    out2 = capsys.readouterr()
    assert rc_file == 0
    assert out_file.is_file()
    assert "✅ pgrls overall_verdict=PROVEN" in out2.out
    file_payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert file_payload["equivalence_probes_executed"] is False

    # Human-readable stdout without --json-out
    rc_plain = ctl.main(["db", "audit-rls", "--no-equivalence"])
    out3 = capsys.readouterr()
    assert rc_plain == 0
    assert "✅ pgrls overall_verdict=PROVEN" in out3.out


def test_ctl_db_audit_rls_exits_2_on_non_proven_and_rejects_secret_argv(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exit 2 on LEAK/POSSIBLE finding and reject inline DB passwords or secret flags on argv."""
    # 1. Secret flags rejected at root CLI and direct subcommand handler
    rc_pw = ctl.main(
        ["db", "audit-rls", "--db-url", "postgresql://kanban_app:supersecret@localhost/kanban"]
    )
    err_pw = capsys.readouterr().err
    assert rc_pw == 2
    assert "Inline secrets" in err_pw or "forbidden" in err_pw.lower()

    rc_direct_pw = cli_db._cmd_audit_rls(  # noqa: SLF001
        argparse.Namespace(
            db_url="postgresql://kanban_app:supersecret@localhost/kanban",
            equivalence=False,
            json_out=None,
        )
    )
    capsys.readouterr()
    assert rc_direct_pw == 2

    rc_key = ctl.main(["db", "audit-rls", "--key", "raw-secret"])
    capsys.readouterr()
    assert rc_key == 2

    # 2. Missing DB URL returns exit code 1
    for env_key in ("KANBAN_MIGRATOR_DATABASE_URL", "DATABASE_URL", "KB_DATABASE_URL"):
        monkeypatch.delenv(env_key, raising=False)
    rc_missing = ctl.main(["db", "audit-rls"])
    err_missing = capsys.readouterr().err
    assert rc_missing == 1
    assert "Missing --db-url" in err_missing

    # 3. Runtime connection failure returns exit code 1 with sanitized error
    async def _boom(db_url: str, *, run_equivalence_probes: bool) -> RlsEquivalenceReport:
        _ = (db_url, run_equivalence_probes)
        msg = "connection refused for postgresql://u:topsecret@127.0.0.1:5432/kb"
        raise RuntimeError(msg)

    monkeypatch.setattr(cli_db, "_execute_rls_audit", _boom)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@127.0.0.1:5432/kb")
    rc_err = ctl.main(["db", "audit-rls"])
    err_boom = capsys.readouterr().err
    assert rc_err == 1
    assert "topsecret" not in err_boom

    # 4. Synthetic LEAK / POSSIBLE report returns exit code 2
    async def _leak_report(db_url: str, *, run_equivalence_probes: bool) -> RlsEquivalenceReport:
        _ = (db_url, run_equivalence_probes)
        return RlsEquivalenceReport(
            overall_verdict=RlsVerdict.LEAK,
            all_proven=False,
            counts={"PROVEN": 80, "LEAK": 1, "POSSIBLE": 0, "UNKNOWN": 0, "EXEMPT": 2},
            role_violations=("role kanban_app possesses forbidden flag",),
            secdef_violations=(),
            exposed_view_violations=(),
            tables=(),
            equivalence_probes_executed=False,
            equivalence_probes=(),
        )

    monkeypatch.setattr(cli_db, "_execute_rls_audit", _leak_report)
    rc_leak = ctl.main(["db", "audit-rls", "--db-url", "postgresql://u@localhost/kb"])
    out_leak = capsys.readouterr().out
    assert rc_leak == 2
    assert "❌ pgrls overall_verdict=LEAK" in out_leak
