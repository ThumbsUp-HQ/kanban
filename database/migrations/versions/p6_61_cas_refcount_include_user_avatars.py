# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Include user_preferences.avatar_storage_key in app_filter_unreferenced_storage_keys.

Revision ID: p6_61_cas_refcount_include_user_avatars
Revises: p6_60_attachment_owner_and_manifest_conservation
Create Date: 2026-12-24 15:49:18.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_61_cas_refcount_include_user_avatars"
down_revision: str | None = "p6_60_attachment_owner_and_manifest_conservation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_61_cas_refcount_include_user_avatars migration."""
    execute_sql_file("p6_61_cas_refcount_include_user_avatars.up.sql")


def downgrade() -> None:
    """Revert p6_61_cas_refcount_include_user_avatars migration."""
    execute_sql_file("p6_61_cas_refcount_include_user_avatars.down.sql")
