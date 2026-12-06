# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_35_drop_workspace_settings_display_name (KAN-603)."""

from __future__ import annotations

import uuid

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_35_drop_workspace_settings_display_name_migration_lifecycle() -> None:
    """Verify p6_35 drops display_name, updates trigger, and downgrades cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_35_drop_workspace_settings_display_name")
        assert prev_rev == "p6_34_configurable_feature_toggles"

        # 1. Start at previous revision and seed a workspace with a >80-char name
        await harness.upgrade(prev_rev)
        long_name = "Enterprise Engineering Workspace " + ("X" * 90)
        assert len(long_name) > 80
        ws_before_id = uuid.uuid4()
        await harness.execute(
            "INSERT INTO workspaces (id, slug, name) VALUES ($1, $2, $3)",
            ws_before_id,
            "ws-before-p635",
            long_name,
        )

        # 2. Upgrade to p6_35_drop_workspace_settings_display_name
        await harness.upgrade("p6_35_drop_workspace_settings_display_name")

        cols = await harness.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'workspace_settings'"
        )
        col_names = {r["column_name"] for r in cols}
        assert "display_name" not in col_names

        chks = await harness.fetch(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'public.workspace_settings'::regclass AND contype = 'c'"
        )
        chk_names = {r["conname"] for r in chks}
        assert "workspace_settings_display_name_check" not in chk_names

        # Inserting a new workspace after upgrade succeeds via updated trigger
        ws_after_id = uuid.uuid4()
        after_name = "Post-Migration Long Workspace Name " + ("Y" * 90)
        await harness.execute(
            "INSERT INTO workspaces (id, slug, name) VALUES ($1, $2, $3)",
            ws_after_id,
            "ws-after-p635",
            after_name,
        )
        ws_settings_rows = await harness.fetch(
            "SELECT workspace_id, default_project_visibility "
            "FROM workspace_settings WHERE workspace_id = $1",
            ws_after_id,
        )
        assert len(ws_settings_rows) == 1
        assert ws_settings_rows[0]["default_project_visibility"] == "private"

        # 3. Downgrade to previous revision and verify backfill + constraint + trigger
        await harness.downgrade(prev_rev)

        cols_down = await harness.fetch(
            "SELECT column_name, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'workspace_settings' "
            "AND column_name = 'display_name'"
        )
        assert len(cols_down) == 1
        assert cols_down[0]["is_nullable"] == "NO"

        chks_down = await harness.fetch(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'public.workspace_settings'::regclass AND contype = 'c'"
        )
        assert "workspace_settings_display_name_check" in {r["conname"] for r in chks_down}

        backfilled = await harness.fetch(
            "SELECT display_name FROM workspace_settings WHERE workspace_id = $1",
            ws_after_id,
        )
        assert backfilled[0]["display_name"] == after_name[:80]

        # Inserting a workspace after downgrade populates display_name via restored trigger
        ws_downgraded_id = uuid.uuid4()
        await harness.execute(
            "INSERT INTO workspaces (id, slug, name) VALUES ($1, $2, $3)",
            ws_downgraded_id,
            "ws-down-p635",
            "Downgraded Workspace",
        )
        down_settings = await harness.fetch(
            "SELECT display_name FROM workspace_settings WHERE workspace_id = $1",
            ws_downgraded_id,
        )
        assert down_settings[0]["display_name"] == "Downgraded Workspace"

        # 4. Upgrade back to head cleanly
        await harness.upgrade("p6_35_drop_workspace_settings_display_name")
        cols_final = await harness.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'workspace_settings'"
        )
        assert "display_name" not in {r["column_name"] for r in cols_final}
