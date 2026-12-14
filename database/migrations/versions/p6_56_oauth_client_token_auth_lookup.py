# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add SECURITY DEFINER lookup_oauth_client_for_token_auth RPC.

Pre-approval confidential device polling and cross-workspace token auth.

Revision ID: p6_56_oauth_client_token_auth_lookup
Revises: p6_55_global_workload_jti_issuer_uniqueness
Create Date: 2026-12-14 01:11:01.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_56_oauth_client_token_auth_lookup"
down_revision: str | None = "p6_55_global_workload_jti_issuer_uniqueness"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_56_oauth_client_token_auth_lookup migration."""
    execute_sql_file("p6_56_oauth_client_token_auth_lookup.up.sql")


def downgrade() -> None:
    """Revert p6_56_oauth_client_token_auth_lookup migration."""
    execute_sql_file("p6_56_oauth_client_token_auth_lookup.down.sql")
