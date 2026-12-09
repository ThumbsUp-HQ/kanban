# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_51_harden_role_bindings_server_admin_rls."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_51_harden_role_bindings_server_admin_rls_migration_lifecycle() -> None:
    """Verify p6_51_harden_role_bindings_server_admin_rls upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_51_harden_role_bindings_server_admin_rls")
        assert prev_rev == "p6_50_agent_kill_switch_era_rpc"

        async def _fetch_policies() -> dict[str, tuple[str, str]]:
            rows = await harness.fetch(
                "SELECT policyname, COALESCE(qual, '') AS qual, COALESCE(with_check, '') AS wc "
                "FROM pg_policies "
                "WHERE schemaname = 'public' AND tablename = 'role_bindings' "
                "  AND policyname IN ('role_bindings_insert_rls', 'role_bindings_update_rls')"
            )
            return {r["policyname"]: (r["qual"], r["wc"]) for r in rows}

        # 1. Upgrade to p6_51_harden_role_bindings_server_admin_rls
        await harness.upgrade("p6_51_harden_role_bindings_server_admin_rls")
        up_policies = await _fetch_policies()
        assert "SERVER_ADMIN" in up_policies["role_bindings_insert_rls"][1]
        assert "<>" in up_policies["role_bindings_insert_rls"][1]
        assert "<>" in up_policies["role_bindings_update_rls"][0]
        assert "<>" in up_policies["role_bindings_update_rls"][1]

        # 2. Downgrade to previous revision and verify p1_14 definitions are restored
        await harness.downgrade(prev_rev)
        down_policies = await _fetch_policies()
        assert "<>" not in down_policies["role_bindings_insert_rls"][1]
        assert "<>" not in down_policies["role_bindings_update_rls"][0]
        assert "<>" not in down_policies["role_bindings_update_rls"][1]

        # 3. Upgrade back to head
        await harness.upgrade("p6_51_harden_role_bindings_server_admin_rls")
        reup_policies = await _fetch_policies()
        assert reup_policies == up_policies
