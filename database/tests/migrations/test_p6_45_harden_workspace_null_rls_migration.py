# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_45_harden_workspace_null_rls."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_45_harden_workspace_null_rls_migration_lifecycle() -> None:
    """Verify p6_45_harden_workspace_null_rls upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_45_harden_workspace_null_rls")
        assert prev_rev == "p6_44_harden_phase56_rls_policies"

        async def _assert_hardened_state() -> None:
            null_bypass = await harness.fetch(
                "SELECT tablename, policyname FROM pg_policies "
                "WHERE schemaname = 'public' "
                "  AND ("
                "      COALESCE(qual, '') ILIKE '%app_current_workspace_id() IS NULL%' "
                "      OR COALESCE(with_check, '') ILIKE '%app_current_workspace_id() IS NULL%'"
                "  )"
            )
            assert null_bypass == [], (
                f"Expected zero app_current_workspace_id() IS NULL policies, found: {null_bypass}"
            )

            fn_rows = await harness.fetch(
                "SELECT proname, pg_get_functiondef(p.oid) AS fn_def "
                "FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' "
                "  AND proname IN ("
                "      'app_credential_workspaces', 'app_credential_projects', "
                "      'app_current_workspace_id', 'introspect_ephemeral_mcp_token'"
                "  )"
            )
            by_name = {r["proname"]: r["fn_def"] for r in fn_rows}
            assert "NONE" in by_name["app_credential_workspaces"]
            assert "NONE" in by_name["app_credential_projects"]
            assert "NONE" in by_name["app_current_workspace_id"]
            assert "SECURITY DEFINER" in by_name["introspect_ephemeral_mcp_token"]

        # 1. Upgrade to p6_45_harden_workspace_null_rls
        await harness.upgrade("p6_45_harden_workspace_null_rls")
        await _assert_hardened_state()

        # 2. Downgrade to previous revision and verify pre-p6_45 state restores
        await harness.downgrade(prev_rev)
        reverted_null = await harness.fetch(
            "SELECT tablename, policyname FROM pg_policies "
            "WHERE schemaname = 'public' "
            "  AND tablename = 'activity_record_keys' "
            "  AND policyname = 'activity_record_keys_update_rls' "
            "  AND qual ILIKE '%app_current_workspace_id() IS NULL%'"
        )
        assert len(reverted_null) == 1

        # 3. Upgrade back to head and verify parity
        await harness.upgrade("p6_45_harden_workspace_null_rls")
        await _assert_hardened_state()
