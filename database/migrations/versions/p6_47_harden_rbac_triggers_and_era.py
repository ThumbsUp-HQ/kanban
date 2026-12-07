# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden RBAC governance triggers, effective_resource_access, and policy scope.

Revision ID: p6_47_harden_rbac_triggers_and_era
Revises: p6_46_harden_tenant_rls_membership
Create Date: 2026-12-07 20:56:23.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_47_harden_rbac_triggers_and_era"
down_revision: str | None = "p6_46_harden_tenant_rls_membership"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_47_harden_rbac_triggers_and_era migration."""
    execute_sql_file("p6_47_harden_rbac_triggers_and_era.up.sql")


def downgrade() -> None:
    """Revert p6_47_harden_rbac_triggers_and_era migration."""
    execute_sql_file("p6_47_harden_rbac_triggers_and_era.down.sql")
