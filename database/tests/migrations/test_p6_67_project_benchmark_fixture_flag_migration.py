# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_67_project_benchmark_fixture_flag."""

from __future__ import annotations

import uuid

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_67_project_benchmark_fixture_flag_migration_lifecycle() -> None:
    """Verify p6_67 adds is_benchmark_fixture NOT NULL DEFAULT false and reverts cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_67_project_benchmark_fixture_flag")
        assert prev_rev == "p6_66_ephemeral_mcp_token_ttl_3600s"

        # 1. Upgrade to p6_67_project_benchmark_fixture_flag
        await harness.upgrade("p6_67_project_benchmark_fixture_flag")

        has_col = await harness.fetchval(
            "SELECT EXISTS ("
            "  SELECT 1 FROM information_schema.columns "
            "  WHERE table_schema = 'public' AND table_name = 'projects' "
            "    AND column_name = 'is_benchmark_fixture' AND is_nullable = 'NO'"
            ")"
        )
        assert has_col is True

        ws_id = uuid.uuid4()
        user_id = uuid.uuid4()
        proj_id = uuid.uuid4()
        await harness.execute(
            "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'P667 WS')",
            ws_id,
            f"p667-{ws_id.hex[:6]}",
        )
        await harness.execute(
            "INSERT INTO public.principals "
            "(id, workspace_id, principal_type, status, display_name) "
            "VALUES ($1, $2, 'USER', 'ACTIVE', 'P667 User')",
            user_id,
            ws_id,
        )
        proj_key = f"P6{proj_id.hex[:4].upper()}"
        await harness.execute(
            "INSERT INTO public.objects "
            "(id, workspace_id, object_type, project_id, canonical_key, "
            "display_title, created_by_id) "
            "VALUES ($1, $2, 'project'::public.object_kind, NULL, $3, 'P667 Proj', $4)",
            proj_id,
            ws_id,
            proj_key,
            user_id,
        )
        await harness.execute(
            "INSERT INTO public.projects (id, workspace_id, identifier, name) "
            "VALUES ($1, $2, $3, 'P667 Proj')",
            proj_id,
            ws_id,
            proj_key,
        )
        default_flag = await harness.fetchval(
            "SELECT is_benchmark_fixture FROM public.projects WHERE id = $1",
            proj_id,
        )
        assert default_flag is False

        # 2. Downgrade to previous revision removes column
        await harness.downgrade(prev_rev)
        col_after_down = await harness.fetchval(
            "SELECT EXISTS ("
            "  SELECT 1 FROM information_schema.columns "
            "  WHERE table_schema = 'public' AND table_name = 'projects' "
            "    AND column_name = 'is_benchmark_fixture'"
            ")"
        )
        assert col_after_down is False

        # 3. Re-upgrade back to head restores column with default false
        await harness.upgrade("p6_67_project_benchmark_fixture_flag")
        col_after_reup = await harness.fetchval(
            "SELECT EXISTS ("
            "  SELECT 1 FROM information_schema.columns "
            "  WHERE table_schema = 'public' AND table_name = 'projects' "
            "    AND column_name = 'is_benchmark_fixture'"
            ")"
        )
        assert col_after_reup is True
