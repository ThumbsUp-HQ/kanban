# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Revoke agent-runtime from kanban_app and harden ai_provider_secret (KAN-786).

Revision ID: p6_43_harden_ai_provider_secret_rls
Revises: p6_42_harden_outbox_rls_and_replay
Create Date: 2026-12-07 19:58:26.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_43_harden_ai_provider_secret_rls"
down_revision: str | None = "p6_42_harden_outbox_rls_and_replay"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_43_harden_ai_provider_secret_rls migration."""
    execute_sql_file("p6_43_harden_ai_provider_secret_rls.up.sql")


def downgrade() -> None:
    """Revert p6_43_harden_ai_provider_secret_rls migration."""
    execute_sql_file("p6_43_harden_ai_provider_secret_rls.down.sql")
