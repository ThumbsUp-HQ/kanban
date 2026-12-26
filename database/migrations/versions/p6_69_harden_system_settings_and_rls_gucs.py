# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden system_settings RPCs and app_has_object_capability RLS GUCs.

Revision ID: p6_69_harden_system_settings_and_rls_gucs
Revises: p6_68_fake_env_decoy_settings
Create Date: 2026-12-26 19:08:13.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_69_harden_system_settings_and_rls_gucs"
down_revision: str | None = "p6_68_fake_env_decoy_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_69_harden_system_settings_and_rls_gucs migration."""
    execute_sql_file("p6_69_harden_system_settings_and_rls_gucs.up.sql")


def downgrade() -> None:
    """Revert p6_69_harden_system_settings_and_rls_gucs migration."""
    execute_sql_file("p6_69_harden_system_settings_and_rls_gucs.down.sql")
