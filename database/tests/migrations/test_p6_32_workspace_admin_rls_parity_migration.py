# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_32_workspace_admin_rls_parity."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_32_workspace_admin_rls_parity_migration_lifecycle() -> None:
    """Verify p6_32_workspace_admin_rls_parity upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_32_workspace_admin_rls_parity")
        assert prev_rev == "p6_32_meatloaf_achievements"

        # 1. Upgrade to p6_32_workspace_admin_rls_parity
        await harness.upgrade("p6_32_workspace_admin_rls_parity")

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_32_workspace_admin_rls_parity")
