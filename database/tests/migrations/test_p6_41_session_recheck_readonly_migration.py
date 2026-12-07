# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and security gate tests for p6_41_session_recheck_readonly (KAN-645)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_41_session_recheck_readonly_migration_lifecycle() -> None:
    """Verify p6_41_session_recheck_readonly upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_41_session_recheck_readonly")
        assert prev_rev == "p6_40_harden_security_definer_rpcs"

        # 1. Upgrade to p6_41_session_recheck_readonly
        await harness.upgrade("p6_41_session_recheck_readonly")

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade("p6_41_session_recheck_readonly")


@pytest.mark.migration
async def test_p6_41_session_recheck_readonly_rpc_invariants() -> None:
    """Verify session_check_readonly is non-sliding and enforces principals.status='ACTIVE'."""
    async with MigrationHarness() as harness:
        await harness.upgrade("p6_41_session_recheck_readonly")

        ws_id = uuid.uuid4()
        user_id = uuid.uuid4()
        sess_id = uuid.uuid4()
        token_sha = b"\x22" * 32
        stale_last_seen = datetime.now(UTC) - timedelta(minutes=10)
        initial_idle_exp = datetime.now(UTC) + timedelta(minutes=20)
        abs_exp = datetime.now(UTC) + timedelta(hours=12)

        await harness.execute(
            "INSERT INTO workspaces (id, name, slug) VALUES ($1, 'Mig WS', $2)",
            ws_id,
            f"ws-{ws_id.hex[:8]}",
        )
        await harness.execute(
            "INSERT INTO principals (id, workspace_id, principal_type, display_name, status) "
            "VALUES ($1, $2, 'USER', 'Mig User', 'ACTIVE')",
            user_id,
            ws_id,
        )
        await harness.execute(
            """
            SELECT kb_auth.session_create(
                $1, $2, $3, $4,
                NULL, 1::SMALLINT, NULL, FALSE,
                $5, $6, NULL, FALSE, NULL
            )
            """,
            sess_id,
            token_sha,
            user_id,
            ws_id,
            initial_idle_exp,
            abs_exp,
        )
        await harness.execute(
            "UPDATE sessions SET last_seen_at = $1 WHERE id = $2",
            stale_last_seen,
            sess_id,
        )

        # Execute RPCs under kanban_app role to validate grants and RLS parity
        conn = await asyncpg.connect(
            user=harness.user, database=harness.db_name, host=harness.socket_dir
        )
        try:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE kanban_app")
                null_rows = await conn.fetch(
                    "SELECT * FROM kb_auth.session_check_readonly(NULL::bytea)"
                )
                assert null_rows == []

                rows = await conn.fetch(
                    "SELECT * FROM kb_auth.session_check_readonly($1)",
                    token_sha,
                )
                assert len(rows) == 1
                assert rows[0]["last_seen_at"] == stale_last_seen
                assert rows[0]["idle_expires_at"] == initial_idle_exp
        finally:
            await conn.close()

        # Verify persisted table columns were NOT slid by session_check_readonly
        stored = await harness.fetch(
            "SELECT last_seen_at, idle_expires_at FROM sessions WHERE id = $1",
            sess_id,
        )
        assert stored[0]["last_seen_at"] == stale_last_seen
        assert stored[0]["idle_expires_at"] == initial_idle_exp

        # Verify session_resolve DOES slide last_seen_at when active HTTP request runs
        resolved = await harness.fetch(
            "SELECT last_seen_at, idle_expires_at FROM kb_auth.session_resolve($1)",
            token_sha,
        )
        assert len(resolved) == 1
        assert resolved[0]["last_seen_at"] > stale_last_seen
        assert resolved[0]["idle_expires_at"] > initial_idle_exp

        # Deactivated principal fails closed in both session_check_readonly and session_resolve
        await harness.execute(
            "UPDATE principals SET status = 'DISABLED' WHERE id = $1",
            user_id,
        )
        ro_disabled = await harness.fetch(
            "SELECT id FROM kb_auth.session_check_readonly($1)",
            token_sha,
        )
        res_disabled = await harness.fetch(
            "SELECT id FROM kb_auth.session_resolve($1)",
            token_sha,
        )
        assert ro_disabled == []
        assert res_disabled == []
