# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Add workspace features_json and project feature_overrides_json with modules RLS parity.

Revision ID: p6_34_configurable_feature_toggles
Revises: p6_33_webauthn_discoverable_login
Create Date: 2026-12-03 04:26:38.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_34_configurable_feature_toggles"
down_revision: str | None = "p6_33_webauthn_discoverable_login"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_34_configurable_feature_toggles migration."""
    execute_sql_file("p6_34_configurable_feature_toggles.up.sql")


def downgrade() -> None:
    """Revert p6_34_configurable_feature_toggles migration."""
    execute_sql_file("p6_34_configurable_feature_toggles.down.sql")
