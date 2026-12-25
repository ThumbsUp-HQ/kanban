# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and per-scope guest isolation tests for p6_64."""

from __future__ import annotations

import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


async def _seed_p6_64_fixture(harness: MigrationHarness) -> dict[str, uuid.UUID]:
    """Seed one workspace, two projects, Doc B, ws member, mixed guest, and custom-label guest."""
    ws_id = uuid.uuid4()
    ws_member_id = uuid.uuid4()
    member_a_id = uuid.uuid4()
    member_b_id = uuid.uuid4()
    guest_id = uuid.uuid4()
    label_guest_id = uuid.uuid4()
    proj_a_id = uuid.uuid4()
    proj_b_id = uuid.uuid4()
    doc_b_id = uuid.uuid4()
    custom_role_id = uuid.uuid4()

    await harness.execute(
        "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'P664 WS')",
        ws_id,
        f"p664-{ws_id.hex[:6]}",
    )
    await harness.execute(
        "INSERT INTO public.principals (id, workspace_id, principal_type, status, display_name) "
        "VALUES "
        "($1, $6, 'USER', 'ACTIVE', 'WS Member'), "
        "($2, $6, 'USER', 'ACTIVE', 'Member A'), "
        "($3, $6, 'USER', 'ACTIVE', 'Member B'), "
        "($4, $6, 'USER', 'ACTIVE', 'Mixed Guest'), "
        "($5, $6, 'USER', 'ACTIVE', 'Label Guest')",
        ws_member_id,
        member_a_id,
        member_b_id,
        guest_id,
        label_guest_id,
        ws_id,
    )
    key_a = f"PA{proj_a_id.hex[:4].upper()}"
    key_b = f"PB{proj_b_id.hex[:4].upper()}"
    await harness.execute(
        "INSERT INTO public.objects "
        "(id, workspace_id, object_type, project_id, canonical_key, display_title, created_by_id) "
        "VALUES "
        "($1, $3, 'project'::public.object_kind, NULL, $4, 'Proj A', $6), "
        "($2, $3, 'project'::public.object_kind, NULL, $5, 'Proj B', $6)",
        proj_a_id,
        proj_b_id,
        ws_id,
        key_a,
        key_b,
        ws_member_id,
    )
    await harness.execute(
        "INSERT INTO public.projects (id, workspace_id, identifier, name) VALUES "
        "($1, $3, $4, 'Proj A'), "
        "($2, $3, $5, 'Proj B')",
        proj_a_id,
        proj_b_id,
        ws_id,
        key_a,
        key_b,
    )
    await harness.execute(
        "INSERT INTO public.objects "
        "(id, workspace_id, object_type, project_id, canonical_key, display_title, created_by_id) "
        "VALUES ($1, $2, 'doc'::public.object_kind, $3, $4, 'Doc B', $5)",
        doc_b_id,
        ws_id,
        proj_b_id,
        f"docs/doc-{doc_b_id.hex[:6]}",
        ws_member_id,
    )
    await harness.execute(
        "INSERT INTO public.docs "
        "(id, workspace_id, project_id, title, body_markdown, hierarchy_path) "
        "VALUES ($1, $2, $3, 'Doc B', 'body', $4)",
        doc_b_id,
        ws_id,
        proj_b_id,
        f"doc_{doc_b_id.hex[:6]}",
    )
    await harness.execute(
        "INSERT INTO public.role_bindings "
        "(workspace_id, principal_id, role, scope_type, project_id) VALUES "
        "($1, $2, 'WORKSPACE_MEMBER', 'workspace', NULL), "
        "($1, $3, 'MEMBER', 'project', $7), "
        "($1, $4, 'MEMBER', 'project', $8), "
        "($1, $5, 'WORKSPACE_GUEST', 'workspace', NULL), "
        "($1, $5, 'VIEWER', 'project', $7), "
        "($1, $6, 'WORKSPACE_GUEST', 'workspace', NULL)",
        ws_id,
        ws_member_id,
        member_a_id,
        member_b_id,
        guest_id,
        label_guest_id,
        proj_a_id,
        proj_b_id,
    )
    conn = await asyncpg.connect(
        user=harness.user,
        database=harness.db_name,
        host=harness.socket_dir,
    )
    try:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_migrator")
            await conn.execute(
                "INSERT INTO public.rbac_roles "
                "(id, workspace_id, slug, name, color_hex, system_role, "
                "scope_tier, base_capability_mask) "
                "VALUES ($1, $2, 'custom-tag', 'Custom Tag', '#112233', NULL, 'workspace', 1)",
                custom_role_id,
                ws_id,
            )
            await conn.execute(
                "INSERT INTO public.principal_role_labels "
                "(workspace_id, principal_id, role_id, project_id) "
                "VALUES ($1, $2, $3, NULL), ($1, $2, $3, $4)",
                ws_id,
                label_guest_id,
                custom_role_id,
                proj_b_id,
            )
    finally:
        await conn.close()
    await harness.execute(
        "INSERT INTO public.resource_acl_entries "
        "(workspace_id, object_id, principal_id, effect, capability_mask) VALUES "
        "($1, $2, $3, 'ALLOW', 1), "
        "($1, $2, $4, 'ALLOW', 1)",
        ws_id,
        doc_b_id,
        guest_id,
        label_guest_id,
    )
    await harness.execute("SELECT public.rebuild_effective_access_for_workspace($1)", ws_id)
    return {
        "ws_id": ws_id,
        "ws_member_id": ws_member_id,
        "member_a_id": member_a_id,
        "member_b_id": member_b_id,
        "guest_id": guest_id,
        "label_guest_id": label_guest_id,
        "proj_a_id": proj_a_id,
        "proj_b_id": proj_b_id,
        "doc_b_id": doc_b_id,
    }


