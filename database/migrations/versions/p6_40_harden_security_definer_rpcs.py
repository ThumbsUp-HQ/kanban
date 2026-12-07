# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden SECURITY DEFINER RPCs and isolate outbox relay role (KAN-746).

Revision ID: p6_40_harden_security_definer_rpcs
Revises: p6_38_shred_confirmation_tokens
Create Date: 2026-12-07 17:25:23.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_40_harden_security_definer_rpcs"
down_revision: str | None = "p6_38_shred_confirmation_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_40_harden_security_definer_rpcs migration."""
    execute_sql_file("p6_40_harden_security_definer_rpcs.up.sql")


def downgrade() -> None:
    """Revert p6_40_harden_security_definer_rpcs migration."""
    execute_sql_file("p6_40_harden_security_definer_rpcs.down.sql")
