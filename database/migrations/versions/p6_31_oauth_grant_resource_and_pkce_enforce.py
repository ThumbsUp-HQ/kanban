# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add scope_tier and resource to oauth_grants and pkce_enforce to oauth_clients.

Revision ID: p6_31_oauth_grant_resource_and_pkce_enforce
Revises: p6_30_workflow_state_emoji
Create Date: 2026-12-01 16:48:24.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_31_oauth_grant_resource_and_pkce_enforce"
down_revision: str | None = "p6_30_workflow_state_emoji"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_31_oauth_grant_resource_and_pkce_enforce migration."""
    execute_sql_file("p6_31_oauth_grant_resource_and_pkce_enforce.up.sql")


def downgrade() -> None:
    """Revert p6_31_oauth_grant_resource_and_pkce_enforce migration."""
    execute_sql_file("p6_31_oauth_grant_resource_and_pkce_enforce.down.sql")
