# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""webauthn multi origin policy and system settings.

Revision ID: p6_59_webauthn_multi_origin_policy
Revises: p6_58_outbox_diagnostics_stats_rpc
Create Date: 2026-12-21 04:21:27.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_59_webauthn_multi_origin_policy"
down_revision: str | None = "p6_58_outbox_diagnostics_stats_rpc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_59_webauthn_multi_origin_policy migration."""
    execute_sql_file("p6_59_webauthn_multi_origin_policy.up.sql")


def downgrade() -> None:
    """Revert p6_59_webauthn_multi_origin_policy migration."""
    execute_sql_file("p6_59_webauthn_multi_origin_policy.down.sql")
