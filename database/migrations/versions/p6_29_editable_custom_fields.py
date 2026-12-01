# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add editable custom fields and issue_custom_field_values with FORCE RLS.

Revision ID: p6_29_editable_custom_fields
Revises: p6_28_dedupe_list_user_workspaces
Create Date: 2026-12-01 04:54:25.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_29_editable_custom_fields"
down_revision: str | None = "p6_28_dedupe_list_user_workspaces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_29_editable_custom_fields migration."""
    execute_sql_file("p6_29_editable_custom_fields.up.sql")


def downgrade() -> None:
    """Revert p6_29_editable_custom_fields migration."""
    execute_sql_file("p6_29_editable_custom_fields.down.sql")
