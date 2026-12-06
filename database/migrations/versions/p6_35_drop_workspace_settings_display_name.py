# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Drop redundant workspace_settings.display_name column.

Revision ID: p6_35_drop_workspace_settings_display_name
Revises: p6_34_configurable_feature_toggles
Create Date: 2026-12-06 21:51:57.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_35_drop_workspace_settings_display_name"
down_revision: str | None = "p6_34_configurable_feature_toggles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_35_drop_workspace_settings_display_name migration."""
    execute_sql_file("p6_35_drop_workspace_settings_display_name.up.sql")


def downgrade() -> None:
    """Revert p6_35_drop_workspace_settings_display_name migration."""
    execute_sql_file("p6_35_drop_workspace_settings_display_name.down.sql")
