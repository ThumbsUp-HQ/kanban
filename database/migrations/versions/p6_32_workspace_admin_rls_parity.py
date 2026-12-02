# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""workspace admin rls parity for custom fields approvals and provenance.

Revision ID: p6_32_workspace_admin_rls_parity
Revises: p6_32_meatloaf_achievements
Create Date: 2026-12-02 23:06:07.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_32_workspace_admin_rls_parity"
down_revision: str | None = "p6_32_meatloaf_achievements"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_32_workspace_admin_rls_parity migration."""
    execute_sql_file("p6_32_workspace_admin_rls_parity.up.sql")


def downgrade() -> None:
    """Revert p6_32_workspace_admin_rls_parity migration."""
    execute_sql_file("p6_32_workspace_admin_rls_parity.down.sql")
