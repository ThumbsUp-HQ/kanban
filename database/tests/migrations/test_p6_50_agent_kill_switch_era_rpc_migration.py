# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_50_agent_kill_switch_era_rpc."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_50_agent_kill_switch_era_rpc_migration_lifecycle() -> None:
    """Verify p6_50_agent_kill_switch_era_rpc upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_50_agent_kill_switch_era_rpc")
        assert prev_rev == "p6_49_access_manifest_object_era_rpc"

        # 1. Upgrade to p6_50_agent_kill_switch_era_rpc
        await harness.upgrade("p6_50_agent_kill_switch_era_rpc")

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_50_agent_kill_switch_era_rpc")
