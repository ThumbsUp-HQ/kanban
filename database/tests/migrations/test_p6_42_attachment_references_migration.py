# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_42_attachment_references."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_42_attachment_references_migration_lifecycle() -> None:
    """Verify p6_42_attachment_references upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_42_attachment_references")
        assert prev_rev == "p6_41_harden_email_automerge_and_switch"

        # 1. Upgrade to p6_42_attachment_references
        await harness.upgrade("p6_42_attachment_references")

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_42_attachment_references")
