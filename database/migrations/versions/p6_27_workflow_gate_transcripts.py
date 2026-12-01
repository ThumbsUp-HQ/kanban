# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Persist full workflow gate transaction transcripts.

Revision ID: p6_27_workflow_gate_transcripts
Revises: p6_26_entity_icons_and_general_ws
Create Date: 2026-12-01 01:27:29.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_27_workflow_gate_transcripts"
down_revision: str | None = "p6_26_entity_icons_and_general_ws"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_27_workflow_gate_transcripts migration."""
    execute_sql_file("p6_27_workflow_gate_transcripts.up.sql")


def downgrade() -> None:
    """Revert p6_27_workflow_gate_transcripts migration."""
    execute_sql_file("p6_27_workflow_gate_transcripts.down.sql")
