# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_54_harden_activity_ledger_chain_integrity."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_54_harden_activity_ledger_chain_integrity_migration_lifecycle() -> None:
    """Verify p6_54_harden_activity_ledger_chain_integrity upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_54_harden_activity_ledger_chain_integrity")
        assert prev_rev == "p6_53_harden_migration_governance_invariants"

        # 1. Upgrade to p6_54_harden_activity_ledger_chain_integrity
        await harness.upgrade("p6_54_harden_activity_ledger_chain_integrity")

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_54_harden_activity_ledger_chain_integrity")
