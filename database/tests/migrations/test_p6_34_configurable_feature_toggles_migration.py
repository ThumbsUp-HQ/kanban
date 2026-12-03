# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and RLS parity tests for p6_34_configurable_feature_toggles."""

from __future__ import annotations

import json
import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness

EXPECTED_ALL_TRUE_FEATURES = {
    "drafts": True,
    "workspace_stickies": True,
    "workspace_wiki": True,
    "board": True,
    "table": True,
    "calendar": True,
    "timeline": True,
    "cycles": True,
    "modules": True,
    "project_stickies": True,
    "project_docs": True,
    "analytics": True,
    "saved_views": True,
}


async def _query_as_kanban_app(
    harness: MigrationHarness,
    ws_id: uuid.UUID,
    uid: uuid.UUID,
    sql: str,
    *args: object,
) -> object:
    conn = await asyncpg.connect(
        user=harness.user,
        database=harness.db_name,
        host=harness.socket_dir,
    )
    try:
        async with conn.transaction():
            await conn.execute("SET LOCAL SESSION AUTHORIZATION kanban_app")
            await conn.execute("SELECT set_config('app.workspace_id', $1, true)", str(ws_id))
            await conn.execute("SELECT set_config('app.principal_id', $1, true)", str(uid))
            return await conn.fetchval(sql, *args)
    finally:
        await conn.close()


