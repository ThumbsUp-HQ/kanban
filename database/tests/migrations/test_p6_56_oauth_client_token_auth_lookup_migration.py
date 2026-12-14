# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_56_oauth_client_token_auth_lookup."""

from __future__ import annotations

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_56_oauth_client_token_auth_lookup_migration_lifecycle() -> None:
    """Verify p6_56 upgrade adds lookup_oauth_client_for_token_auth and reverts cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_56_oauth_client_token_auth_lookup")
        assert prev_rev == "p6_55_global_workload_jti_issuer_uniqueness"

        async def _assert_upgraded() -> None:
            fn_rows = await harness.fetch(
                "SELECT p.prosecdef, pg_get_userbyid(p.proowner) AS owner, "
                "       p.proconfig, pg_get_functiondef(p.oid) AS fn_def "
                "FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' "
                "  AND p.proname = 'lookup_oauth_client_for_token_auth'"
            )
            assert len(fn_rows) == 1
            fn_row = fn_rows[0]
            assert fn_row["prosecdef"] is True
            assert fn_row["owner"] == "kanban_migrator"
            assert "search_path=pg_catalog, public" in list(fn_row["proconfig"] or [])
            assert "client_secret_hash" in fn_row["fn_def"]

            fn_sig = "lookup_oauth_client_for_token_auth(uuid)"
            priv_rows = await harness.fetch(
                "SELECT "
                f"  has_function_privilege('kanban_app', '{fn_sig}', 'EXECUTE') AS app_exec, "
                "  has_function_privilege("
                f"    'kanban_migrator', '{fn_sig}', 'EXECUTE'"
                "  ) AS mig_exec, "
                "  has_function_privilege("
                f"    'app_rls_reader', '{fn_sig}', 'EXECUTE'"
                "  ) AS reader_exec, "
                f"  has_function_privilege('public', '{fn_sig}', 'EXECUTE') AS pub_exec"
            )
            assert len(priv_rows) == 1
            priv_row = priv_rows[0]
            assert priv_row["app_exec"] is True
            assert priv_row["mig_exec"] is True
            assert priv_row["reader_exec"] is False
            assert priv_row["pub_exec"] is False

            null_rows = await harness.fetch(
                "SELECT * FROM lookup_oauth_client_for_token_auth(NULL::uuid)"
            )
            assert null_rows == []

        # 1. Upgrade to p6_56_oauth_client_token_auth_lookup
        await harness.upgrade("p6_56_oauth_client_token_auth_lookup")
        await _assert_upgraded()

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)
        fn_cnt_down = await harness.fetchval(
            "SELECT count(*) FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' "
            "  AND p.proname = 'lookup_oauth_client_for_token_auth'"
        )
        assert fn_cnt_down == 0

        # 3. Upgrade back to head
        await harness.upgrade("p6_56_oauth_client_token_auth_lookup")
        await _assert_upgraded()
