# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_72_customizable_rework_breaker_bounds."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_72_customizable_rework_breaker_bounds_migration_lifecycle() -> None:
    """Verify p6_72_customizable_rework_breaker_bounds upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_72_customizable_rework_breaker_bounds")
        assert prev_rev == "p6_71_harden_rls_gucs_switch_and_era"

        # 1. Upgrade to p6_72_customizable_rework_breaker_bounds
        await harness.upgrade("p6_72_customizable_rework_breaker_bounds")

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_72_customizable_rework_breaker_bounds")
