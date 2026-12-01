# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_31_oauth_grant_resource_and_pkce_enforce."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_31_oauth_grant_resource_and_pkce_enforce_migration_lifecycle() -> None:
    """Verify p6_31_oauth_grant_resource_and_pkce_enforce upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_31_oauth_grant_resource_and_pkce_enforce")
        assert prev_rev == "p6_30_workflow_state_emoji"

        # 1. Upgrade to p6_31_oauth_grant_resource_and_pkce_enforce
        await harness.upgrade("p6_31_oauth_grant_resource_and_pkce_enforce")

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_31_oauth_grant_resource_and_pkce_enforce")
