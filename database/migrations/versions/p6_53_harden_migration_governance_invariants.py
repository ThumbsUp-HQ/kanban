# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Re-assert FORCE RLS and grants on p6_09 SCM/webhook tables without transaction breaks.

Revision ID: p6_53_harden_migration_governance_invariants
Revises: p6_52_restore_agency_agents_reality_checker
Create Date: 2026-12-14 00:08:04.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_53_harden_migration_governance_invariants"
down_revision: str | None = "p6_52_restore_agency_agents_reality_checker"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_53_harden_migration_governance_invariants migration."""
    execute_sql_file("p6_53_harden_migration_governance_invariants.up.sql")


def downgrade() -> None:
    """Revert p6_53_harden_migration_governance_invariants migration."""
    execute_sql_file("p6_53_harden_migration_governance_invariants.down.sql")
