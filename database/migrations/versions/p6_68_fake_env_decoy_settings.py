# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add fake_env_decoy_enabled and salt to system_settings.

Revision ID: p6_68_fake_env_decoy_settings
Revises: p6_67_project_benchmark_fixture_flag
Create Date: 2026-12-26 06:28:31.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_68_fake_env_decoy_settings"
down_revision: str | None = "p6_67_project_benchmark_fixture_flag"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_68_fake_env_decoy_settings migration."""
    execute_sql_file("p6_68_fake_env_decoy_settings.up.sql")


def downgrade() -> None:
    """Revert p6_68_fake_env_decoy_settings migration."""
    execute_sql_file("p6_68_fake_env_decoy_settings.down.sql")
