# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression tests for kanban-ctl db check-migrations (KAN-737 / SEC-DBRLS-012)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest

from database.testing.pg_harness import build_dsn
from kanban.cli.ctl import main as ctl_main
from kanban.cli.db import register_db_subparsers

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


def test_kanban_ctl_db_check_migrations_static_only_defaults_false() -> None:
    """Verify kanban-ctl db check-migrations --static-only defaults to False."""
    parser = argparse.ArgumentParser(prog="kanban-ctl")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)
    register_db_subparsers(subparsers)

    args_db = parser.parse_args(
        ["db", "check-migrations", "--db-url", "postgresql+asyncpg://u@h/d"]
    )
    assert args_db.static_only is False

    args_static = parser.parse_args(["db", "check-migrations", "--static-only"])
    assert args_static.static_only is True


@pytest.mark.asyncio
async def test_kanban_ctl_db_check_migrations_db_url_runs_full_validation(
    pg_worker_db: AsyncEngine,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify kanban-ctl db check-migrations --db-url executes live full validation."""
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    user = os.environ.get("KB_TEST_PGUSER", "kanban_test")
    dsn = build_dsn(database=db_name, host=socket_dir, user=user)

    rc = await asyncio.to_thread(
        ctl_main,
        ["db", "check-migrations", "--db-url", dsn, "--json-out"],
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is True
    assert payload["static_only"] is False
    assert payload["issues"] == []


def test_kanban_ctl_db_check_migrations_static_only_skips_db_connection(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify kanban-ctl db check-migrations --static-only stays offline even with --db-url."""
    with patch("database.migrations.cli.validate_migrations_full", new=AsyncMock()) as full_mock:
        rc = ctl_main(
            [
                "db",
                "check-migrations",
                "--static-only",
                "--db-url",
                "postgresql+asyncpg://invalid:5432/db",
                "--json-out",
            ]
        )
    assert rc == 0
    full_mock.assert_not_awaited()
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is True
    assert payload["static_only"] is True


def test_kanban_ctl_db_seed_achievements_paths(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify kanban-ctl db seed-achievements handles missing DSN and success output."""
    for env_key in ("KANBAN_MIGRATOR_DATABASE_URL", "DATABASE_URL", "KB_DATABASE_URL"):
        monkeypatch.delenv(env_key, raising=False)

    rc_missing = ctl_main(["db", "seed-achievements"])
    assert rc_missing == 1
    assert "Missing --db-url" in capsys.readouterr().err

    with patch(
        "kanban.cli.db.seed_achievement_definitions_from_url",
        new=AsyncMock(return_value=76),
    ):
        rc_json = ctl_main(
            [
                "db",
                "seed-achievements",
                "--db-url",
                "postgresql+asyncpg://u@h/d",
                "--json-out",
            ]
        )
        assert rc_json == 0
        assert json.loads(capsys.readouterr().out) == {"seeded": 76}

        rc_text = ctl_main(["db", "seed-achievements", "--db-url", "postgresql+asyncpg://u@h/d"])
        assert rc_text == 0
        assert "Seeded 76" in capsys.readouterr().out
