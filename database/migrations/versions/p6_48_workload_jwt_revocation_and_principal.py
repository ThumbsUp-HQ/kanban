# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Support workload JWT revocation without grant_id and bind service principals.

Revision ID: p6_48_workload_jwt_revocation_and_principal
Revises: p6_47_harden_rbac_triggers_and_era
Create Date: 2026-12-07 21:36:30.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_48_workload_jwt_revocation_and_principal"
down_revision: str | None = "p6_47_harden_rbac_triggers_and_era"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_48_workload_jwt_revocation_and_principal migration."""
    execute_sql_file("p6_48_workload_jwt_revocation_and_principal.up.sql")


def downgrade() -> None:
    """Revert p6_48_workload_jwt_revocation_and_principal migration."""
    execute_sql_file("p6_48_workload_jwt_revocation_and_principal.down.sql")
