# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_46_harden_tenant_rls_membership."""

from __future__ import annotations

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_46_harden_tenant_rls_membership_migration_lifecycle() -> None:
    """Verify p6_46 upgrade applies hardened policies/RPCs and downgrade reverts cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_46_harden_tenant_rls_membership")
        assert prev_rev == "p6_45_harden_workspace_null_rls"

        async def _assert_hardened() -> None:
            up_funcs = await harness.fetchval(
                "SELECT count(*) FROM pg_proc "
                "WHERE proname IN ('kb_auth_can_access_workspace', 'list_webhook_dispatch_actors')"
            )
            assert up_funcs == 2

            pol_rows = await harness.fetch(
                "SELECT tablename, policyname, COALESCE(qual, '') AS q, "
                "       COALESCE(with_check, '') AS wc "
                "FROM pg_policies "
                "WHERE schemaname = 'public' "
                "  AND tablename IN ("
                "      'webhook_subscriptions', 'webhook_deliveries', "
                "      'scm_webhook_deliveries', 'destructive_confirmation_tokens', "
                "      'import_entity_mappings', 'default_workflow_hooks'"
                "  )"
            )
            by_key = {(r["tablename"], r["policyname"]): r for r in pol_rows}
            assert (
                "app_effective_principal_set"
                in by_key[("webhook_subscriptions", "webhook_subscriptions_select_rls")]["q"]
            )
            assert (
                "SERVER_ADMIN"
                in by_key[("webhook_subscriptions", "webhook_subscriptions_insert_rls")]["wc"]
            )
            assert (
                "SERVER_ADMIN"
                in by_key[("default_workflow_hooks", "default_workflow_hooks_insert_rls")]["wc"]
            )
            assert (
                "app_effective_principal_set"
                in by_key[("import_entity_mappings", "import_entity_mappings_select_rls")]["q"]
            )

        # 1. Upgrade to p6_46_harden_tenant_rls_membership
        await harness.upgrade("p6_46_harden_tenant_rls_membership")
        await _assert_hardened()

        # 2. Downgrade to p6_45_harden_workspace_null_rls
        await harness.downgrade(prev_rev)
        down_funcs = await harness.fetchval(
            "SELECT count(*) FROM pg_proc "
            "WHERE proname IN ('kb_auth_can_access_workspace', 'list_webhook_dispatch_actors')"
        )
        assert down_funcs == 0

        # 3. Upgrade back to head
        await harness.upgrade("p6_46_harden_tenant_rls_membership")
        await _assert_hardened()
