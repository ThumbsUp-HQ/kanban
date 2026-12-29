# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""wire_agent_runtime_secret_role.

Revision ID: p6_70_wire_agent_runtime_secret_role
Revises: p6_69_harden_system_settings_and_rls_gucs
Create Date: 2026-12-28 23:48:27.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_70_wire_agent_runtime_secret_role"
down_revision: str | None = "p6_69_harden_system_settings_and_rls_gucs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_70_wire_agent_runtime_secret_role migration."""
    execute_sql_file("p6_70_wire_agent_runtime_secret_role.up.sql")


def downgrade() -> None:
    """Revert p6_70_wire_agent_runtime_secret_role migration."""
    execute_sql_file("p6_70_wire_agent_runtime_secret_role.down.sql")
