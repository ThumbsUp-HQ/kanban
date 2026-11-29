# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle, constraints, backfill, and RPC tests for p6_26."""

from __future__ import annotations

import hashlib
import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


async def _assert_backfill_and_catalog(
    harness: MigrationHarness,
    ws_default_id: uuid.UUID,
    ws_custom_id: uuid.UUID,
) -> None:
    """Assert untouched seed backfill, custom preservation, columns, and CHECK constraints."""
    default_ws = await harness.fetch(
        "SELECT name, icon_type, icon_emoji FROM workspaces WHERE id = $1",
        ws_default_id,
    )
    assert default_ws[0]["name"] == "General"
    assert default_ws[0]["icon_type"] == "emoji"
    assert default_ws[0]["icon_emoji"] == "👍"

    default_settings = await harness.fetch(
        "SELECT display_name FROM workspace_settings WHERE workspace_id = $1",
        ws_default_id,
    )
    assert default_settings[0]["display_name"] == "General"

    custom_ws = await harness.fetch(
        "SELECT name, icon_type, icon_emoji FROM workspaces WHERE id = $1",
        ws_custom_id,
    )
    assert custom_ws[0]["name"] == "Acme Corp"
    assert custom_ws[0]["icon_type"] == "letters"
    assert custom_ws[0]["icon_emoji"] is None

    for tbl in ("workspaces", "projects"):
        cols = await harness.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = $1",
            tbl,
        )
        col_names = {r["column_name"] for r in cols}
        assert {
            "icon_type",
            "icon_emoji",
            "icon_storage_key",
            "icon_content_type",
            "icon_sha256",
        } <= col_names

        chks = await harness.fetch(
            "SELECT conname FROM pg_constraint WHERE conrelid = $1::regclass AND contype = 'c'",
            f"public.{tbl}",
        )
        chk_names = {r["conname"] for r in chks}
        assert {
            f"chk_{tbl}_icon_type",
            f"chk_{tbl}_icon_emoji_len",
            f"chk_{tbl}_icon_storage_key",
            f"chk_{tbl}_icon_content_type",
            f"chk_{tbl}_icon_sha256_len",
            f"chk_{tbl}_icon_invariants",
        } <= chk_names


async def _assert_check_constraints(
    harness: MigrationHarness,
    ws_custom_id: uuid.UUID,
    valid_key: str,
    valid_sha: bytes,
) -> None:
    """Assert all 6 CHECK constraints reject invalid icon states on workspaces and projects."""
    invalid_cases = [
        ("svg", None, None, None, None),
        ("emoji", None, None, None, None),
        ("letters", "👍", None, None, None),
        ("emoji", "🚀" * 10, None, None, None),
        ("image", None, "bad/key", "image/png", valid_sha),
        ("image", None, valid_key, "image/gif", valid_sha),
        ("image", None, valid_key, "image/png", b"short"),
        ("image", "👍", valid_key, "image/png", valid_sha),
    ]
    bad_ws_id = uuid.uuid4()
    for i_type, i_emoji, i_key, i_ct, i_sha in invalid_cases:
        with pytest.raises(asyncpg.CheckViolationError):
            await harness.execute(
                "INSERT INTO workspaces "
                "(id, slug, name, icon_type, icon_emoji, icon_storage_key, "
                "icon_content_type, icon_sha256) "
                "VALUES ($1, $2, 'Bad', $3, $4, $5, $6, $7)",
                bad_ws_id,
                f"bad-{uuid.uuid4().hex[:8]}",
                i_type,
                i_emoji,
                i_key,
                i_ct,
                i_sha,
            )

    creator_id = uuid.uuid4()
    for idx, (i_type, i_emoji, i_key, i_ct, i_sha) in enumerate(invalid_cases):
        bad_proj_id = uuid.uuid4()
        ident = f"PB{idx}{uuid.uuid4().hex[:4].upper()}"
        await harness.execute(
            "INSERT INTO objects "
            "(id, object_type, workspace_id, project_id, canonical_key, "
            "display_title, created_by_id) "
            "VALUES ($1, 'project', $2, NULL, $3, 'Bad', $4)",
            bad_proj_id,
            ws_custom_id,
            ident,
            creator_id,
        )
        with pytest.raises(asyncpg.CheckViolationError):
            await harness.execute(
                "INSERT INTO projects "
                "(id, object_type, workspace_id, identifier, name, icon_type, icon_emoji, "
                "icon_storage_key, icon_content_type, icon_sha256) "
                "VALUES ($1, 'project', $2, $3, 'Bad', $4, $5, $6, $7, $8)",
                bad_proj_id,
                ws_custom_id,
                ident,
                i_type,
                i_emoji,
                i_key,
                i_ct,
                i_sha,
            )


