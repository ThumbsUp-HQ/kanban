# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add AS RESTRICTIVE workspace RLS guards, harden SECDEF ACLs, and fix ERA split-brains.

Revision ID: p6_57_restrictive_rls_and_secdef_hardening
Revises: p6_56_oauth_client_token_auth_lookup
Create Date: 2026-12-18 01:44:56.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_57_restrictive_rls_and_secdef_hardening"
down_revision: str | None = "p6_56_oauth_client_token_auth_lookup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_57_restrictive_rls_and_secdef_hardening migration."""
    execute_sql_file("p6_57_restrictive_rls_and_secdef_hardening.up.sql")


def downgrade() -> None:
    """Revert p6_57_restrictive_rls_and_secdef_hardening migration."""
    execute_sql_file("p6_57_restrictive_rls_and_secdef_hardening.down.sql")
