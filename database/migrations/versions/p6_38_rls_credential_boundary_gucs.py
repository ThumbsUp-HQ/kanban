# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Enforce credential boundary GUCs in RLS helpers (KAN-654).

Revision ID: p6_38_rls_credential_boundary_gucs
Revises: p6_37_user_project_order
Create Date: 2026-12-07 17:04:36.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_38_rls_credential_boundary_gucs"
down_revision: str | None = "p6_37_user_project_order"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_38_rls_credential_boundary_gucs migration."""
    execute_sql_file("p6_38_rls_credential_boundary_gucs.up.sql")


def downgrade() -> None:
    """Revert p6_38_rls_credential_boundary_gucs migration."""
    execute_sql_file("p6_38_rls_credential_boundary_gucs.down.sql")
