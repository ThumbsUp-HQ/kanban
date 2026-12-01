# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Dedupe kb_auth_list_user_workspaces by role precedence.

Revision ID: p6_28_dedupe_list_user_workspaces
Revises: p6_27_workflow_gate_transcripts
Create Date: 2026-12-01 03:06:46.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_28_dedupe_list_user_workspaces"
down_revision: str | None = "p6_27_workflow_gate_transcripts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_28_dedupe_list_user_workspaces migration."""
    execute_sql_file("p6_28_dedupe_list_user_workspaces.up.sql")


def downgrade() -> None:
    """Revert p6_28_dedupe_list_user_workspaces migration."""
    execute_sql_file("p6_28_dedupe_list_user_workspaces.down.sql")
