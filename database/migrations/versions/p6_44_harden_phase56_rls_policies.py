# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Harden phase 5-6 WASM, workflow execution, transcript, and commit attestation RLS (KAN-787).

Revision ID: p6_44_harden_phase56_rls_policies
Revises: p6_43_harden_ai_provider_secret_rls
Create Date: 2026-12-07 20:09:28.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_44_harden_phase56_rls_policies"
down_revision: str | None = "p6_43_harden_ai_provider_secret_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_44_harden_phase56_rls_policies migration."""
    execute_sql_file("p6_44_harden_phase56_rls_policies.up.sql")


def downgrade() -> None:
    """Revert p6_44_harden_phase56_rls_policies migration."""
    execute_sql_file("p6_44_harden_phase56_rls_policies.down.sql")
