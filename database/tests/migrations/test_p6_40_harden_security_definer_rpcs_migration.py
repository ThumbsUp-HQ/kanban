# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_40_harden_security_definer_rpcs."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_40_harden_security_definer_rpcs_migration_lifecycle() -> None:
    """Verify p6_40 upgrade, downgrade, and re-upgrade enforce ACLs and helpers cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_40_harden_security_definer_rpcs")
        assert prev_rev == "p6_38_shred_confirmation_tokens"

        # 1. Upgrade to p6_40_harden_security_definer_rpcs
        await harness.upgrade("p6_40_harden_security_definer_rpcs")

        # Verify new helper functions & kanban_relay role exist with expected ACLs
        relay_role = await harness.fetch(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'kanban_relay'"
        )
        assert len(relay_role) == 1
        assert relay_role[0]["rolsuper"] is False
        assert relay_role[0]["rolbypassrls"] is False

        acl_rows = await harness.fetch(
            "SELECT p.proname, "
            "  has_function_privilege('kanban_app', p.oid, 'EXECUTE') AS app_exec, "
            "  has_function_privilege('kanban_relay', p.oid, 'EXECUTE') AS relay_exec "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' "
            "  AND p.proname IN ("
            "    'kb_auth_ensure_server_admin_role', 'register_remote_runner', "
            "    'peek_runner_enrollment_token', 'enroll_remote_runner_with_id', "
            "    'normalize_scm_repo_url', 'claim_outbox_batch', "
            "    'mark_outbox_published', 'mark_outbox_failed'"
            "  )"
        )
        by_name = {r["proname"]: r for r in acl_rows}
        assert by_name["kb_auth_ensure_server_admin_role"]["app_exec"] is False
        assert by_name["register_remote_runner"]["app_exec"] is False
        assert by_name["peek_runner_enrollment_token"]["app_exec"] is True
        assert by_name["enroll_remote_runner_with_id"]["app_exec"] is True
        assert by_name["claim_outbox_batch"]["app_exec"] is False
        assert by_name["claim_outbox_batch"]["relay_exec"] is True
        assert by_name["mark_outbox_published"]["app_exec"] is False
        assert by_name["mark_outbox_published"]["relay_exec"] is True
        assert by_name["mark_outbox_failed"]["app_exec"] is False
        assert by_name["mark_outbox_failed"]["relay_exec"] is True

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        dropped_helpers = await harness.fetch(
            "SELECT p.proname FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' "
            "  AND p.proname IN ("
            "    'peek_runner_enrollment_token', 'enroll_remote_runner_with_id', "
            "    'normalize_scm_repo_url'"
            "  )"
        )
        assert dropped_helpers == []

        # 3. Re-upgrade to head
        await harness.upgrade("p6_40_harden_security_definer_rpcs")

        reup_acl = await harness.fetch(
            "SELECT p.proname, "
            "  has_function_privilege('kanban_app', p.oid, 'EXECUTE') AS app_exec "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = 'claim_outbox_batch'"
        )
        assert len(reup_acl) == 1
        assert reup_acl[0]["app_exec"] is False
