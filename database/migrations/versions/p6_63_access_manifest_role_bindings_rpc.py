# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add capability-gated guest-safe list_objects_manifest_role_bindings RPC for AccessManifest.

Revision ID: p6_63_access_manifest_role_bindings_rpc
Revises: p6_62_attachments_rls_view_bit_symmetry
Create Date: 2026-12-25 03:20:58.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_63_access_manifest_role_bindings_rpc"
down_revision: str | None = "p6_62_attachments_rls_view_bit_symmetry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_63_access_manifest_role_bindings_rpc migration."""
    execute_sql_file("p6_63_access_manifest_role_bindings_rpc.up.sql")


def downgrade() -> None:
    """Revert p6_63_access_manifest_role_bindings_rpc migration."""
    execute_sql_file("p6_63_access_manifest_role_bindings_rpc.down.sql")
