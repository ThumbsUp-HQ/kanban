# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Require VIEW bit in attachments_insert_rls and uploader attachments_delete_rls.

Revision ID: p6_62_attachments_rls_view_bit_symmetry
Revises: p6_61_cas_refcount_include_user_avatars
Create Date: 2026-12-25 02:02:42.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_62_attachments_rls_view_bit_symmetry"
down_revision: str | None = "p6_61_cas_refcount_include_user_avatars"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_62_attachments_rls_view_bit_symmetry migration."""
    execute_sql_file("p6_62_attachments_rls_view_bit_symmetry.up.sql")


def downgrade() -> None:
    """Revert p6_62_attachments_rls_view_bit_symmetry migration."""
    execute_sql_file("p6_62_attachments_rls_view_bit_symmetry.down.sql")
