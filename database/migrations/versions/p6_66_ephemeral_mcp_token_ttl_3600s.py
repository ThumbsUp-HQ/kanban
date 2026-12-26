# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Raise mcp_ephemeral_tokens TTL constraint ceiling to 3600s

Revision ID: p6_66_ephemeral_mcp_token_ttl_3600s
Revises: p6_64_harden_manifest_role_bindings_rpc
Create Date: 2026-12-26 05:29:02.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_66_ephemeral_mcp_token_ttl_3600s"
down_revision: str | None = "p6_64_harden_manifest_role_bindings_rpc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_66_ephemeral_mcp_token_ttl_3600s migration."""
    execute_sql_file("p6_66_ephemeral_mcp_token_ttl_3600s.up.sql")


def downgrade() -> None:
    """Revert p6_66_ephemeral_mcp_token_ttl_3600s migration."""
    execute_sql_file("p6_66_ephemeral_mcp_token_ttl_3600s.down.sql")
