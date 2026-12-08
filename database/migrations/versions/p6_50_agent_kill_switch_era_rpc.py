# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add capability-gated agent kill switch RPC and cross-workspace agent DENY support (KAN-691).

Revision ID: p6_50_agent_kill_switch_era_rpc
Revises: p6_49_access_manifest_object_era_rpc
Create Date: 2026-12-08 13:49:49.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_50_agent_kill_switch_era_rpc"
down_revision: str | None = "p6_49_access_manifest_object_era_rpc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_50_agent_kill_switch_era_rpc migration."""
    execute_sql_file("p6_50_agent_kill_switch_era_rpc.up.sql")


def downgrade() -> None:
    """Revert p6_50_agent_kill_switch_era_rpc migration."""
    execute_sql_file("p6_50_agent_kill_switch_era_rpc.down.sql")
