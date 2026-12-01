# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and dedupe behaviour tests for p6_28 (KAN-576)."""

from __future__ import annotations

import hashlib

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


async def _seed_multi_role_principal(harness: MigrationHarness) -> asyncpg.Record:
    """Create workspace 'design' whose creator holds several workspace-scope roles."""
    await harness.execute("TRUNCATE workspaces CASCADE")
    token_hmac = hashlib.sha256(b"claim-token").digest()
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
        created = await conn.fetchrow(
            "SELECT * FROM kb_auth_create_workspace('Design', 'design', $1, 'letters', NULL)",
            claimed["principal_id"],
        )
        assert created is not None
        return created
    finally:
        await conn.close()


@pytest.mark.migration
async def test_p6_28_dedupe_list_user_workspaces_migration_lifecycle() -> None:
    """Verify upgrade/downgrade and one-row-per-workspace with highest role winning."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_28_dedupe_list_user_workspaces")
        assert prev_rev == "p6_27_workflow_gate_transcripts"

        await harness.upgrade("p6_28_dedupe_list_user_workspaces")
        created = await _seed_multi_role_principal(harness)
        ws_id = created["workspace_id"]
        pid = created["principal_id"]

        # Demote from SERVER_ADMIN so the multi-binding branch is exercised.
        await harness.execute(
            "DELETE FROM role_bindings WHERE principal_id = $1 AND role = 'SERVER_ADMIN'", pid
        )
        for role in ("WORKSPACE_MEMBER", "WORKSPACE_GUEST"):
            await harness.execute(
                "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) "
                "VALUES ($1, $2, $3::rbac_role, 'workspace')",
                ws_id,
                pid,
                role,
            )
        rows = await harness.fetch("SELECT * FROM kb_auth_list_user_workspaces($1)", pid)
        assert [r["id"] for r in rows] == [ws_id]
        assert rows[0]["role"] == "WORKSPACE_ADMIN"

        await harness.downgrade(prev_rev)
        legacy = await harness.fetch("SELECT * FROM kb_auth_list_user_workspaces($1)", pid)
        assert len(legacy) >= 1
        await harness.upgrade("p6_28_dedupe_list_user_workspaces")
