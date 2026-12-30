# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden RLS GUC helpers, workspace switch, role scope dominance, and ERA triggers.

Revision ID: p6_71_harden_rls_gucs_switch_and_era
Revises: p6_70_wire_agent_runtime_secret_role
Create Date: 2026-12-30 02:17:17.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_71_harden_rls_gucs_switch_and_era"
down_revision: str | None = "p6_70_wire_agent_runtime_secret_role"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_71_harden_rls_gucs_switch_and_era migration."""
    execute_sql_file("p6_71_harden_rls_gucs_switch_and_era.up.sql")


def downgrade() -> None:
    """Revert p6_71_harden_rls_gucs_switch_and_era migration."""
    execute_sql_file("p6_71_harden_rls_gucs_switch_and_era.down.sql")