async def _fetch_rows_as(
    conn: asyncpg.Connection,
    ws_id: uuid.UUID,
    principal_id: uuid.UUID,
    object_ids: list[uuid.UUID],
) -> list[asyncpg.Record]:
    """Call list_objects_manifest_role_bindings under kanban_app RLS GUCs."""
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        await conn.execute(
            "SELECT set_config('app.workspace_id', $1, true), "
            "set_config('app.principal_id', $2, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)",
            str(ws_id),
            str(principal_id),
        )
        return list(
            await conn.fetch(
                "SELECT principal_id, scope_type, project_id "
                "FROM public.list_objects_manifest_role_bindings($1::uuid[])",
                object_ids,
            )
        )


@pytest.mark.migration
async def test_p6_64_harden_manifest_role_bindings_rpc_migration_lifecycle() -> None:
    """Verify p6_64 lifecycle, mixed-array guest isolation, and custom label non-escalation."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_64_harden_manifest_role_bindings_rpc")
        assert prev_rev == "p6_63_access_manifest_role_bindings_rpc"

        await harness.upgrade("p6_64_harden_manifest_role_bindings_rpc")
        ids = await _seed_p6_64_fixture(harness)

        conn = await asyncpg.connect(
            user=harness.user,
            database=harness.db_name,
            host=harness.socket_dir,
        )
        try:
            # 1. Mixed-array [proj_A, doc_B] as guest with VIEWER on proj_A + ALLOW VIEW on doc_B
            guest_rows = await _fetch_rows_as(
                conn,
                ids["ws_id"],
                ids["guest_id"],
                [ids["proj_a_id"], ids["doc_b_id"]],
            )
            guest_pids = {r["principal_id"] for r in guest_rows}
            assert ids["guest_id"] in guest_pids
            assert ids["member_a_id"] in guest_pids
            assert ids["member_b_id"] not in guest_pids
            assert ids["ws_member_id"] not in guest_pids
            assert all(
                r["principal_id"] == ids["guest_id"]
                or (r["scope_type"] == "project" and r["project_id"] == ids["proj_a_id"])
                for r in guest_rows
            )

            # 2. Custom system_role IS NULL label on a WORKSPACE_GUEST does not widen RPC visibility
            label_guest_rows = await _fetch_rows_as(
                conn,
                ids["ws_id"],
                ids["label_guest_id"],
                [ids["doc_b_id"]],
            )
            assert {r["principal_id"] for r in label_guest_rows} == {ids["label_guest_id"]}

            # 3. Non-regression: workspace member sees workspace, Project A, and Project B bindings
            member_rows = await _fetch_rows_as(
                conn,
                ids["ws_id"],
                ids["ws_member_id"],
                [ids["proj_a_id"], ids["doc_b_id"]],
            )
            member_pids = {r["principal_id"] for r in member_rows}
            assert {ids["ws_member_id"], ids["member_a_id"], ids["member_b_id"]} <= member_pids
        finally:
            await conn.close()

        # Verify downgrade restores p6_63 behavior cleanly, then re-upgrade to p6_64
        await harness.downgrade(prev_rev)
        conn2 = await asyncpg.connect(
            user=harness.user,
            database=harness.db_name,
            host=harness.socket_dir,
        )
        try:
            down_rows = await _fetch_rows_as(
                conn2,
                ids["ws_id"],
                ids["guest_id"],
                [ids["proj_a_id"], ids["doc_b_id"]],
            )
            assert ids["member_b_id"] in {r["principal_id"] for r in down_rows}
        finally:
            await conn2.close()

        await harness.upgrade("p6_64_harden_manifest_role_bindings_rpc")
        conn3 = await asyncpg.connect(
            user=harness.user,
            database=harness.db_name,
            host=harness.socket_dir,
        )
        try:
            up_rows = await _fetch_rows_as(
                conn3,
                ids["ws_id"],
                ids["guest_id"],
                [ids["proj_a_id"], ids["doc_b_id"]],
            )
            assert ids["member_b_id"] not in {r["principal_id"] for r in up_rows}
        finally:
            await conn3.close()
