# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle, RLS, and SECURITY DEFINER RPC tests for p6_32_meatloaf_achievements."""

from __future__ import annotations

import hashlib
import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


async def _verify_app_role_boundaries(
    harness: MigrationHarness, ws_id: uuid.UUID, admin_id: uuid.UUID, def_id: uuid.UUID
) -> None:
    app_conn = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    try:
        await app_conn.execute("SET SESSION AUTHORIZATION kanban_app")
        await app_conn.execute(
            "SELECT set_config('app.workspace_id', $1, false), "
            "       set_config('app.principal_id', $2, false)",
            str(ws_id),
            str(admin_id),
        )
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await app_conn.execute(
                "INSERT INTO public.user_metric_counters "
                "(workspace_id, principal_id, metric_key, actor_channel, value) "
                "VALUES ($1, $2, 'onboarding.first_board_action', 'human', 1)",
                ws_id,
                admin_id,
            )
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await app_conn.execute(
                "INSERT INTO public.user_achievements "
                "(workspace_id, principal_id, achievement_id) "
                "VALUES ($1, $2, $3)",
                ws_id,
                admin_id,
                def_id,
            )

        unlocked_1 = await app_conn.fetch(
            "SELECT * FROM kb_infra.apply_metric_signal("
            "$1, $2, 'onboarding.first_board_action', 'human', "
            "1, 'none', NULL, 0, 'tx-1', '{}'::jsonb)",
            ws_id,
            admin_id,
        )
        assert len(unlocked_1) == 1
        assert unlocked_1[0]["slug"] == "first-thrill"

        unlocked_2 = await app_conn.fetch(
            "SELECT * FROM kb_infra.apply_metric_signal("
            "$1, $2, 'onboarding.first_board_action', 'human', "
            "1, 'none', NULL, 0, 'tx-2', '{}'::jsonb)",
            ws_id,
            admin_id,
        )
        assert unlocked_2 == []

        nonce_key = hashlib.sha256(b"sparkle-nonce-1").digest()
        assert await app_conn.fetchval("SELECT kb_infra.mint_metric_nonce($1, 300)", nonce_key)
        assert await app_conn.fetchval("SELECT kb_infra.check_metric_dedup_present($1)", nonce_key)
        assert await app_conn.fetchval("SELECT kb_infra.consume_metric_nonce($1)", nonce_key)
        assert not await app_conn.fetchval("SELECT kb_infra.consume_metric_nonce($1)", nonce_key)
    finally:
        await app_conn.close()


@pytest.mark.migration
async def test_p6_32_meatloaf_achievements_migration_lifecycle() -> None:
    """Verify p6_32 upgrade, FORCE RLS, read-only grants, RPCs, and reversible downgrade."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_32_meatloaf_achievements")
        assert prev_rev == "p6_31_oauth_grant_resource_and_pkce_enforce"

        await harness.upgrade("p6_32_meatloaf_achievements")

        rls_rows = await harness.fetch(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' "
            "  AND c.relname IN ("
            "      'achievement_definitions', 'user_metric_counters', 'user_achievements'"
            "  ) "
            "ORDER BY c.relname"
        )
        assert len(rls_rows) == 3
        for row in rls_rows:
            assert row["relrowsecurity"] is True
            assert row["relforcerowsecurity"] is True

        pref_cols = await harness.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "  AND table_name = 'user_preferences' "
            "  AND column_name IN ('achievement_toast_mode', 'pinned_achievement_ids') "
            "ORDER BY column_name"
        )
        assert [r["column_name"] for r in pref_cols] == [
            "achievement_toast_mode",
            "pinned_achievement_ids",
        ]

        await harness.execute("TRUNCATE workspaces CASCADE")
        token_hmac = hashlib.sha256(b"p6-32-claim").digest()

        conn = await asyncpg.connect(
            user=harness.user, database=harness.db_name, host=harness.socket_dir
        )
        try:
            await conn.execute("SET SESSION AUTHORIZATION kanban_app")
            await conn.fetchval("SELECT kb_auth.setup_mint_token($1, 3600)", token_hmac)
            claimed = await conn.fetchrow(
                "SELECT * FROM kb_auth.setup_consume_and_create_admin("
                "$1, 'admin', 'Admin User', 'admin@example.com', "
                "'$argon2id$v=19$m=65536,t=3,p=4$fakehash$fakehash')",
                token_hmac,
            )
            assert claimed is not None
            ws_id = claimed["workspace_id"]
            admin_id = claimed["principal_id"]
        finally:
            await conn.close()

        def_id = uuid.uuid4()
        await harness.execute(
            "INSERT INTO public.achievement_definitions "
            "(id, slug, series_slug, tier, title, description, category, rarity, "
            " icon_asset_path, metric_key, actor_channel, threshold_value) "
            "VALUES ($1, 'first-thrill', NULL, NULL, 'First Thrill', 'First action', "
            " 'onboarding', 'common', '/assets/meatloaf/01-first-kanban-thrill.webp', "
            " 'onboarding.first_board_action', 'all', 1)",
            def_id,
        )

        await _verify_app_role_boundaries(harness, ws_id, admin_id, def_id)

        await harness.downgrade(prev_rev)
        tables_after_down = await harness.fetch(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'public' "
            "  AND tablename IN ("
            "      'achievement_definitions', 'user_metric_counters', 'user_achievements'"
            "  )"
        )
        assert tables_after_down == []

        await harness.upgrade("p6_32_meatloaf_achievements")
        tables_after_reup = await harness.fetch(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'public' "
            "  AND tablename IN ("
            "      'achievement_definitions', 'user_metric_counters', 'user_achievements'"
            "  )"
        )
        assert len(tables_after_reup) == 3
