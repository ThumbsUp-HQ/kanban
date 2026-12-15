# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Centralized PostgreSQL DSN resolution and safe URL construction."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.engine import URL

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "build_asyncpg_socket_dsn",
    "build_asyncpg_tcp_dsn",
    "resolve_cli_database_dsn",
    "resolve_socket_dir",
]


def resolve_socket_dir(*, allow_test_env: bool = True) -> str:
    """Resolve the PostgreSQL Unix domain socket directory without insecure /tmp defaults."""
    if allow_test_env:
        for env_key in ("KB_TEST_PGHOST", "PGHOST"):
            override = os.environ.get(env_key, "").strip()
            if override:
                return override

    if Path("/run/postgresql").is_dir():
        return "/run/postgresql"

    # CASCADING CONTRACT [STOR-07]: Canonical runtime tmpfs directory (/run/kanban).
    for env_key in ("KB_RUN_DIR", "KANBAN_RUN_DIR"):
        run_dir = os.environ.get(env_key, "").strip()
        if run_dir:
            return run_dir

    return "/run/kanban"


def build_asyncpg_socket_dsn(
    database: str,
    *,
    username: str,
    socket_dir: str,
    password: str | None = None,
) -> str:
    """Build a parameterized asyncpg Unix-socket PostgreSQL DSN via SQLAlchemy URL.create."""
    url = URL.create(
        drivername="postgresql+asyncpg",
        username=username,
        password=password or None,
        database=database,
        query={"host": socket_dir},
    )
    return url.render_as_string(hide_password=False)


def build_asyncpg_tcp_dsn(
    database: str,
    *,
    username: str,
    host: str,
    port: int = 5432,
    password: str | None = None,
) -> str:
    """Build a parameterized asyncpg TCP PostgreSQL DSN via SQLAlchemy URL.create."""
    url = URL.create(
        drivername="postgresql+asyncpg",
        username=username,
        password=password or None,
        host=host,
        port=port,
        database=database,
    )
    return url.render_as_string(hide_password=False)


def resolve_cli_database_dsn(
    *,
    env_keys: Sequence[str],
    default_user_env: Sequence[str],
    default_user: str,
    default_db_env: Sequence[str],
    default_db: str,
) -> str:
    """Resolve explicit database DSN env var or build an asyncpg Unix-socket DSN."""
    for env_key in env_keys:
        explicit = os.environ.get(env_key, "").strip()
        if explicit:
            return explicit

    username = default_user
    for env_key in default_user_env:
        candidate = os.environ.get(env_key, "").strip()
        if candidate:
            username = candidate
            break

    dbname = default_db
    for env_key in default_db_env:
        candidate = os.environ.get(env_key, "").strip()
        if candidate:
            dbname = candidate
            break

    password = os.environ.get("PGPASSWORD", "") or None
    socket_dir = resolve_socket_dir()
    return build_asyncpg_socket_dsn(
        dbname,
        username=username,
        socket_dir=socket_dir,
        password=password,
    )
