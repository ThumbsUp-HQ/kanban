# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Raise workflow gate timeout ceiling to 60m and default RC Done gate to 30m.

Revision ID: p6_65_raise_gate_timeout_ceiling_60m
Revises: p6_64_harden_manifest_role_bindings_rpc
Create Date: 2026-12-26 05:26:16.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_65_raise_gate_timeout_ceiling_60m"
down_revision: str | None = "p6_64_harden_manifest_role_bindings_rpc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_65_raise_gate_timeout_ceiling_60m migration."""
    execute_sql_file("p6_65_raise_gate_timeout_ceiling_60m.up.sql")


def downgrade() -> None:
    """Revert p6_65_raise_gate_timeout_ceiling_60m migration."""
    execute_sql_file("p6_65_raise_gate_timeout_ceiling_60m.down.sql")
