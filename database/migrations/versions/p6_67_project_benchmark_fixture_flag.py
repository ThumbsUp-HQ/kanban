# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add is_benchmark_fixture to projects.

Revision ID: p6_67_project_benchmark_fixture_flag
Revises: p6_66_ephemeral_mcp_token_ttl_3600s
Create Date: 2026-12-26 05:52:42.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_67_project_benchmark_fixture_flag"
down_revision: str | None = "p6_66_ephemeral_mcp_token_ttl_3600s"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_67_project_benchmark_fixture_flag migration."""
    execute_sql_file("p6_67_project_benchmark_fixture_flag.up.sql")


def downgrade() -> None:
    """Revert p6_67_project_benchmark_fixture_flag migration."""
    execute_sql_file("p6_67_project_benchmark_fixture_flag.down.sql")
