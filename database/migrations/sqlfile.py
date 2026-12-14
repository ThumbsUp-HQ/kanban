"""Alembic SQL file execution helper."""

import os
import re
from pathlib import Path
from typing import Any

from alembic import op
from sqlalchemy.util import await_only

SQL_DIR = Path(__file__).resolve().parent / "sql"
NAME_PATTERN = re.compile(r"^p[0-9]_[0-9]{2}[a-z]?_[a-z0-9_]+\.(up|down)\.sql$")
ROLE_PATTERN = re.compile(r"^[a-z_][a-z0-9_-]{0,62}$")


def execute_sql_file(name: str) -> None:
    """Execute a raw SQL migration file using the asyncpg simple query protocol."""
    if not NAME_PATTERN.match(name):
        msg = f"Invalid SQL file name: {name}"
        raise ValueError(msg)

    file_path = SQL_DIR / name
    if not file_path.is_file():
        msg = f"SQL file not found: {file_path}"
        raise FileNotFoundError(msg)

    sql = file_path.read_text(encoding="utf-8")
    bind: Any = op.get_bind()
    raw: Any = bind.connection.dbapi_connection.driver_connection
    set_role = os.environ.get("KANBAN_MIGRATOR_SET_ROLE")
    quoted_role = ""
    if set_role:
        if not ROLE_PATTERN.fullmatch(set_role):
            msg = f"Invalid KANBAN_MIGRATOR_SET_ROLE: {set_role!r}"
            raise ValueError(msg)
        escaped_role = set_role.replace('"', '""')
        quoted_role = f'"{escaped_role}"'
        await_only(raw.execute(f"SET ROLE {quoted_role}"))
    await_only(raw.execute(sql))
    if set_role:
        # Re-assert session role so a historical migration's RESET ROLE never leaks superuser.
        await_only(raw.execute(f"SET ROLE {quoted_role}"))
