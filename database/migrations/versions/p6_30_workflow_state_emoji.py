# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add custom emoji column to workflow_states.

Revision ID: p6_30_workflow_state_emoji
Revises: p6_29_editable_custom_fields
Create Date: 2026-12-01 06:57:55.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_30_workflow_state_emoji"
down_revision: str | None = "p6_29_editable_custom_fields"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_30_workflow_state_emoji migration."""
    execute_sql_file("p6_30_workflow_state_emoji.up.sql")


def downgrade() -> None:
    """Revert p6_30_workflow_state_emoji migration."""
    execute_sql_file("p6_30_workflow_state_emoji.down.sql")
