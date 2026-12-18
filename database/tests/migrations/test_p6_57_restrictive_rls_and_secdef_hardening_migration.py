# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_57_restrictive_rls_and_secdef_hardening (KAN-855)."""

from __future__ import annotations

import pytest

from database.tests.migration_harness import MigrationHarness

_EXPECTED_SCOPE_MASKS: dict[str, int] = {
    "session": 255,
    "read": 1,
    "realtime": 1,
    "agent:read": 1,
    "docs:read": 1,
    "admin:read": 1,
    "comment": 3,
    "write": 31,
    "agent:write": 31,
    "docs:write": 31,
    "share": 33,
    "admin:write": 127,
    "admin:destructive": 255,
}


@pytest.mark.migration
async def test_p6_57_restrictive_rls_and_secdef_hardening_migration_lifecycle() -> None:
    """Verify p6_57 upgrade -> downgrade -> upgrade preserves AS RESTRICTIVE RLS and SECDEF ACLs."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_57_restrictive_rls_and_secdef_hardening")
        assert prev_rev == "p6_56_oauth_client_token_auth_lookup"

        # 1. Upgrade to p6_57_restrictive_rls_and_secdef_hardening
        await harness.upgrade("p6_57_restrictive_rls_and_secdef_hardening")

        restrictive_rows = await harness.fetch(
            "SELECT tablename, policyname, permissive "
            "FROM pg_policies "
            "WHERE schemaname = 'public' AND policyname LIKE '%_restrictive_ws_rls' "
            "ORDER BY tablename"
        )
        assert len(restrictive_rows) >= 85
        assert all(r["permissive"] == "RESTRICTIVE" for r in restrictive_rows)

        pub_secdef = await harness.fetch(
            "SELECT n.nspname, p.proname "
            "FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE p.prosecdef "
            "  AND n.nspname IN ('public', 'kb_auth', 'kb_infra') "
            "  AND has_function_privilege('public', p.oid, 'EXECUTE')"
        )
        assert pub_secdef == []

        # Verify SQL app_parse_token_scope_mask matches expected bitmasks
        for scope_name, expected_cap in _EXPECTED_SCOPE_MASKS.items():
            rows = await harness.fetch(
                "SELECT public.app_parse_token_scope_mask($1) AS mask",
                scope_name,
            )
            assert int(rows[0]["mask"]) == int(expected_cap), f"Mismatch on scope {scope_name}"
        unknown_rows = await harness.fetch(
            "SELECT public.app_parse_token_scope_mask('unknown:scope') AS mask"
        )
        assert int(unknown_rows[0]["mask"]) == 0

        # 2. Downgrade to p6_56_oauth_client_token_auth_lookup
        await harness.downgrade(prev_rev)

        after_down_restrictive = await harness.fetch(
            "SELECT policyname FROM pg_policies "
            "WHERE schemaname = 'public' AND policyname LIKE '%_restrictive_ws_rls'"
        )
        assert after_down_restrictive == []

        helper_after_down = await harness.fetch(
            "SELECT proname FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = 'app_parse_token_scope_mask'"
        )
        assert helper_after_down == []

        # 3. Re-upgrade back to p6_57_restrictive_rls_and_secdef_hardening
        await harness.upgrade("p6_57_restrictive_rls_and_secdef_hardening")

        reup_restrictive = await harness.fetch(
            "SELECT count(*) AS cnt FROM pg_policies "
            "WHERE schemaname = 'public' AND policyname LIKE '%_restrictive_ws_rls'"
        )
        assert int(reup_restrictive[0]["cnt"]) == len(restrictive_rows)
