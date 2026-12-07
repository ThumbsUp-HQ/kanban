# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add capability-gated effective_resource_access RPCs for AccessManifest rendering.

Revision ID: p6_49_access_manifest_object_era_rpc
Revises: p6_48_workload_jwt_revocation_and_principal
Create Date: 2026-12-07 22:50:00.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_49_access_manifest_object_era_rpc"
down_revision: str | None = "p6_48_workload_jwt_revocation_and_principal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_49_access_manifest_object_era_rpc migration."""
    execute_sql_file("p6_49_access_manifest_object_era_rpc.up.sql")


def downgrade() -> None:
    """Revert p6_49_access_manifest_object_era_rpc migration."""
    execute_sql_file("p6_49_access_manifest_object_era_rpc.down.sql")
