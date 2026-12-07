# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_41_harden_email_automerge_and_switch."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_41_harden_email_automerge_and_switch_migration_lifecycle() -> None:
    """Verify p6_41 upgrade, ACL/definition hardening, downgrade, and re-upgrade parity."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_41_harden_email_automerge_and_switch")
        assert prev_rev == "p6_40_harden_security_definer_rpcs"

        async def _assert_hardened_state() -> None:
            rows = await harness.fetch(
                "SELECT pg_get_functiondef(p.oid) AS fn_def, r.rolname AS owner "
                "FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "JOIN pg_roles r ON r.oid = p.proowner "
                "WHERE n.nspname = 'kb_auth' AND p.proname = 'identity_provision_new_user'"
            )
            assert len(rows) == 1
            assert rows[0]["owner"] == "kb_auth_owner"
            assert "local_admin_credentials" not in rows[0]["fn_def"]

            sw_rows = await harness.fetch(
                "SELECT pg_get_functiondef(p.oid) AS fn_def, r.rolname AS owner "
                "FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "JOIN pg_roles r ON r.oid = p.proowner "
                "WHERE n.nspname = 'public' AND p.proname = 'kb_auth_switch_workspace'"
            )
            assert len(sw_rows) == 1
            assert sw_rows[0]["owner"] == "kanban_migrator"
            assert "JOIN public.users u ON u.id = p.id" not in sw_rows[0]["fn_def"]
            assert "server-admin+" in sw_rows[0]["fn_def"]

            prov_sig = "kb_auth.identity_provision_new_user(uuid,uuid,text,text,text)"
            sw_sig = "public.kb_auth_switch_workspace(uuid,uuid)"
            acl_rows = await harness.fetch(
                "SELECT "
                "  has_function_privilege('kanban_app', $1, 'EXECUTE') AS app_prov, "
                "  has_function_privilege('app_rls_reader', $1, 'EXECUTE') AS rls_prov, "
                "  has_function_privilege('kanban_relay', $1, 'EXECUTE') AS relay_prov, "
                "  has_function_privilege('kanban_app', $2, 'EXECUTE') AS app_sw, "
                "  has_function_privilege('app_rls_reader', $2, 'EXECUTE') AS rls_sw, "
                "  has_function_privilege('kanban_relay', $2, 'EXECUTE') AS relay_sw",
                prov_sig,
                sw_sig,
            )
            acls = acl_rows[0]
            assert acls["app_prov"] is True
            assert acls["rls_prov"] is False
            assert acls["relay_prov"] is False
            assert acls["app_sw"] is True
            assert acls["rls_sw"] is False
            assert acls["relay_sw"] is False

        # 1. Upgrade to p6_41_harden_email_automerge_and_switch
        await harness.upgrade("p6_41_harden_email_automerge_and_switch")
        await _assert_hardened_state()

        # 2. Downgrade to p6_40 and confirm pre-p6_41 definitions return
        await harness.downgrade(prev_rev)
        downgraded_prov = await harness.fetch(
            "SELECT pg_get_functiondef(p.oid) AS fn_def "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'kb_auth' AND p.proname = 'identity_provision_new_user'"
        )
        assert "local_admin_credentials" in downgraded_prov[0]["fn_def"]

        downgraded_sw = await harness.fetch(
            "SELECT pg_get_functiondef(p.oid) AS fn_def "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = 'kb_auth_switch_workspace'"
        )
        assert "JOIN public.users u ON u.id = p.id" in downgraded_sw[0]["fn_def"]

        # 3. Re-upgrade to head and re-assert hardened state
        await harness.upgrade("p6_41_harden_email_automerge_and_switch")
        await _assert_hardened_state()
