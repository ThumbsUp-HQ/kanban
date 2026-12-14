# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden activity ledger hash chain, timestamps, immutability, and RLS (KAN-738).

Revision ID: p6_54_harden_activity_ledger_chain_integrity
Revises: p6_53_harden_migration_governance_invariants
Create Date: 2026-12-14 00:35:25.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_54_harden_activity_ledger_chain_integrity"
down_revision: str | None = "p6_53_harden_migration_governance_invariants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_54_harden_activity_ledger_chain_integrity migration."""
    execute_sql_file("p6_54_harden_activity_ledger_chain_integrity.up.sql")


def downgrade() -> None:
    """Revert p6_54_harden_activity_ledger_chain_integrity migration."""
    execute_sql_file("p6_54_harden_activity_ledger_chain_integrity.down.sql")
