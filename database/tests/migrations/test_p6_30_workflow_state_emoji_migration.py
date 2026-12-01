# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and CHECK constraint tests for p6_30_workflow_state_emoji (KAN-582)."""

from __future__ import annotations

import hashlib

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_30_workflow_state_emoji_migration_lifecycle() -> None:
    """Verify p6_30 upgrade, workflow_states.emoji CHECK constraint, and reversible downgrade."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_30_workflow_state_emoji")
        assert prev_rev == "p6_29_editable_custom_fields"

        # 1. Upgrade to p6_30_workflow_state_emoji
        await harness.upgrade("p6_30_workflow_state_emoji")

        col_rows = await harness.fetch(
            "SELECT column_name, data_type, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "  AND table_name = 'workflow_states' "
            "  AND column_name = 'emoji'"
        )
        assert len(col_rows) == 1
        assert col_rows[0]["data_type"] == "text"
        assert col_rows[0]["is_nullable"] == "YES"

        # Seed workspace, admin, and project to exercise CHECK constraints
        await harness.execute("TRUNCATE workspaces CASCADE")
        token_hmac = hashlib.sha256(b"p6-30-claim").digest()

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

        proj_id = await harness.fetchval(
            "SELECT register_object('project'::object_kind, $1, NULL, 'EMJ', 'Emoji Proj', $2)",
            ws_id,
            admin_id,
        )
        await harness.execute(
            "INSERT INTO projects (id, object_type, workspace_id, identifier, name) "
            "VALUES ($1, 'project', $2, 'EMJ', 'Emoji Proj')",
            proj_id,
            ws_id,
        )

        # Valid NULL and valid emoji succeed
        st_id = await harness.fetchval(
            "INSERT INTO workflow_states "
            "(workspace_id, project_id, name, state_group, emoji, color_hex, sort_order) "
            "VALUES ($1, $2, 'Crazy_Ideas', 'backlog', '💡', '#f59e0b', 5) RETURNING id",
            ws_id,
            proj_id,
        )
        assert st_id is not None

        await harness.execute(
            "UPDATE workflow_states SET emoji = NULL WHERE id = $1",
            st_id,
        )
        await harness.execute(
            "UPDATE workflow_states SET emoji = '🧪✨' WHERE id = $1",
            st_id,
        )

        # Hostile inputs violate chk_workflow_states_emoji
        for bad_emoji in ("", "💡 ", "💡\n", "<script>", "🚀" * 9):
            with pytest.raises(asyncpg.CheckViolationError):
                await harness.execute(
                    "UPDATE workflow_states SET emoji = $1 WHERE id = $2",
                    bad_emoji,
                    st_id,
                )

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)
        col_after_down = await harness.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "  AND table_name = 'workflow_states' "
            "  AND column_name = 'emoji'"
        )
        assert col_after_down == []

        # 3. Upgrade back to head
        await harness.upgrade("p6_30_workflow_state_emoji")
        col_after_reup = await harness.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "  AND table_name = 'workflow_states' "
            "  AND column_name = 'emoji'"
        )
        assert len(col_after_reup) == 1
