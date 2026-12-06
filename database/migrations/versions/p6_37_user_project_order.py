# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add per-user project_order_json to user_preferences (KAN-623).

Revision ID: p6_37_user_project_order
Revises: p6_36_drop_workspace_settings_display_name
Create Date: 2026-12-06 22:09:02.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_37_user_project_order"
down_revision: str | None = "p6_36_drop_workspace_settings_display_name"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_37_user_project_order migration."""
    execute_sql_file("p6_37_user_project_order.up.sql")


def downgrade() -> None:
    """Revert p6_37_user_project_order migration."""
    execute_sql_file("p6_37_user_project_order.down.sql")
