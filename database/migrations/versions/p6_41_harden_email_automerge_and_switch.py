# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Remove local_admin email auto-merge and switch email promotion (KAN-747).

Revision ID: p6_41_harden_email_automerge_and_switch
Revises: p6_40_harden_security_definer_rpcs
Create Date: 2026-12-07 18:07:11.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_41_harden_email_automerge_and_switch"
down_revision: str | None = "p6_40_harden_security_definer_rpcs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_41_harden_email_automerge_and_switch migration."""
    execute_sql_file("p6_41_harden_email_automerge_and_switch.up.sql")


def downgrade() -> None:
    """Revert p6_41_harden_email_automerge_and_switch migration."""
    execute_sql_file("p6_41_harden_email_automerge_and_switch.down.sql")
