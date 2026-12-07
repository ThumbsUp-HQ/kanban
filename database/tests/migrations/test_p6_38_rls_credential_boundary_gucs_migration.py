# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and security gate tests for p6_38_rls_credential_boundary_gucs (KAN-654)."""

from __future__ import annotations

import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


async def _probe_as_kanban_app(
    harness: MigrationHarness,
    ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID],
    *,
    ephemeral_project_id: uuid.UUID | None = None,
    credential_projects: uuid.UUID | None = None,
) -> tuple[bool, bool]:
    """Run app_principal_has_role and app_has_object_capability as kanban_app in one conn."""
    principal_id, workspace_id, doc_id = ids
    conn = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    try:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true), "
                "set_config('app.workspace_id', $2, true), "
                "set_config('app.ephemeral_project_id', $3, true), "
                "set_config('app.credential_projects', $4, true)",
                str(principal_id),
                str(workspace_id),
                str(ephemeral_project_id) if ephemeral_project_id is not None else "",
                str(credential_projects) if credential_projects is not None else "",
            )
            has_role = bool(
                await conn.fetchval("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            )
            has_cap = bool(await conn.fetchval("SELECT app_has_object_capability($1, 1)", doc_id))
            return has_role, has_cap
    finally:
        await conn.close()


@pytest.mark.migration
async def test_p6_38_rls_credential_boundary_gucs_migration_lifecycle() -> None:
    """Verify p6_38 upgrade closes SEC-DBRLS-001 bypasses and downgrade reverts cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_38_rls_credential_boundary_gucs")
        assert prev_rev == "p6_37_user_project_order"

        # 1. Upgrade to p6_37 and seed a workspace, SERVER_ADMIN, project, and workspace doc
        await harness.upgrade(prev_rev)

        ws_id = uuid.uuid4()
        admin_id = uuid.uuid4()
        proj_id = uuid.uuid4()
        ws_doc_id = uuid.uuid4()

        await harness.execute(
            "INSERT INTO workspaces (id, slug, name) VALUES ($1, $2, 'Mig Test WS')",
            ws_id,
            f"ws-{ws_id.hex[:10]}",
        )
        await harness.execute(
            "SELECT register_object('user'::object_kind, $1, NULL, $2, 'Admin', $3, $3)",
            ws_id,
            f"usr-{admin_id.hex[:10]}",
            admin_id,
        )
        await harness.execute(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES ($1, 'USER', $2, 'Admin', 'ACTIVE')",
            admin_id,
            ws_id,
        )
        await harness.execute(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES ($1, 'user', 'USER', $2, $3)",
            admin_id,
            ws_id,
            f"{admin_id.hex[:8]}@example.com",
        )
        await harness.execute(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES ($1, $2, 'SERVER_ADMIN', 'server', NULL)",
            ws_id,
            admin_id,
        )
        await harness.execute(
            "SELECT register_object('project'::object_kind, $1, NULL, 'MIGP', 'Mig Proj', $2, $3)",
            ws_id,
            admin_id,
            proj_id,
        )
        await harness.execute(
            "INSERT INTO projects (id, workspace_id, identifier, name) "
            "VALUES ($1, $2, 'MIGP', 'Mig Proj')",
            proj_id,
            ws_id,
        )
        await harness.execute(
            "SELECT register_object('doc'::object_kind, $1, NULL, $2, 'WS Doc', $3, $4)",
            ws_id,
            f"doc-{ws_doc_id.hex[:10]}",
            admin_id,
            ws_doc_id,
        )
        await harness.execute(
            "INSERT INTO docs (id, workspace_id, project_id, title, body_markdown, hierarchy_path) "
            "VALUES ($1, $2, NULL, 'WS Doc', 'secret', $3::ltree)",
            ws_doc_id,
            ws_id,
            ws_doc_id.hex,
        )
        await harness.execute(
            "INSERT INTO resource_acl_entries "
            "(workspace_id, object_id, principal_id, effect, capability_mask) "
            "VALUES ($1, $2, $3, 'ALLOW', 255)",
            ws_id,
            ws_doc_id,
            admin_id,
        )
        await harness.execute("SELECT rebuild_effective_access_for_workspace($1)", ws_id)

        # 2. Upgrade to p6_38_rls_credential_boundary_gucs
        await harness.upgrade("p6_38_rls_credential_boundary_gucs")

        probe_ids = (admin_id, ws_id, ws_doc_id)

        role_eph, _ = await _probe_as_kanban_app(
            harness,
            probe_ids,
            ephemeral_project_id=proj_id,
        )
        assert role_eph is False

        role_proj, cap_proj = await _probe_as_kanban_app(
            harness,
            probe_ids,
            credential_projects=proj_id,
        )
        assert role_proj is False
        assert cap_proj is False

        # 3. Downgrade back to p6_37_user_project_order -> legacy bypasses return
        await harness.downgrade(prev_rev)

        role_eph_down, _ = await _probe_as_kanban_app(
            harness,
            probe_ids,
            ephemeral_project_id=proj_id,
        )
        assert role_eph_down is True

        role_proj_down, cap_proj_down = await _probe_as_kanban_app(
            harness,
            probe_ids,
            credential_projects=proj_id,
        )
        assert role_proj_down is True
        assert cap_proj_down is True

        # 4. Upgrade back to head p6_38_rls_credential_boundary_gucs -> hardened again
        await harness.upgrade("p6_38_rls_credential_boundary_gucs")

        role_eph_up, _ = await _probe_as_kanban_app(
            harness,
            probe_ids,
            ephemeral_project_id=proj_id,
        )
        assert role_eph_up is False

        role_proj_up, cap_proj_up = await _probe_as_kanban_app(
            harness,
            probe_ids,
            credential_projects=proj_id,
        )
        assert role_proj_up is False
        assert cap_proj_up is False
