# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_42_harden_outbox_rls_and_replay."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_42_harden_outbox_rls_and_replay_migration_lifecycle() -> None:
    """Verify p6_42 upgrade, replay RPC & RLS policy hardening, downgrade, and re-upgrade parity."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_42_harden_outbox_rls_and_replay")
        assert prev_rev == "p6_41_harden_email_automerge_and_switch"

        async def _assert_hardened_state() -> None:
            for fn_name in (
                "fetch_replay_outbox_events",
                "get_outbox_retention_stats",
                "get_outbox_missed_count",
            ):
                rows = await harness.fetch(
                    "SELECT pg_get_functiondef(p.oid) AS fn_def, r.rolname AS owner "
                    "FROM pg_proc p "
                    "JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "JOIN pg_roles r ON r.oid = p.proowner "
                    "WHERE n.nspname = 'public' AND p.proname = $1",
                    fn_name,
                )
                assert len(rows) == 1
                assert rows[0]["owner"] == "kanban_migrator"
                assert "app_effective_principal_set" in rows[0]["fn_def"]
                assert "app_current_workspace_id" in rows[0]["fn_def"]

            sigs = (
                "public.fetch_replay_outbox_events(uuid,bigint,integer,integer)",
                "public.get_outbox_retention_stats(uuid,integer)",
                "public.get_outbox_missed_count(uuid,bigint,integer)",
            )
            for sig in sigs:
                acl = (
                    await harness.fetch(
                        "SELECT "
                        "  has_function_privilege('kanban_app', $1, 'EXECUTE') AS app_ok, "
                        "  has_function_privilege('kanban_migrator', $1, 'EXECUTE') AS mig_ok, "
                        "  has_function_privilege('app_rls_reader', $1, 'EXECUTE') AS rls_no, "
                        "  has_function_privilege('kanban_relay', $1, 'EXECUTE') AS relay_no",
                        sig,
                    )
                )[0]
                assert acl["app_ok"] is True
                assert acl["mig_ok"] is True
                assert acl["rls_no"] is False
                assert acl["relay_no"] is False

            pol_rows = await harness.fetch(
                "SELECT pg_get_expr(pol.polwithcheck, pol.polrelid) AS with_check "
                "FROM pg_policy pol "
                "JOIN pg_class c ON c.oid = pol.polrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relname = 'outbox_events' "
                "  AND pol.polname = 'outbox_events_insert_rls'"
            )
            assert len(pol_rows) == 1
            assert "app_effective_principal_set" in pol_rows[0]["with_check"]

        # 1. Upgrade to p6_42_harden_outbox_rls_and_replay
        await harness.upgrade("p6_42_harden_outbox_rls_and_replay")
        await _assert_hardened_state()

        # 2. Downgrade to p6_41 and confirm prior p4_22 / p1_18 definitions return
        await harness.downgrade(prev_rev)
        pol_down = await harness.fetch(
            "SELECT pg_get_expr(pol.polwithcheck, pol.polrelid) AS with_check "
            "FROM pg_policy pol "
            "JOIN pg_class c ON c.oid = pol.polrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relname = 'outbox_events' "
            "  AND pol.polname = 'outbox_events_insert_rls'"
        )
        assert "app_effective_principal_set" not in pol_down[0]["with_check"]

        # 3. Re-upgrade to head and re-assert hardened state
        await harness.upgrade("p6_42_harden_outbox_rls_and_replay")
        await _assert_hardened_state()