async def _assert_icon_rpcs(
    harness: MigrationHarness,
    valid_key: str,
    valid_sha: bytes,
) -> None:
    """Assert setup_consume, list_user_workspaces, create_workspace, and workspace_*_icon RPCs."""
    await harness.execute("TRUNCATE workspaces CASCADE")
    token_hmac = hashlib.sha256(b"claim-token").digest()
    conn = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    try:
        await conn.execute("SET SESSION AUTHORIZATION kanban_app")
        assert await conn.fetchval("SELECT kb_auth.setup_mint_token($1, 3600)", token_hmac) is True

        claimed = await conn.fetchrow(
            "SELECT * FROM kb_auth.setup_consume_and_create_admin("
            "$1, 'admin', 'Admin User', 'admin@example.com', "
            "'$argon2id$v=19$m=65536,t=3,p=4$fakehash$fakehash'"
            ")",
            token_hmac,
        )
        assert claimed is not None
        admin_pid = claimed["principal_id"]
        general_ws_id = claimed["workspace_id"]

        ws_rows = await conn.fetch("SELECT * FROM kb_auth_list_user_workspaces($1)", admin_pid)
        assert len(ws_rows) == 1
        assert ws_rows[0]["id"] == general_ws_id
        assert ws_rows[0]["name"] == "General"
        assert ws_rows[0]["slug"] == "default"
        assert ws_rows[0]["icon_type"] == "emoji"
        assert ws_rows[0]["icon_emoji"] == "👍"
        assert "icon_storage_key" not in dict(ws_rows[0])

        created = await conn.fetchrow(
            "SELECT * FROM kb_auth_create_workspace('Design', 'design', $1, 'emoji', '🎨')",
            admin_pid,
        )
        assert created is not None
        design_ws_id = created["workspace_id"]

        stranger_id = uuid.uuid4()
        assert (
            await conn.fetch(
                "SELECT * FROM kb_auth.workspace_get_icon($1, $2)",
                design_ws_id,
                stranger_id,
            )
            == []
        )
        with pytest.raises(asyncpg.NoDataFoundError):
            await conn.fetch(
                "SELECT * FROM kb_auth.workspace_set_icon($1, $2, 'letters')",
                design_ws_id,
                stranger_id,
            )

        icon_row = await conn.fetchrow(
            "SELECT * FROM kb_auth.workspace_get_icon($1, $2)",
            design_ws_id,
            admin_pid,
        )
        assert icon_row is not None
        assert icon_row["icon_type"] == "emoji"
        assert icon_row["icon_emoji"] == "🎨"

        updated = await conn.fetchrow(
            "SELECT * FROM kb_auth.workspace_set_icon($1, $2, 'image', NULL, $3, 'image/png', $4)",
            design_ws_id,
            admin_pid,
            valid_key,
            valid_sha,
        )
        assert updated is not None
        assert updated["icon_type"] == "image"
        assert updated["icon_sha256"] == valid_sha
    finally:
        await conn.close()


@pytest.mark.migration
async def test_p6_26_entity_icons_and_general_ws_migration_lifecycle() -> None:
    """Verify p6_26 upgrade, downgrade, untouched-seed backfill, CHECK constraints, and RPCs."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_26_entity_icons_and_general_ws")
        assert prev_rev == "p6_25_drop_mcp_read_taint"

        await harness.upgrade(prev_rev)
        ws_default_id = uuid.uuid4()
        ws_custom_id = uuid.uuid4()
        await harness.execute(
            "INSERT INTO workspaces (id, slug, name) VALUES ($1, 'default', 'Default Workspace')",
            ws_default_id,
        )
        await harness.execute(
            "INSERT INTO workspaces (id, slug, name) VALUES ($1, 'acme', 'Acme Corp')",
            ws_custom_id,
        )

        await harness.upgrade("p6_26_entity_icons_and_general_ws")
        valid_sha = hashlib.sha256(b"test").digest()
        valid_key = f"sha256/{valid_sha.hex()[:2]}/{valid_sha.hex()[2:4]}/{valid_sha.hex()}"

        await _assert_backfill_and_catalog(harness, ws_default_id, ws_custom_id)
        await _assert_check_constraints(harness, ws_custom_id, valid_key, valid_sha)
        await _assert_icon_rpcs(harness, valid_key, valid_sha)

        await harness.downgrade(prev_rev)
        await harness.upgrade("p6_26_entity_icons_and_general_ws")
