# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle, CHECK constraint, and FORCE RLS tests for p6_29 (KAN-577)."""

from __future__ import annotations

import hashlib
import json

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_29_editable_custom_fields_migration_lifecycle() -> None:  # noqa: PLR0915
    """Verify p6_29 upgrade, CHECK invariants, FORCE RLS, and reversible downgrade."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_29_editable_custom_fields")
        assert prev_rev == "p6_28_dedupe_list_user_workspaces"

        # 1. Upgrade to p6_29_editable_custom_fields
        await harness.upgrade("p6_29_editable_custom_fields")

        # Verify issue_custom_field_values exists with ENABLE + FORCE RLS
        rls_rows = await harness.fetch(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relname = 'issue_custom_field_values'"
        )
        assert len(rls_rows) == 1
        assert rls_rows[0]["relrowsecurity"] is True
        assert rls_rows[0]["relforcerowsecurity"] is True

        # Seed workspace, admin, viewer, project, and issue via setup routines
        await harness.execute("TRUNCATE workspaces CASCADE")
        token_hmac = hashlib.sha256(b"p6-29-claim").digest()
        manifest_sha = hashlib.sha256(b"p6-29-manifest").digest()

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

            ws2 = await conn.fetchrow(
                "SELECT * FROM kb_auth_create_workspace("
                "'Other WS', 'other-ws', $1, 'letters', NULL)",
                admin_id,
            )
            assert ws2 is not None
        finally:
            await conn.close()

        # Provision project + issue + second project under superuser/migrator harness
        proj_id = await harness.fetchval(
            "SELECT register_object('project'::object_kind, $1, NULL, 'PROJ', 'Proj', $2)",
            ws_id,
            admin_id,
        )
        await harness.execute(
            "INSERT INTO projects (id, object_type, workspace_id, identifier, name) "
            "VALUES ($1, 'project', $2, 'PROJ', 'Proj')",
            proj_id,
            ws_id,
        )
        proj2_id = await harness.fetchval(
            "SELECT register_object('project'::object_kind, $1, NULL, 'PRJ2', 'Proj 2', $2)",
            ws_id,
            admin_id,
        )
        await harness.execute(
            "INSERT INTO projects (id, object_type, workspace_id, identifier, name) "
            "VALUES ($1, 'project', $2, 'PRJ2', 'Proj 2')",
            proj2_id,
            ws_id,
        )

        state_id = await harness.fetchval(
            "SELECT id FROM workflow_states WHERE project_id = $1 AND is_default = true LIMIT 1",
            proj_id,
        )
        prio_id = await harness.fetchval(
            "SELECT id FROM project_priorities WHERE project_id = $1 AND is_default = true LIMIT 1",
            proj_id,
        )
        seq_id = await harness.fetchval("SELECT allocate_issue_sequence($1)", proj_id)
        issue_id = await harness.fetchval(
            "SELECT register_object('issue'::object_kind, $1, $2, $3, 'Issue 1', $4)",
            ws_id,
            proj_id,
            f"PROJ-{seq_id}",
            admin_id,
        )
        await harness.execute(
            "INSERT INTO issues ("
            "  id, object_type, workspace_id, project_id, sequence_id, summary, "
            "  description_markdown, state_id, priority_id, created_by_id, "
            "  original_created_by_id, ancestry_path, board_rank"
            ") VALUES ("
            "$1, 'issue', $2, $3, $4, 'Issue 1', '', $5, $6, $7, $7, '1'::ltree, '0|hzzzzz:')",
            issue_id,
            ws_id,
            proj_id,
            seq_id,
            state_id,
            prio_id,
            admin_id,
        )

        # Grant ERA VIEW+EDIT (5) to admin on project and issue
        await harness.execute(
            "INSERT INTO effective_resource_access "
            "(object_id, principal_id, workspace_id, allow_mask, deny_mask) "
            "VALUES ($1, $2, $3, 127, 0), ($4, $2, $3, 127, 0) "
            "ON CONFLICT (object_id, principal_id) DO UPDATE SET allow_mask = 127",
            proj_id,
            admin_id,
            ws_id,
            issue_id,
        )

        # Provision a VIEWER-only user (allow_mask = 1 on issue)
        viewer_id = await harness.fetchval("SELECT uuidv7()")
        await harness.execute(
            "INSERT INTO objects "
            "(id, object_type, workspace_id, canonical_key, display_title, created_by_id) "
            "VALUES ($1, 'user', $2, 'viewer', 'Viewer', $3)",
            viewer_id,
            ws_id,
            admin_id,
        )
        await harness.execute(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name) "
            "VALUES ($1, 'USER', $2, 'Viewer')",
            viewer_id,
            ws_id,
        )
        await harness.execute(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES ($1, 'user', 'USER', $2, 'viewer@example.com')",
            viewer_id,
            ws_id,
        )
        await harness.execute(
            "INSERT INTO effective_resource_access "
            "(object_id, principal_id, workspace_id, allow_mask, deny_mask) "
            "VALUES ($1, $2, $3, 1, 0), ($4, $2, $3, 1, 0)",
            proj_id,
            viewer_id,
            ws_id,
            issue_id,
        )

        # CHECK constraint: editable field with non-null tier must fail
        with pytest.raises(asyncpg.CheckViolationError):
            await harness.execute(
                "INSERT INTO custom_field_definitions ("
                "  workspace_id, project_id, slug, name, field_kind, tier, output_format, "
                "  manifest_sha256, created_by_id"
                ") VALUES ($1, $2, 'bad-ed', 'Bad Ed', 'editable', 'wasm', 'text', $3, $4)",
                ws_id,
                proj_id,
                manifest_sha,
                admin_id,
            )

        # CHECK constraint: scripted field with null script_source must fail
        with pytest.raises(asyncpg.CheckViolationError):
            await harness.execute(
                "INSERT INTO custom_field_definitions ("
                "  workspace_id, project_id, slug, name, field_kind, tier, output_format, "
                "  script_source, manifest_sha256, created_by_id"
                ") VALUES ($1, $2, 'bad-sc', 'Bad Sc', 'scripted', 'wasm', 'text', NULL, $3, $4)",
                ws_id,
                proj_id,
                manifest_sha,
                admin_id,
            )

        # Valid editable & scripted fields
        ed_field_id = await harness.fetchval(
            "INSERT INTO custom_field_definitions ("
            "  workspace_id, project_id, slug, name, field_kind, tier, output_format, "
            "  script_source, manifest_sha256, is_required, show_in_create_modal, created_by_id"
            ") VALUES ("
            "$1, $2, 'website-url', 'Website URL', 'editable', NULL, 'url', "
            "NULL, $3, true, true, $4"
            ") RETURNING id",
            ws_id,
            proj_id,
            manifest_sha,
            admin_id,
        )
        sc_field_id = await harness.fetchval(
            "INSERT INTO custom_field_definitions ("
            "  workspace_id, project_id, slug, name, field_kind, tier, output_format, "
            "  script_source, manifest_sha256, created_by_id"
            ") VALUES ("
            "$1, $2, 'calc-score', 'Calc Score', 'scripted', 'wasm', 'number', 'scalar: 1', $3, $4"
            ") RETURNING id",
            ws_id,
            proj_id,
            manifest_sha,
            admin_id,
        )
        other_proj_field_id = await harness.fetchval(
            "INSERT INTO custom_field_definitions ("
            "  workspace_id, project_id, slug, name, field_kind, tier, output_format, "
            "  script_source, manifest_sha256, created_by_id"
            ") VALUES ($1, $2, 'other-url', 'Other URL', 'editable', NULL, 'url', NULL, $3, $4) "
            "RETURNING id",
            ws_id,
            proj2_id,
            manifest_sha,
            admin_id,
        )

        # Reject inserting value for scripted field
        with pytest.raises(asyncpg.CheckViolationError):
            await harness.execute(
                "INSERT INTO issue_custom_field_values ("
                "  workspace_id, project_id, issue_id, field_id, value_json, updated_by_id"
                ") VALUES ($1, $2, $3, $4, $5::jsonb, $6)",
                ws_id,
                proj_id,
                issue_id,
                sc_field_id,
                json.dumps(42),
                admin_id,
            )

        # Reject cross-project field_id mismatch
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await harness.execute(
                "INSERT INTO issue_custom_field_values ("
                "  workspace_id, project_id, issue_id, field_id, value_json, updated_by_id"
                ") VALUES ($1, $2, $3, $4, $5::jsonb, $6)",
                ws_id,
                proj_id,
                issue_id,
                other_proj_field_id,
                json.dumps("https://example.com"),
                admin_id,
            )

        # Test RLS under kanban_app role: admin (EDIT=4) can insert/select,
        # viewer (VIEW=1) can select but NOT insert/update
        app_conn = await asyncpg.connect(
            user=harness.user, database=harness.db_name, host=harness.socket_dir
        )
        try:
            await app_conn.execute("SET SESSION AUTHORIZATION kanban_app")
            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT set_config('app.workspace_id', $1, true)", str(ws_id)
                )
                await app_conn.execute(
                    "SELECT set_config('app.principal_id', $1, true)", str(admin_id)
                )
                await app_conn.execute("SELECT set_config('app.token_scopes', 'session', true)")
                await app_conn.execute("SELECT set_config('app.aal_level', '2', true)")
                await app_conn.execute(
                    "INSERT INTO issue_custom_field_values ("
                    "  workspace_id, project_id, issue_id, field_id, value_json, updated_by_id"
                    ") VALUES ($1, $2, $3, $4, $5::jsonb, $6)",
                    ws_id,
                    proj_id,
                    issue_id,
                    ed_field_id,
                    json.dumps("https://example.com"),
                    admin_id,
                )

            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT set_config('app.workspace_id', $1, true)", str(ws_id)
                )
                await app_conn.execute(
                    "SELECT set_config('app.principal_id', $1, true)", str(viewer_id)
                )
                await app_conn.execute("SELECT set_config('app.token_scopes', 'session', true)")
                visible_val = await app_conn.fetchval(
                    "SELECT value_json FROM issue_custom_field_values WHERE issue_id = $1",
                    issue_id,
                )
                assert json.loads(visible_val) == "https://example.com"

                # Viewer lacks EDIT (4) -> UPDATE affects 0 rows
                upd_res = await app_conn.execute(
                    "UPDATE issue_custom_field_values "
                    "SET value_json = '\"https://evil.test\"'::jsonb "
                    "WHERE issue_id = $1",
                    issue_id,
                )
                assert upd_res == "UPDATE 0"
        finally:
            await app_conn.close()

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        gone = await harness.fetch(
            "SELECT 1 FROM pg_tables "
            "WHERE schemaname = 'public' AND tablename = 'issue_custom_field_values'"
        )
        assert len(gone) == 0

        # 3. Re-upgrade back to head
        await harness.upgrade("p6_29_editable_custom_fields")
