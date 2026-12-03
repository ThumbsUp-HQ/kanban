# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""support unauthenticated discoverable passkey login challenges and principal lookup.

Revision ID: p6_33_webauthn_discoverable_login
Revises: p6_32_workspace_admin_rls_parity
Create Date: 2026-12-03 02:31:10.000000
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = "p6_33_webauthn_discoverable_login"
down_revision: str | None = "p6_32_workspace_admin_rls_parity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply p6_33_webauthn_discoverable_login migration."""
    execute_sql_file("p6_33_webauthn_discoverable_login.up.sql")


def downgrade() -> None:
    """Revert p6_33_webauthn_discoverable_login migration."""
    execute_sql_file("p6_33_webauthn_discoverable_login.down.sql")
