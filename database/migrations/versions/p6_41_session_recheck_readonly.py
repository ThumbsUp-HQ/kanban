# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add non-sliding read-only session check and enforce principal ACTIVE status (KAN-645).

Revision ID: p6_41_session_recheck_readonly
Revises: p6_40_harden_security_definer_rpcs
Create Date: 2026-12-07 18:06:58.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_41_session_recheck_readonly"
down_revision: str | None = "p6_40_harden_security_definer_rpcs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_41_session_recheck_readonly migration."""
    execute_sql_file("p6_41_session_recheck_readonly.up.sql")


def downgrade() -> None:
    """Revert p6_41_session_recheck_readonly migration."""
    execute_sql_file("p6_41_session_recheck_readonly.down.sql")
