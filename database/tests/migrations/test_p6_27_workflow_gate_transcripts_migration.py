# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_27_workflow_gate_transcripts."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_27_workflow_gate_transcripts_migration_lifecycle() -> None:
    """Verify p6_27_workflow_gate_transcripts upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_27_workflow_gate_transcripts")
        assert prev_rev == "p6_26_entity_icons_and_general_ws"

        # 1. Upgrade to p6_27_workflow_gate_transcripts
        await harness.upgrade("p6_27_workflow_gate_transcripts")

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_27_workflow_gate_transcripts")
