# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and CHECK constraint tests for p6_37_user_project_order (KAN-623)."""

from __future__ import annotations

import json
import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_37_user_project_order_migration_lifecycle() -> None:
    """Verify p6_37_user_project_order adds column, enforces CHECK bounds, and reverts cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_37_user_project_order")
        assert prev_rev == "p6_36_drop_workspace_settings_display_name"

        # 1. Upgrade to previous revision and seed a user preference row
        await harness.upgrade(prev_rev)

        ws_id = uuid.uuid4()
        uid = uuid.uuid4()
        await harness.execute(
            "INSERT INTO workspaces (id, slug, name) VALUES ($1, $2, 'Order WS')",
            ws_id,
            f"ws-{ws_id.hex[:10]}",
        )
        await harness.execute(
            "SELECT register_object('user'::object_kind, $1, NULL, $2, 'User', $3, $3)",
            ws_id,
            f"usr-{uid.hex[:10]}",
            uid,
        )
        await harness.execute(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES ($1, 'USER', $2, 'User', 'ACTIVE')",
            uid,
            ws_id,
        )
        await harness.execute(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES ($1, 'user', 'USER', $2, $3)",
            uid,
            ws_id,
            f"{uid.hex[:8]}@example.com",
        )
        await harness.execute(
            "INSERT INTO public.user_preferences (principal_id, workspace_id) VALUES ($1, $2)",
            uid,
            ws_id,
        )

        # 2. Upgrade to p6_37_user_project_order
        await harness.upgrade("p6_37_user_project_order")

        # Default value is empty JSON array
        raw_default = str(
            await harness.fetchval(
                "SELECT project_order_json::text FROM public.user_preferences "
                "WHERE principal_id = $1",
                uid,
            )
        )
        assert json.loads(raw_default) == []

        # Valid JSON array up to 500 items succeeds
        valid_keys = [f"P{i:03d}" for i in range(500)]
        await harness.execute(
            "UPDATE public.user_preferences SET project_order_json = $1::jsonb "
            "WHERE principal_id = $2",
            json.dumps(valid_keys),
            uid,
        )
        stored = json.loads(
            str(
                await harness.fetchval(
                    "SELECT project_order_json::text FROM public.user_preferences "
                    "WHERE principal_id = $1",
                    uid,
                )
            )
        )
        assert len(stored) == 500
        assert stored[0] == "P000"

        # Non-array JSONB violates CHECK constraint
        with pytest.raises(asyncpg.CheckViolationError):
            await harness.execute(
                "UPDATE public.user_preferences SET project_order_json = '{}'::jsonb "
                "WHERE principal_id = $1",
                uid,
            )

        # Array with 501 items violates CHECK constraint
        too_many = [f"P{i:03d}" for i in range(501)]
        with pytest.raises(asyncpg.CheckViolationError):
            await harness.execute(
                "UPDATE public.user_preferences SET project_order_json = $1::jsonb "
                "WHERE principal_id = $2",
                json.dumps(too_many),
                uid,
            )

        # 3. Downgrade to previous revision removes column cleanly
        await harness.downgrade(prev_rev)
        col_exists = await harness.fetchval(
            "SELECT EXISTS ("
            "  SELECT 1 FROM information_schema.columns "
            "  WHERE table_schema = 'public' "
            "    AND table_name = 'user_preferences' "
            "    AND column_name = 'project_order_json'"
            ")"
        )
        assert col_exists is False

        # 4. Upgrade back to head
        await harness.upgrade("p6_37_user_project_order")
        col_exists_after = await harness.fetchval(
            "SELECT EXISTS ("
            "  SELECT 1 FROM information_schema.columns "
            "  WHERE table_schema = 'public' "
            "    AND table_name = 'user_preferences' "
            "    AND column_name = 'project_order_json'"
            ")"
        )
        assert col_exists_after is True
