# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add SECURITY DEFINER get_outbox_diagnostics_stats RPC for outbox telemetry.

Revision ID: p6_58_outbox_diagnostics_stats_rpc
Revises: p6_57_restrictive_rls_and_secdef_hardening
Create Date: 2026-12-21 02:56:02.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_58_outbox_diagnostics_stats_rpc"
down_revision: str | None = "p6_57_restrictive_rls_and_secdef_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_58_outbox_diagnostics_stats_rpc migration."""
    execute_sql_file("p6_58_outbox_diagnostics_stats_rpc.up.sql")


def downgrade() -> None:
    """Revert p6_58_outbox_diagnostics_stats_rpc migration."""
    execute_sql_file("p6_58_outbox_diagnostics_stats_rpc.down.sql")
