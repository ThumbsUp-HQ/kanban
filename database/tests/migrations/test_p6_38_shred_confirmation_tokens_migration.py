# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_38_shred_confirmation_tokens."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_38_shred_confirmation_tokens_migration_lifecycle() -> None:
    """Verify p6_38_shred_confirmation_tokens upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_38_shred_confirmation_tokens")
        assert prev_rev == "p6_39_mcp_api_keys_personal_rls"

        # 1. Upgrade to p6_38_shred_confirmation_tokens
        await harness.upgrade("p6_38_shred_confirmation_tokens")

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_38_shred_confirmation_tokens")
