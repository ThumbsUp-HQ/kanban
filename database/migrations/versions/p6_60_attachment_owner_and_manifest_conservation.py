# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add attachment owner_object_id FK, backfill, and manifest conservation helpers.

Revision ID: p6_60_attachment_owner_and_manifest_conservation
Revises: p6_59_webauthn_multi_origin_policy
Create Date: 2026-12-24 13:07:42.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_60_attachment_owner_and_manifest_conservation"
down_revision: str | None = "p6_59_webauthn_multi_origin_policy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_60_attachment_owner_and_manifest_conservation migration."""
    execute_sql_file("p6_60_attachment_owner_and_manifest_conservation.up.sql")


def downgrade() -> None:
    """Revert p6_60_attachment_owner_and_manifest_conservation migration."""
    execute_sql_file("p6_60_attachment_owner_and_manifest_conservation.down.sql")
