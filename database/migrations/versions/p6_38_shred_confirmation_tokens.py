# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add shred_confirmation_tokens table with FORCE RLS for crypto-shredding.

Revision ID: p6_38_shred_confirmation_tokens
Revises: p6_39_mcp_api_keys_personal_rls
Create Date: 2026-12-07 17:13:47.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_38_shred_confirmation_tokens"
down_revision: str | None = "p6_39_mcp_api_keys_personal_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_38_shred_confirmation_tokens migration."""
    execute_sql_file("p6_38_shred_confirmation_tokens.up.sql")


def downgrade() -> None:
    """Revert p6_38_shred_confirmation_tokens migration."""
    execute_sql_file("p6_38_shred_confirmation_tokens.down.sql")
