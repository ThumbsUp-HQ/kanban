# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden mcp_api_keys personal_user RLS policies (KAN-745).

Revision ID: p6_39_mcp_api_keys_personal_rls
Revises: p6_38_rls_credential_boundary_gucs
Create Date: 2026-12-07 17:15:24.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_39_mcp_api_keys_personal_rls"
down_revision: str | None = "p6_38_rls_credential_boundary_gucs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_39_mcp_api_keys_personal_rls migration."""
    execute_sql_file("p6_39_mcp_api_keys_personal_rls.up.sql")


def downgrade() -> None:
    """Revert p6_39_mcp_api_keys_personal_rls migration."""
    execute_sql_file("p6_39_mcp_api_keys_personal_rls.down.sql")
