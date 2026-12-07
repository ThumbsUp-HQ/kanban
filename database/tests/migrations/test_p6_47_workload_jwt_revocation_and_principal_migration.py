# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_47_workload_jwt_revocation_and_principal."""

from __future__ import annotations

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_47_workload_jwt_revocation_and_principal_migration_lifecycle() -> None:
    """Verify p6_47 upgrade creates workload revocation/principal helpers and reverts cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_47_workload_jwt_revocation_and_principal")
        assert prev_rev == "p6_46_harden_tenant_rls_membership"

        async def _assert_upgraded() -> None:
            is_nullable = await harness.fetchval(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'oauth_revoked_jtis' "
                "  AND column_name = 'grant_id'"
            )
            assert is_nullable == "YES"

            sp_col = await harness.fetchval(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'workload_identity_policies' "
                "  AND column_name = 'service_principal_id'"
            )
            assert sp_col == 1

            fn_cnt = await harness.fetchval(
                "SELECT count(*) FROM pg_proc "
                "WHERE proname IN ("
                "  'revoke_workload_jwt_jti', "
                "  'ensure_workload_service_principal', "
                "  'check_workload_policy_status'"
                ")"
            )
            assert fn_cnt == 3

        # 1. Upgrade to p6_47_workload_jwt_revocation_and_principal
        await harness.upgrade("p6_47_workload_jwt_revocation_and_principal")
        await _assert_upgraded()

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)
        is_nullable_down = await harness.fetchval(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'oauth_revoked_jtis' "
            "  AND column_name = 'grant_id'"
        )
        assert is_nullable_down == "NO"
        fn_cnt_down = await harness.fetchval(
            "SELECT count(*) FROM pg_proc "
            "WHERE proname IN ("
            "  'revoke_workload_jwt_jti', "
            "  'ensure_workload_service_principal', "
            "  'check_workload_policy_status'"
            ")"
        )
        assert fn_cnt_down == 0

        # 3. Upgrade back to head
        await harness.upgrade("p6_47_workload_jwt_revocation_and_principal")
        await _assert_upgraded()
