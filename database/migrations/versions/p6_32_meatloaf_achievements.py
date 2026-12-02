# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""add meatloaf achievement tables and user preference fields.

Revision ID: p6_32_meatloaf_achievements
Revises: p6_31_oauth_grant_resource_and_pkce_enforce
Create Date: 2026-12-02 01:18:45.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_32_meatloaf_achievements"
down_revision: str | None = "p6_31_oauth_grant_resource_and_pkce_enforce"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_32_meatloaf_achievements migration."""
    execute_sql_file("p6_32_meatloaf_achievements.up.sql")


def downgrade() -> None:
    """Revert p6_32_meatloaf_achievements migration."""
    execute_sql_file("p6_32_meatloaf_achievements.down.sql")
