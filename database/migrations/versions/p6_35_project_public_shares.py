# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add project_public_shares table with FORCE RLS and kb_auth token resolver.

Revision ID: p6_35_project_public_shares
Revises: p6_34_configurable_feature_toggles
Create Date: 2026-12-06 21:32:29.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_35_project_public_shares"
down_revision: str | None = "p6_34_configurable_feature_toggles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_35_project_public_shares migration."""
    execute_sql_file("p6_35_project_public_shares.up.sql")


def downgrade() -> None:
    """Revert p6_35_project_public_shares migration."""
    execute_sql_file("p6_35_project_public_shares.down.sql")