@pytest.mark.migration
async def test_p6_34_configurable_feature_toggles_migration_lifecycle() -> None:  # noqa: PLR0915
    """Verify p6_34 upgrade backfills modules_enabled=false, enforces RLS, and downgrades."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_34_configurable_feature_toggles")
        assert prev_rev == "p6_33_webauthn_discoverable_login"

        # 1. Upgrade to p6_33 and seed workspace + 2 projects (one modules_enabled=false, one true)
        await harness.upgrade(prev_rev)

        ws_id = uuid.uuid4()
        uid = uuid.uuid4()
        p_off_id = uuid.uuid4()
        p_on_id = uuid.uuid4()
        mod_id = uuid.uuid4()
        iss_id = uuid.uuid4()

        await harness.execute(
            "INSERT INTO workspaces (id, slug, name) VALUES ($1, $2, 'Feature WS')",
            ws_id,
            f"ws-{ws_id.hex[:10]}",
        )
        await harness.execute(
            "SELECT register_object('user'::object_kind, $1, NULL, $2, 'Admin', $3, $3)",
            ws_id,
            f"usr-{uid.hex[:10]}",
            uid,
        )
        await harness.execute(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES ($1, 'USER', $2, 'Admin', 'ACTIVE')",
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
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) "
            "VALUES ($1, $2, 'WORKSPACE_ADMIN'::rbac_role, 'workspace')",
            ws_id,
            uid,
        )

        # Project with modules_enabled = false prior to migration
        await harness.execute(
            "SELECT register_object('project'::object_kind, $1, NULL, 'POFF', 'Proj Off', $2, $3)",
            ws_id,
            uid,
            p_off_id,
        )
        await harness.execute(
            "INSERT INTO projects (id, workspace_id, identifier, name, modules_enabled) "
            "VALUES ($1, $2, 'POFF', 'Proj Off', false)",
            p_off_id,
            ws_id,
        )

        # Project with modules_enabled = true prior to migration + 1 module + 1 issue_module
        await harness.execute(
            "SELECT register_object('project'::object_kind, $1, NULL, 'PON', 'Proj On', $2, $3)",
            ws_id,
            uid,
            p_on_id,
        )
        await harness.execute(
            "INSERT INTO projects (id, workspace_id, identifier, name, modules_enabled) "
            "VALUES ($1, $2, 'PON', 'Proj On', true)",
            p_on_id,
            ws_id,
        )
        await harness.execute(
            "SELECT register_object('module'::object_kind, $1, $2, 'pon-mod-1', 'Mod 1', $3, $4)",
            ws_id,
            p_on_id,
            uid,
            mod_id,
        )
        await harness.execute(
            "INSERT INTO modules (id, workspace_id, project_id, name) VALUES ($1, $2, $3, 'Mod 1')",
            mod_id,
            ws_id,
            p_on_id,
        )
        seq_id = await harness.fetchval("SELECT allocate_issue_sequence($1)", p_on_id)
        state_id = await harness.fetchval(
            "SELECT id FROM workflow_states WHERE project_id = $1 AND is_default = true LIMIT 1",
            p_on_id,
        )
        prio_id = await harness.fetchval(
            "SELECT id FROM project_priorities WHERE project_id = $1 AND is_default = true LIMIT 1",
            p_on_id,
        )
        await harness.execute(
            "SELECT register_object('issue'::object_kind, $1, $2, $3, 'Iss 1', $4, $5)",
            ws_id,
            p_on_id,
            f"PON-{seq_id}",
            uid,
            iss_id,
        )
        await harness.execute(
            "INSERT INTO issues (id, workspace_id, project_id, sequence_id, summary, "
            "description_markdown, state_id, priority_id, created_by_id, "
            "original_created_by_id, board_rank) "
            "VALUES ($1, $2, $3, $4, 'Iss 1', '', $5, $6, $7, $7, '0|hzzzzz:')",
            iss_id,
            ws_id,
            p_on_id,
            seq_id,
            state_id,
            prio_id,
            uid,
        )
        await harness.execute(
            "INSERT INTO issue_modules (issue_id, module_id, workspace_id) VALUES ($1, $2, $3)",
            iss_id,
            mod_id,
            ws_id,
        )
        await harness.execute("SELECT rebuild_effective_access_for_workspace($1)", ws_id)

        # 2. Upgrade to p6_34_configurable_feature_toggles
        await harness.upgrade("p6_34_configurable_feature_toggles")

        # Verify workspace_settings.features_json has all 13 keys = true
        raw_features = str(
            await harness.fetchval(
                "SELECT features_json::text FROM workspace_settings WHERE workspace_id = $1",
                ws_id,
            )
        )
        assert json.loads(raw_features) == EXPECTED_ALL_TRUE_FEATURES

        # Verify POFF migrated to feature_overrides_json = {"modules": false}, PON stays {}
        poff_overrides = json.loads(
            str(
                await harness.fetchval(
                    "SELECT feature_overrides_json::text FROM projects WHERE id = $1",
                    p_off_id,
                )
            )
        )
        pon_overrides = json.loads(
            str(
                await harness.fetchval(
                    "SELECT feature_overrides_json::text FROM projects WHERE id = $1",
                    p_on_id,
                )
            )
        )
        assert poff_overrides == {"modules": False}
        assert pon_overrides == {}
        assert await harness.fetchval("SELECT app_project_modules_enabled($1)", p_off_id) is False
        assert await harness.fetchval("SELECT app_project_modules_enabled($1)", p_on_id) is True

        # Verify workspace-level disable propagates to PON (inheriting) unless overridden
        await harness.execute(
            "UPDATE workspace_settings "
            "SET features_json = jsonb_set(features_json, '{modules}', 'false'::jsonb) "
            "WHERE workspace_id = $1",
            ws_id,
        )
        assert await harness.fetchval("SELECT app_project_modules_enabled($1)", p_on_id) is False
        assert (
            await harness.fetchval("SELECT modules_enabled FROM projects WHERE id = $1", p_on_id)
            is False
        )

        # Verify RLS under kanban_app hides modules and issue_modules when disabled
        assert (
            await _query_as_kanban_app(
                harness, ws_id, uid, "SELECT count(*) FROM modules WHERE project_id = $1", p_on_id
            )
            == 0
        )
        assert (
            await _query_as_kanban_app(
                harness,
                ws_id,
                uid,
                "SELECT count(*) FROM issue_modules WHERE issue_id = $1",
                iss_id,
            )
            == 0
        )

        # Override PON to {"modules": true} while workspace stays false -> restored!
        await harness.execute(
            "UPDATE projects "
            "SET feature_overrides_json = '{\"modules\": true}'::jsonb WHERE id = $1",
            p_on_id,
        )
        assert await harness.fetchval("SELECT app_project_modules_enabled($1)", p_on_id) is True

        assert (
            await _query_as_kanban_app(
                harness, ws_id, uid, "SELECT count(*) FROM modules WHERE project_id = $1", p_on_id
            )
            == 1
        )
        assert (
            await _query_as_kanban_app(
                harness,
                ws_id,
                uid,
                "SELECT count(*) FROM issue_modules WHERE issue_id = $1",
                iss_id,
            )
            == 1
        )

        # Verify kb_auth_list_user_workspaces returns features_json
        ws_rows = await harness.fetch("SELECT * FROM kb_auth_list_user_workspaces($1)", uid)
        assert any(r["id"] == ws_id and r["features_json"] is not None for r in ws_rows)

        # 3. Downgrade to previous revision and upgrade back to head
        await harness.downgrade(prev_rev)
        await harness.upgrade("p6_34_configurable_feature_toggles")
