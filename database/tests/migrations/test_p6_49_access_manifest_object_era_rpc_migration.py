# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_49_access_manifest_object_era_rpc."""

from __future__ import annotations

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_49_access_manifest_object_era_rpc_migration_lifecycle() -> None:
    """Verify p6_49 upgrade creates AccessManifest ERA RPCs and reverts cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_49_access_manifest_object_era_rpc")
        assert prev_rev == "p6_48_workload_jwt_revocation_and_principal"

        async def _assert_upgraded() -> None:
            fn_cnt = await harness.fetchval(
                "SELECT count(*) FROM pg_proc "
                "WHERE proname IN ('list_object_effective_access', 'list_objects_effective_access')"
            )
            assert fn_cnt == 2

            rel_privs = await harness.fetchval(
                "SELECT count(*) FROM pg_proc "
                "WHERE proname IN ("
                "  'list_object_effective_access', 'list_objects_effective_access'"
                ") "
                "  AND has_function_privilege('kanban_app', oid, 'EXECUTE') "
                "  AND NOT has_function_privilege('app_rls_reader', oid, 'EXECUTE') "
                "  AND NOT has_function_privilege('kanban_relay', oid, 'EXECUTE') "
                "  AND NOT has_function_privilege('public', oid, 'EXECUTE')"
            )
            assert rel_privs == 2

        await harness.upgrade("p6_49_access_manifest_object_era_rpc")
        await _assert_upgraded()

        await harness.downgrade(prev_rev)
        fn_cnt_down = await harness.fetchval(
            "SELECT count(*) FROM pg_proc "
            "WHERE proname IN ('list_object_effective_access', 'list_objects_effective_access')"
        )
        assert fn_cnt_down == 0

        await harness.upgrade("p6_49_access_manifest_object_era_rpc")
        await _assert_upgraded()
