# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_58_outbox_diagnostics_stats_rpc."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_58_outbox_diagnostics_stats_rpc_migration_lifecycle() -> None:
    """Verify p6_58_outbox_diagnostics_stats_rpc upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_58_outbox_diagnostics_stats_rpc")
        assert prev_rev == "p6_57_restrictive_rls_and_secdef_hardening"

        # 1. Upgrade to p6_58_outbox_diagnostics_stats_rpc
        await harness.upgrade("p6_58_outbox_diagnostics_stats_rpc")

        fn_rows = await harness.fetch(
            "SELECT p.prosecdef, pg_get_userbyid(p.proowner) AS owner, "
            "  has_function_privilege('public', p.oid, 'EXECUTE') AS pub_exec, "
            "  has_function_privilege('kanban_relay', p.oid, 'EXECUTE') AS relay_exec, "
            "  has_function_privilege('kanban_app', p.oid, 'EXECUTE') AS app_exec "
            "FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = 'get_outbox_diagnostics_stats'"
        )
        assert len(fn_rows) == 1
        assert fn_rows[0]["prosecdef"] is True
        assert fn_rows[0]["owner"] == "kanban_migrator"
        assert fn_rows[0]["pub_exec"] is False
        assert fn_rows[0]["relay_exec"] is True
        assert fn_rows[0]["app_exec"] is True

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        gone_rows = await harness.fetch(
            "SELECT p.proname FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = 'get_outbox_diagnostics_stats'"
        )
        assert gone_rows == []

        # 3. Upgrade back to head
        await harness.upgrade("p6_58_outbox_diagnostics_stats_rpc")
