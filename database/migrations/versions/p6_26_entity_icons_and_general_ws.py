# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add workspace and project icon columns, General default seed, and icon RPCs.

Revision ID: p6_26_entity_icons_and_general_ws
Revises: p6_25_drop_mcp_read_taint
Create Date: 2026-11-29 15:29:56.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_26_entity_icons_and_general_ws"
down_revision: str | None = "p6_25_drop_mcp_read_taint"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_26_entity_icons_and_general_ws migration."""
    execute_sql_file("p6_26_entity_icons_and_general_ws.up.sql")


def downgrade() -> None:
    """Revert p6_26_entity_icons_and_general_ws migration."""
    execute_sql_file("p6_26_entity_icons_and_general_ws.down.sql")
