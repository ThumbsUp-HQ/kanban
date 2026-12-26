"""Async Alembic migration environment configuration."""

import asyncio
import logging
import os
import re
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from database.dsn import resolve_tcp_dsn_from_password_file

MIGRATOR_ROLE_PATTERN = re.compile(r"^[a-z_][a-z0-9_-]{0,62}$")

config = getattr(context, "config", None)


class _AlembicSemanticFormatter(logging.Formatter):
    """Semantic icon formatter for Alembic migrations without upward imports."""

    def format(self, record: logging.LogRecord) -> str:
        icon = (
            "👍"
            if record.levelno < logging.WARNING
            else ("⛔" if record.levelno < logging.ERROR else "❌")
        )
        msg = super().format(record)
        if not msg.startswith(("👍", "⛔", "❌")):
            return f"{icon} {msg}"
        return msg


if config is not None and config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)
    for h in logging.getLogger().handlers:
        if isinstance(h, logging.StreamHandler):
            h.setFormatter(
                _AlembicSemanticFormatter(
                    fmt="%(levelname)-5.5s [%(name)s] %(message)s",
                    datefmt="%H:%M:%S",
                )
            )

target_metadata = None


def validate_migrator_role(role: str) -> str:
    """Validate KANBAN_MIGRATOR_SET_ROLE strictly against safe PostgreSQL role pattern."""
    if not MIGRATOR_ROLE_PATTERN.fullmatch(role):
        msg = (
            f"Invalid KANBAN_MIGRATOR_SET_ROLE {role!r}: must match {MIGRATOR_ROLE_PATTERN.pattern}"
        )
        raise ValueError(msg)
    return role


def quote_pg_identifier(identifier: str, connection: Connection | None = None) -> str:
    """Safely double-quote a validated PostgreSQL identifier."""
    preparer = getattr(getattr(connection, "dialect", None), "identifier_preparer", None)
    if preparer is not None:
        return str(preparer.quote_identifier(identifier))
    escaped = identifier.replace('"', '""')
    return f'"{escaped}"'


def run_migrations_offline() -> None:
    """Offline migration execution is prohibited."""
    msg = "Offline mode is disabled; execute migrations online"
    raise RuntimeError(msg)


def do_run_migrations(connection: Connection) -> None:
    """Execute migrations within an active database connection."""
    set_role = os.environ.get("KANBAN_MIGRATOR_SET_ROLE")
    if set_role:
        validated_role = validate_migrator_role(set_role)
        quoted_role = quote_pg_identifier(validated_role, connection)
        connection.execute(text(f"SET ROLE {quoted_role}"))

    connection.execute(
        text(
            "CREATE TABLE IF NOT EXISTS alembic_version ("
            "    version_num VARCHAR(128) NOT NULL,"
            "    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)"
            ")"
        )
    )
    connection.execute(
        text("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(128)")
    )

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        transaction_per_migration=True,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations asynchronously using an async engine."""
    dsn = os.environ.get("KANBAN_MIGRATOR_DATABASE_URL") or resolve_tcp_dsn_from_password_file(
        default_user="kanban_migrator",
        password_file_envs=("KANBAN_MIGRATOR_PASSWORD_FILE", "KANBAN_DB_PASSWORD_FILE"),
    )
    if not dsn:
        msg = (
            "KANBAN_MIGRATOR_DATABASE_URL is required "
            "(or KANBAN_DB_HOST with KANBAN_MIGRATOR_PASSWORD_FILE)"
        )
        raise RuntimeError(msg)
    if config is None:
        msg = "Alembic config is not initialized"
        raise RuntimeError(msg)

    section = config.get_section(config.config_ini_section) or {}
    configuration = dict(section)
    configuration["sqlalchemy.url"] = dsn

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
        await connection.commit()

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    asyncio.run(run_async_migrations())


if getattr(context, "_proxy", None) is not None:
    if context.is_offline_mode():
        run_migrations_offline()
    else:
        run_migrations_online()
