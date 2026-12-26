# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_66_ephemeral_mcp_token_ttl_3600s."""

from __future__ import annotations

import hashlib
import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_66_ephemeral_mcp_token_ttl_3600s_migration_lifecycle() -> None:
    """Verify p6_66 upgrade allows 3600s, downgrade clamps >120s rows, and re-upgrade restores."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_66_ephemeral_mcp_token_ttl_3600s")
        assert prev_rev == "p6_64_harden_manifest_role_bindings_rpc"

        # 1. Upgrade to p6_66
        await harness.upgrade("p6_66_ephemeral_mcp_token_ttl_3600s")

        ws_id = uuid.uuid4()
        user_id = uuid.uuid4()
        agent_id = uuid.uuid4()
        proj_id = uuid.uuid4()
        exec_id = uuid.uuid4()
        token_id = uuid.uuid4()

        await harness.execute(
            "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'P666 WS')",
            ws_id,
            f"p666-{ws_id.hex[:6]}",
        )
        await harness.execute(
            "INSERT INTO public.principals "
            "(id, workspace_id, principal_type, status, display_name) "
            "VALUES "
            "($1, $3, 'USER', 'ACTIVE', 'P666 User'), "
            "($2, $3, 'AGENT', 'ACTIVE', 'P666 Agent')",
            user_id,
            agent_id,
            ws_id,
        )
        proj_key = f"P6{proj_id.hex[:4].upper()}"
        await harness.execute(
            "INSERT INTO public.objects "
            "(id, workspace_id, object_type, project_id, canonical_key, "
            "display_title, created_by_id) "
            "VALUES ($1, $2, 'project'::public.object_kind, NULL, $3, 'P666 Proj', $4)",
            proj_id,
            ws_id,
            proj_key,
            user_id,
        )
        await harness.execute(
            "INSERT INTO public.projects (id, workspace_id, identifier, name) "
            "VALUES ($1, $2, $3, 'P666 Proj')",
            proj_id,
            ws_id,
            proj_key,
        )

        # Insert 3600s token row and verify 3601s is rejected
        await harness.execute(
            "INSERT INTO public.mcp_ephemeral_tokens ("
            "  id, workspace_id, execution_id, invoking_principal_id, agent_principal_id, "
            "  project_id, token_sha256, allowed_tools, max_calls, expires_at"
            ") VALUES ("
            "  $1, $2, $3, $4, $5, $6, $7, ARRAY['read_ticket']::text[], 10, "
            "  clock_timestamp() + interval '3600 seconds'"
            ")",
            token_id,
            ws_id,
            exec_id,
            user_id,
            agent_id,
            proj_id,
            hashlib.sha256(b"p666-valid-3600s").digest(),
        )
        with pytest.raises(asyncpg.CheckViolationError):
            await harness.execute(
                "INSERT INTO public.mcp_ephemeral_tokens ("
                "  workspace_id, execution_id, invoking_principal_id, agent_principal_id, "
                "  project_id, token_sha256, allowed_tools, max_calls, expires_at"
                ") VALUES ("
                "  $1, $2, $3, $4, $5, $6, ARRAY['read_ticket']::text[], 10, "
                "  clock_timestamp() + interval '3601 seconds'"
                ")",
                ws_id,
                exec_id,
                user_id,
                agent_id,
                proj_id,
                hashlib.sha256(b"p666-invalid-3601s").digest(),
            )

        # 2. Downgrade clamps the 3600s row to 120s and restores 120s constraint
        await harness.downgrade(prev_rev)
        clamped_ok = await harness.fetchval(
            "SELECT expires_at <= created_at + interval '120 seconds' "
            "FROM public.mcp_ephemeral_tokens WHERE id = $1",
            token_id,
        )
        assert clamped_ok is True

        with pytest.raises(asyncpg.CheckViolationError):
            await harness.execute(
                "INSERT INTO public.mcp_ephemeral_tokens ("
                "  workspace_id, execution_id, invoking_principal_id, agent_principal_id, "
                "  project_id, token_sha256, allowed_tools, max_calls, expires_at"
                ") VALUES ("
                "  $1, $2, $3, $4, $5, $6, ARRAY['read_ticket']::text[], 10, "
                "  clock_timestamp() + interval '125 seconds'"
                ")",
                ws_id,
                exec_id,
                user_id,
                agent_id,
                proj_id,
                hashlib.sha256(b"p666-invalid-125s-down").digest(),
            )

        # 3. Re-upgrade back to p6_66 restores 3600s ceiling
        await harness.upgrade("p6_66_ephemeral_mcp_token_ttl_3600s")
        await harness.execute(
            "INSERT INTO public.mcp_ephemeral_tokens ("
            "  workspace_id, execution_id, invoking_principal_id, agent_principal_id, "
            "  project_id, token_sha256, allowed_tools, max_calls, expires_at"
            ") VALUES ("
            "  $1, $2, $3, $4, $5, $6, ARRAY['read_ticket']::text[], 10, "
            "  clock_timestamp() + interval '3600 seconds'"
            ")",
            ws_id,
            exec_id,
            user_id,
            agent_id,
            proj_id,
            hashlib.sha256(b"p666-valid-3600s-reup").digest(),
        )
