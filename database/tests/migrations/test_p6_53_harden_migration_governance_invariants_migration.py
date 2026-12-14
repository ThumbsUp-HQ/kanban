# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_53_harden_migration_governance_invariants."""

from __future__ import annotations

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_53_harden_migration_governance_invariants_migration_lifecycle() -> None:
    """Verify p6_53 upgrade re-asserts FORCE RLS and downgrades cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_53_harden_migration_governance_invariants")
        assert prev_rev == "p6_52_restore_agency_agents_reality_checker"

        # 1. Upgrade to p6_53_harden_migration_governance_invariants
        await harness.upgrade("p6_53_harden_migration_governance_invariants")

        rows = await harness.fetch(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' "
            "  AND c.relname IN ("
            "      'scm_artifacts', 'scm_webhook_deliveries',"
            "      'webhook_subscriptions', 'webhook_deliveries'"
            "  ) "
            "ORDER BY c.relname"
        )
        assert len(rows) == 4
        assert all(bool(r["relrowsecurity"]) and bool(r["relforcerowsecurity"]) for r in rows)

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_53_harden_migration_governance_invariants")
