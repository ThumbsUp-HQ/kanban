# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_35_project_public_shares."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_35_project_public_shares_migration_lifecycle() -> None:
    """Verify p6_35_project_public_shares upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_35_project_public_shares")
        assert prev_rev == "p6_34_configurable_feature_toggles"

        # 1. Upgrade to p6_35_project_public_shares
        await harness.upgrade("p6_35_project_public_shares")

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_35_project_public_shares")
