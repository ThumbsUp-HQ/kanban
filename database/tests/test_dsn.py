# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for centralized PostgreSQL DSN helpers in database.dsn."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.engine import make_url

from database.dsn import (
    build_asyncpg_socket_dsn,
    build_asyncpg_tcp_dsn,
    resolve_cli_database_dsn,
    resolve_socket_dir,
)

if TYPE_CHECKING:
    import pytest


def test_resolve_socket_dir_env_precedence_and_no_tmp_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prefer KB_TEST_PGHOST then PGHOST, falling back safely away from /tmp."""
    monkeypatch.setenv("KB_TEST_PGHOST", "/var/run/kb-test")
    monkeypatch.setenv("PGHOST", "/var/run/pghost")
    assert resolve_socket_dir() == "/var/run/kb-test"

    monkeypatch.delenv("KB_TEST_PGHOST", raising=False)
    assert resolve_socket_dir() == "/var/run/pghost"

    # allow_test_env=False must bypass test/PG env vars
    monkeypatch.setattr(Path, "is_dir", lambda _self: False)
    monkeypatch.setenv("KB_RUN_DIR", "/var/run/kanban-custom")
    assert resolve_socket_dir(allow_test_env=False) == "/var/run/kanban-custom"

    monkeypatch.delenv("KB_RUN_DIR", raising=False)
    monkeypatch.setenv("KANBAN_RUN_DIR", "/var/run/kanban-alt")
    assert resolve_socket_dir(allow_test_env=False) == "/var/run/kanban-alt"

    monkeypatch.delenv("KANBAN_RUN_DIR", raising=False)
    monkeypatch.delenv("PGHOST", raising=False)
    resolved = resolve_socket_dir()
    assert resolved == "/run/kanban"
    assert not resolved.startswith("/tmp/")


def test_resolve_socket_dir_uses_run_postgresql_when_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use /run/postgresql when no test override is set and the directory exists."""
    monkeypatch.delenv("KB_TEST_PGHOST", raising=False)
    monkeypatch.delenv("PGHOST", raising=False)
    monkeypatch.setattr(Path, "is_dir", lambda self: str(self) == "/run/postgresql")
    assert resolve_socket_dir() == "/run/postgresql"


def test_build_asyncpg_dsns_escape_special_characters() -> None:
    """Encode reserved URI characters cleanly via SQLAlchemy URL.create."""
    raw_pw = "p@ss:word/?#%"
    sock_dsn = build_asyncpg_socket_dsn(
        "kanban_db",
        username="kanban_app",
        socket_dir="/run/kanban",
        password=raw_pw,
    )
    parsed_sock = make_url(sock_dsn)
    assert parsed_sock.drivername == "postgresql+asyncpg"
    assert parsed_sock.username == "kanban_app"
    assert parsed_sock.password == raw_pw
    assert parsed_sock.database == "kanban_db"
    assert parsed_sock.query.get("host") == "/run/kanban"

    tcp_dsn = build_asyncpg_tcp_dsn(
        "kanban_db",
        username="kanban_app",
        host="db.internal",
        port=5433,
        password=raw_pw,
    )
    parsed_tcp = make_url(tcp_dsn)
    assert parsed_tcp.drivername == "postgresql+asyncpg"
    assert parsed_tcp.host == "db.internal"
    assert parsed_tcp.port == 5433
    assert parsed_tcp.password == raw_pw

    no_pw_dsn = build_asyncpg_socket_dsn(
        "kanban_db",
        username="kanban_app",
        socket_dir="/run/kanban",
        password="",
    )
    assert make_url(no_pw_dsn).password is None


def test_resolve_cli_database_dsn_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    """Respect explicit env DSN first, otherwise build encoded socket DSN."""
    monkeypatch.setenv("CUSTOM_DB_URL", "postgresql+asyncpg://u:p@localhost/explicit")
    explicit = resolve_cli_database_dsn(
        env_keys=("CUSTOM_DB_URL", "DATABASE_URL"),
        default_user_env=("PGUSER",),
        default_user="kanban",
        default_db_env=("PGDATABASE",),
        default_db="kanban",
    )
    assert explicit == "postgresql+asyncpg://u:p@localhost/explicit"

    monkeypatch.delenv("CUSTOM_DB_URL", raising=False)
    monkeypatch.setenv("PGUSER", "alice")
    monkeypatch.setenv("PGDATABASE", "alice_db")
    monkeypatch.setenv("PGPASSWORD", "s@cret#1")
    monkeypatch.setenv("KB_TEST_PGHOST", "/run/pg-unit")

    built = resolve_cli_database_dsn(
        env_keys=("CUSTOM_DB_URL",),
        default_user_env=("PGUSER",),
        default_user="kanban",
        default_db_env=("PGDATABASE",),
        default_db="kanban",
    )
    parsed = make_url(built)
    assert parsed.username == "alice"
    assert parsed.database == "alice_db"
    assert parsed.password == "s@cret#1"
    assert parsed.query.get("host") == "/run/pg-unit"

    monkeypatch.delenv("PGUSER", raising=False)
    monkeypatch.delenv("PGDATABASE", raising=False)
    monkeypatch.delenv("PGPASSWORD", raising=False)
    fallback = make_url(
        resolve_cli_database_dsn(
            env_keys=(),
            default_user_env=("PGUSER",),
            default_user="kanban_default",
            default_db_env=("PGDATABASE",),
            default_db="kanban_default_db",
        )
    )
    assert fallback.username == "kanban_default"
    assert fallback.database == "kanban_default_db"
    assert fallback.password is None
