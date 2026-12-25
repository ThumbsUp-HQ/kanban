# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Scope guest checks per workspace/project and allowlist non-guest role labels in manifest RPC.

Revision ID: p6_64_harden_manifest_role_bindings_rpc
Revises: p6_63_access_manifest_role_bindings_rpc
Create Date: 2026-12-25 04:12:35.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_64_harden_manifest_role_bindings_rpc"
down_revision: str | None = "p6_63_access_manifest_role_bindings_rpc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_64_harden_manifest_role_bindings_rpc migration."""
    execute_sql_file("p6_64_harden_manifest_role_bindings_rpc.up.sql")


def downgrade() -> None:
    """Revert p6_64_harden_manifest_role_bindings_rpc migration."""
    execute_sql_file("p6_64_harden_manifest_role_bindings_rpc.down.sql")
