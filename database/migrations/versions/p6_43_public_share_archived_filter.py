# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Enforce archived_at IS NULL in kb_auth.resolve_public_share_token.

Revision ID: p6_43_public_share_archived_filter
Revises: p6_42_attachment_references
Create Date: 2026-12-07 20:00:42.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_43_public_share_archived_filter"
down_revision: str | None = "p6_42_attachment_references"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_43_public_share_archived_filter migration."""
    execute_sql_file("p6_43_public_share_archived_filter.up.sql")


def downgrade() -> None:
    """Revert p6_43_public_share_archived_filter migration."""
    execute_sql_file("p6_43_public_share_archived_filter.down.sql")
