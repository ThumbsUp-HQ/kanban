# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add indexed attachment_references table and triggers for public share reference tracking.

Revision ID: p6_42_attachment_references
Revises: p6_41_harden_email_automerge_and_switch
Create Date: 2026-12-07 19:50:38.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_42_attachment_references"
down_revision: str | None = "p6_41_harden_email_automerge_and_switch"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_42_attachment_references migration."""
    execute_sql_file("p6_42_attachment_references.up.sql")


def downgrade() -> None:
    """Revert p6_42_attachment_references migration."""
    execute_sql_file("p6_42_attachment_references.down.sql")
