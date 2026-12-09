# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden role_bindings RLS policies against SERVER_ADMIN escalation (KAN-707).

Revision ID: p6_51_harden_role_bindings_server_admin_rls
Revises: p6_50_agent_kill_switch_era_rpc
Create Date: 2026-12-09 03:32:46.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_51_harden_role_bindings_server_admin_rls"
down_revision: str | None = "p6_50_agent_kill_switch_era_rpc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_51_harden_role_bindings_server_admin_rls migration."""
    execute_sql_file("p6_51_harden_role_bindings_server_admin_rls.up.sql")


def downgrade() -> None:
    """Revert p6_51_harden_role_bindings_server_admin_rls migration."""
    execute_sql_file("p6_51_harden_role_bindings_server_admin_rls.down.sql")
