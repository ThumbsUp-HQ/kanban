# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Enforce global (issuer, jti) uniqueness on workload_jti_replays (KAN-778, SEC-AUTH-018).

Revision ID: p6_55_global_workload_jti_issuer_uniqueness
Revises: p6_54_harden_activity_ledger_chain_integrity
Create Date: 2026-12-14 00:48:39.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_55_global_workload_jti_issuer_uniqueness"
down_revision: str | None = "p6_54_harden_activity_ledger_chain_integrity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_55_global_workload_jti_issuer_uniqueness migration."""
    execute_sql_file("p6_55_global_workload_jti_issuer_uniqueness.up.sql")


def downgrade() -> None:
    """Revert p6_55_global_workload_jti_issuer_uniqueness migration."""
    execute_sql_file("p6_55_global_workload_jti_issuer_uniqueness.down.sql")
