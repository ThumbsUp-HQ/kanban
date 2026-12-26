# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and ownership test for p6_68_fake_env_decoy_settings."""

from __future__ import annotations

import uuid

import asyncpg  # type: ignore[import-untyped]  # asyncpg lacks PEP 561 py.typed marker
import pytest

from database.tests.migration_harness import MigrationHarness


async def _verify_p6_68_state(harness: MigrationHarness) -> None:
    """Verify columns, ownership, RLS, and RPC behavior after p6_68 upgrade."""
    col_rows = await harness.fetch(
        """
        SELECT column_name, is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'system_settings'
          AND column_name IN ('fake_env_decoy_enabled', 'fake_env_decoy_salt')
        ORDER BY column_name
        """
    )
    assert len(col_rows) == 2
    assert col_rows[0]["column_name"] == "fake_env_decoy_enabled"
    assert col_rows[0]["is_nullable"] == "NO"
    assert col_rows[1]["column_name"] == "fake_env_decoy_salt"
    assert col_rows[1]["is_nullable"] == "NO"

    fn_owners = await harness.fetch(
        """
        SELECT p.proname, pg_get_userbyid(p.proowner) AS owner
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'kb_auth'
          AND p.proname IN ('system_settings_get', 'system_settings_upsert')
        ORDER BY p.proname
        """
    )
    assert len(fn_owners) == 2
    assert all(row["owner"] == "kb_auth_owner" for row in fn_owners)

    ws_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    await harness.execute(
        "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'P668 WS')",
        ws_id,
        f"p668-{ws_id.hex[:8]}",
    )
    await harness.execute(
        """
        INSERT INTO public.principals (id, workspace_id, principal_type, display_name)
        VALUES ($1, $3, 'USER', 'P668 Admin'), ($2, $3, 'USER', 'P668 Member')
        """,
        admin_id,
        member_id,
        ws_id,
    )
    await harness.execute(
        """
        INSERT INTO public.role_bindings (id, workspace_id, principal_id, role, scope_type)
        VALUES ($1, $2, $3, 'SERVER_ADMIN', 'server')
        """,
        uuid.uuid4(),
        ws_id,
        admin_id,
    )

    conn = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    try:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute("SELECT set_config('app.principal_id', $1, true)", str(member_id))
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.fetch(
                    "SELECT * FROM kb_auth.system_settings_upsert("
                    "true, true, 'deny', '[]'::jsonb, $1, true, 'abcd')",
                    member_id,
                )

        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute("SELECT set_config('app.principal_id', $1, true)", str(admin_id))
            row = await conn.fetchrow(
                "SELECT * FROM kb_auth.system_settings_upsert("
                "true, true, 'deny', '[]'::jsonb, $1, true, $2)",
                admin_id,
                "a" * 64,
            )
            assert row is not None
            assert row["fake_env_decoy_enabled"] is True
            assert row["fake_env_decoy_salt"] == "a" * 64

            fetched = await conn.fetchrow("SELECT * FROM kb_auth.system_settings_get()")
            assert fetched is not None
            assert fetched["fake_env_decoy_enabled"] is True
            assert fetched["fake_env_decoy_salt"] == "a" * 64
    finally:
        await conn.close()


@pytest.mark.migration
async def test_p6_68_fake_env_decoy_settings_migration_lifecycle() -> None:
    """Verify p6_68 upgrade, kb_auth_owner RPCs, downgrade, and re-upgrade."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_68_fake_env_decoy_settings")
        assert prev_rev == "p6_67_project_benchmark_fixture_flag"

        # 1. Upgrade to p6_68_fake_env_decoy_settings
        await harness.upgrade("p6_68_fake_env_decoy_settings")
        await _verify_p6_68_state(harness)

        # 2. Downgrade to previous revision restores 5-param RPCs and drops columns
        await harness.downgrade(prev_rev)
        cols_after_down = await harness.fetchval(
            """
            SELECT COUNT(*) FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'system_settings'
              AND column_name IN ('fake_env_decoy_enabled', 'fake_env_decoy_salt')
            """
        )
        assert cols_after_down == 0

        down_rows = await harness.fetch("SELECT * FROM kb_auth.system_settings_get()")
        assert len(down_rows) == 1
        assert "fake_env_decoy_enabled" not in down_rows[0]
        assert "fake_env_decoy_salt" not in down_rows[0]

        # 3. Re-upgrade back to head
        await harness.upgrade("p6_68_fake_env_decoy_settings")
        cols_after_reup = await harness.fetchval(
            """
            SELECT COUNT(*) FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'system_settings'
              AND column_name IN ('fake_env_decoy_enabled', 'fake_env_decoy_salt')
            """
        )
        assert cols_after_reup == 2
        reup_rows = await harness.fetch("SELECT * FROM kb_auth.system_settings_get()")
        assert len(reup_rows) == 1
        assert reup_rows[0]["fake_env_decoy_enabled"] is False
        assert reup_rows[0]["fake_env_decoy_salt"] == ""
