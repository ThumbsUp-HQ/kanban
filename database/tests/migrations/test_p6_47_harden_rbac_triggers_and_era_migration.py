# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_47_harden_rbac_triggers_and_era."""

from __future__ import annotations

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_47_harden_rbac_triggers_and_era_migration_lifecycle() -> None:
    """Verify p6_47 upgrade hardens RBAC triggers/policies and downgrade reverts cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_47_harden_rbac_triggers_and_era")
        assert prev_rev == "p6_46_harden_tenant_rls_membership"

        async def _assert_hardened() -> None:
            fn_rows = await harness.fetch(
                "SELECT proname, pg_get_functiondef(p.oid) AS fn_def "
                "FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' "
                "  AND proname IN ("
                "      'rbac_role_permissions_governance_trg', "
                "      'rbac_roles_governance_trg', "
                "      'principal_role_labels_governance_trg', "
                "      'principal_role_labels_after_sync_trg', "
                "      'filter_principals_with_object_view', "
                "      'list_project_assignee_suggestions', "
                "      'authorize_realtime_event_recipients'"
                "  )"
            )
            by_name = {r["proname"]: r["fn_def"] for r in fn_rows}
            assert len(by_name) == 7
            for gov_fn in (
                "rbac_role_permissions_governance_trg",
                "rbac_roles_governance_trg",
                "principal_role_labels_governance_trg",
            ):
                assert "kanban_test" not in by_name[gov_fn]
            assert (
                "TG_OP IN ('UPDATE', 'DELETE')" in by_name["principal_role_labels_governance_trg"]
            )
            assert (
                "TG_OP IN ('UPDATE', 'DELETE')" in by_name["principal_role_labels_after_sync_trg"]
            )

            trg_ev = await harness.fetch(
                "SELECT tgtype FROM pg_trigger "
                "WHERE tgname = 'trg_principal_role_labels_after_sync'"
            )
            assert len(trg_ev) == 1
            # PostgreSQL AFTER (bit 0 = 0), ROW (bit 0 = 1 -> tgtype & 1),
            # INSERT (4) | DELETE (8) | UPDATE (16) -> (tgtype & 28) == 28
            assert (trg_ev[0]["tgtype"] & 28) == 28

            era_qual = await harness.fetchval(
                "SELECT qual FROM pg_policies "
                "WHERE tablename = 'effective_resource_access' "
                "  AND policyname = 'effective_resource_access_select_rls'"
            )
            assert "principal_id = ANY" in str(era_qual)

            rt_ins = await harness.fetchval(
                "SELECT with_check FROM pg_policies "
                "WHERE tablename = 'report_templates' "
                "  AND policyname = 'report_templates_insert_rls'"
            )
            assert "app_principal_has_role(NULL::uuid" in str(
                rt_ins
            ) or "app_principal_has_role(NULL" in str(rt_ins)

        # 1. Upgrade to p6_47_harden_rbac_triggers_and_era
        await harness.upgrade("p6_47_harden_rbac_triggers_and_era")
        await _assert_hardened()

        # 2. Downgrade to p6_46_harden_tenant_rls_membership
        await harness.downgrade(prev_rev)
        down_cnt = await harness.fetchval(
            "SELECT count(*) FROM pg_proc "
            "WHERE proname IN ("
            "  'filter_principals_with_object_view', "
            "  'list_project_assignee_suggestions', "
            "  'authorize_realtime_event_recipients'"
            ")"
        )
        assert down_cnt == 0

        # 3. Upgrade back to head
        await harness.upgrade("p6_47_harden_rbac_triggers_and_era")
        await _assert_hardened()
