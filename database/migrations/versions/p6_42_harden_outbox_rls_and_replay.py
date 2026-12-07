# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden outbox replay RPCs and outbox_events insert RLS (KAN-748).

Revision ID: p6_42_harden_outbox_rls_and_replay
Revises: p6_41_harden_email_automerge_and_switch
Create Date: 2026-12-07 19:49:41.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_42_harden_outbox_rls_and_replay"
down_revision: str | None = "p6_41_harden_email_automerge_and_switch"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_42_harden_outbox_rls_and_replay migration."""
    execute_sql_file("p6_42_harden_outbox_rls_and_replay.up.sql")


def downgrade() -> None:
    """Revert p6_42_harden_outbox_rls_and_replay migration."""
    execute_sql_file("p6_42_harden_outbox_rls_and_replay.down.sql")
