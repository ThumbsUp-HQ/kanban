# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Restore verbatim Agency Agents Reality Checker on reality-checker agent definitions.

Revision ID: p6_52_restore_agency_agents_reality_checker
Revises: p6_51_harden_role_bindings_server_admin_rls
Create Date: 2026-12-10 00:08:51.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_52_restore_agency_agents_reality_checker"
down_revision: str | None = "p6_51_harden_role_bindings_server_admin_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_52_restore_agency_agents_reality_checker migration."""
    execute_sql_file("p6_52_restore_agency_agents_reality_checker.up.sql")


def downgrade() -> None:
    """Revert p6_52_restore_agency_agents_reality_checker migration."""
    execute_sql_file("p6_52_restore_agency_agents_reality_checker.down.sql")
