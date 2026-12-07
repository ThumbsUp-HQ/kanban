# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden tenant RLS membership scope and workspace webhooks.

Revision ID: p6_46_harden_tenant_rls_membership
Revises: p6_45_harden_workspace_null_rls
Create Date: 2026-12-07 20:42:13.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_46_harden_tenant_rls_membership"
down_revision: str | None = "p6_45_harden_workspace_null_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_46_harden_tenant_rls_membership migration."""
    execute_sql_file("p6_46_harden_tenant_rls_membership.up.sql")


def downgrade() -> None:
    """Revert p6_46_harden_tenant_rls_membership migration."""
    execute_sql_file("p6_46_harden_tenant_rls_membership.down.sql")
