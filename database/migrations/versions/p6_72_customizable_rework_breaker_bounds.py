# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""customizable rework breaker bounds.

Revision ID: p6_72_customizable_rework_breaker_bounds
Revises: p6_71_harden_rls_gucs_switch_and_era
Create Date: 2026-12-31 19:10:26.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_72_customizable_rework_breaker_bounds"
down_revision: str | None = "p6_71_harden_rls_gucs_switch_and_era"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_72_customizable_rework_breaker_bounds migration."""
    execute_sql_file("p6_72_customizable_rework_breaker_bounds.up.sql")


def downgrade() -> None:
    """Revert p6_72_customizable_rework_breaker_bounds migration."""
    execute_sql_file("p6_72_customizable_rework_breaker_bounds.down.sql")
