# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden workspace NULL RLS policies and empty allowlist sentinel (KAN-788).

Revision ID: p6_45_harden_workspace_null_rls
Revises: p6_44_harden_phase56_rls_policies
Create Date: 2026-12-07 20:20:37.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_45_harden_workspace_null_rls"
down_revision: str | None = "p6_44_harden_phase56_rls_policies"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_45_harden_workspace_null_rls migration."""
    execute_sql_file("p6_45_harden_workspace_null_rls.up.sql")


def downgrade() -> None:
    """Revert p6_45_harden_workspace_null_rls migration."""
    execute_sql_file("p6_45_harden_workspace_null_rls.down.sql")
