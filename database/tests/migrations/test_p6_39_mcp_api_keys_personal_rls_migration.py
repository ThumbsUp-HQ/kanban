# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and security gate tests for p6_39_mcp_api_keys_personal_rls (KAN-745)."""

from __future__ import annotations

import hashlib
import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


async def _probe_personal_key_insert(
    harness: MigrationHarness,
    ctx_ids: tuple[uuid.UUID, uuid.UUID],
    *,
    target_ws: uuid.UUID | None,
    scope_tier: str,
    surface: str,
) -> bool:
    """Attempt a personal_user INSERT into mcp_api_keys as kanban_app; return True if allowed."""
    member_id, ws_a = ctx_ids
    key_prefix = "kb_adm_" if surface == "admin" else "kb_agt_"
    conn = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    try:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true), "
                "set_config('app.workspace_id', $2, true)",
                str(member_id),
                str(ws_a),
            )
            try:
                await conn.execute(
                    "INSERT INTO mcp_api_keys "
                    "(workspace_id, principal_id, surface, key_prefix, key_sha256, display_hint, "
                    " scopes, created_by_id, scope_tier, owner_kind) "
                    "VALUES ($1, $2, $3, $4, $5, 'abcd', ARRAY['agent:read'], $2, $6, "
                    " 'personal_user')",
                    target_ws,
                    member_id,
                    surface,
                    key_prefix,
                    hashlib.sha256(uuid.uuid4().bytes).digest(),
                    scope_tier,
                )
            except asyncpg.InsufficientPrivilegeError:
                return False
            else:
                return True
    finally:
        await conn.close()


async def _count_keys_unbound_ws(harness: MigrationHarness) -> int:
    """Query mcp_api_keys as kanban_app with app.workspace_id unset."""
    conn = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    try:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', '', true), "
                "set_config('app.workspace_id', '', true)"
            )
            val = await conn.fetchval("SELECT count(*) FROM mcp_api_keys")
            return int(val or 0)
    finally:
        await conn.close()


@pytest.mark.migration
async def test_p6_39_mcp_api_keys_personal_rls_migration_lifecycle() -> None:
    """Verify p6_39 closes SEC-DBRLS-002 bypasses and downgrade reverts cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_39_mcp_api_keys_personal_rls")
        assert prev_rev == "p6_38_rls_credential_boundary_gucs"

        # 1. Upgrade to p6_38 and seed two workspaces, a MEMBER user, and a global key
        await harness.upgrade(prev_rev)

        ws_a = uuid.uuid4()
        ws_b = uuid.uuid4()
        member_id = uuid.uuid4()

        for ws_id, name in ((ws_a, "Mig WS A"), (ws_b, "Mig WS B")):
            await harness.execute(
                "INSERT INTO workspaces (id, slug, name) VALUES ($1, $2, $3)",
                ws_id,
                f"ws-{ws_id.hex[:10]}",
                name,
            )

        await harness.execute(
            "SELECT register_object('user'::object_kind, $1, NULL, $2, 'Member', $3, $3)",
            ws_a,
            f"usr-{member_id.hex[:10]}",
            member_id,
        )
        await harness.execute(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES ($1, 'USER', $2, 'Member', 'ACTIVE')",
            member_id,
            ws_a,
        )
        await harness.execute(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES ($1, 'user', 'USER', $2, $3)",
            member_id,
            ws_a,
            f"{member_id.hex[:8]}@example.com",
        )
        await harness.execute(
            "INSERT INTO mcp_api_keys "
            "(workspace_id, principal_id, surface, key_prefix, key_sha256, display_hint, "
            " scopes, created_by_id, scope_tier, owner_kind) "
            "VALUES (NULL, $1, 'admin', 'kb_adm_', $2, '9999', ARRAY['admin:read'], $1, "
            " 'global', 'service_bot')",
            member_id,
            hashlib.sha256(b"seeded-global-key").digest(),
        )

        # 2. Upgrade to p6_39 -> personal_user escalation and unbound SELECT fail closed
        await harness.upgrade("p6_39_mcp_api_keys_personal_rls")
        ctx_ids = (member_id, ws_a)

        assert (
            await _probe_personal_key_insert(
                harness,
                ctx_ids,
                target_ws=None,
                scope_tier="global",
                surface="agent",
            )
            is False
        )
        assert (
            await _probe_personal_key_insert(
                harness,
                ctx_ids,
                target_ws=ws_a,
                scope_tier="workspace",
                surface="admin",
            )
            is False
        )
        assert (
            await _probe_personal_key_insert(
                harness,
                ctx_ids,
                target_ws=ws_b,
                scope_tier="workspace",
                surface="agent",
            )
            is False
        )
        assert await _count_keys_unbound_ws(harness) == 0

        # 3. Downgrade back to p6_38 -> legacy p4_14 policies restored
        await harness.downgrade(prev_rev)
        assert (
            await _probe_personal_key_insert(
                harness,
                ctx_ids,
                target_ws=None,
                scope_tier="global",
                surface="agent",
            )
            is True
        )
        assert await _count_keys_unbound_ws(harness) >= 1

        # 4. Upgrade back to head p6_39 -> hardened again
        await harness.upgrade("p6_39_mcp_api_keys_personal_rls")
        assert (
            await _probe_personal_key_insert(
                harness,
                ctx_ids,
                target_ws=None,
                scope_tier="global",
                surface="agent",
            )
            is False
        )
        assert await _count_keys_unbound_ws(harness) == 0
