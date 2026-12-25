# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and guest-safe RPC tests for p6_63."""

from __future__ import annotations

import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


async def _seed_rpc_fixture(harness: MigrationHarness) -> dict[str, uuid.UUID]:
    """Seed two workspaces, member/guest/outsider/disabled users, group, project, and issue."""
    ws_id = uuid.uuid4()
    ws_other_id = uuid.uuid4()
    member_id = uuid.uuid4()
    guest_id = uuid.uuid4()
    outsider_id = uuid.uuid4()
    disabled_id = uuid.uuid4()
    other_ws_user_id = uuid.uuid4()
    group_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    issue_id = uuid.uuid4()

    await harness.execute(
        "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'RPC WS'), "
        "($3, $4, 'Other WS')",
        ws_id,
        f"rpc-{ws_id.hex[:6]}",
        ws_other_id,
        f"oth-{ws_other_id.hex[:6]}",
    )
    await harness.execute(
        "INSERT INTO public.principals (id, workspace_id, principal_type, status, display_name) "
        "VALUES "
        "($1, $6, 'USER', 'ACTIVE', 'Member'), "
        "($2, $6, 'USER', 'ACTIVE', 'Guest'), "
        "($3, $6, 'USER', 'ACTIVE', 'Outsider'), "
        "($4, $6, 'USER', 'DISABLED', 'Disabled'), "
        "($5, $6, 'GROUP', 'ACTIVE', 'AlphaReviewers'), "
        "($7, $8, 'USER', 'ACTIVE', 'OtherWSUser')",
        member_id,
        guest_id,
        outsider_id,
        disabled_id,
        group_id,
        ws_id,
        other_ws_user_id,
        ws_other_id,
    )
    proj_key = f"RP{proj_id.hex[:4].upper()}"
    await harness.execute(
        "INSERT INTO public.objects "
        "(id, workspace_id, object_type, project_id, canonical_key, display_title, created_by_id) "
        "VALUES ($1, $2, 'project'::public.object_kind, NULL, $3, 'RPC Proj', $4)",
        proj_id,
        ws_id,
        proj_key,
        member_id,
    )
    await harness.execute(
        "INSERT INTO public.projects (id, workspace_id, identifier, name) "
        "VALUES ($1, $2, $3, 'RPC Proj')",
        proj_id,
        ws_id,
        proj_key,
    )
    await harness.execute(
        "INSERT INTO public.objects "
        "(id, workspace_id, object_type, project_id, canonical_key, display_title, created_by_id) "
        "VALUES ($1, $2, 'issue'::public.object_kind, $3, $4, 'RPC Issue', $5)",
        issue_id,
        ws_id,
        proj_id,
        f"{proj_key}-1",
        member_id,
    )
    await harness.execute(
        "INSERT INTO public.role_bindings "
        "(workspace_id, principal_id, role, scope_type, project_id) VALUES "
        "($1, $2, 'MEMBER', 'project', $6), "
        "($1, $3, 'VIEWER', 'project', $6), "
        "($1, $4, 'WORKSPACE_GUEST', 'workspace', NULL), "
        "($1, $5, 'MEMBER', 'project', $6)",
        ws_id,
        member_id,
        group_id,
        guest_id,
        disabled_id,
        proj_id,
    )
    await harness.execute(
        "INSERT INTO public.resource_acl_entries "
        "(workspace_id, object_id, principal_id, effect, capability_mask) "
        "VALUES ($1, $2, $3, 'ALLOW', 1)",
        ws_id,
        issue_id,
        guest_id,
    )
    await harness.execute("SELECT public.rebuild_effective_access_for_workspace($1)", ws_id)
    return {
        "ws_id": ws_id,
        "ws_other_id": ws_other_id,
        "member_id": member_id,
        "guest_id": guest_id,
        "outsider_id": outsider_id,
        "disabled_id": disabled_id,
        "other_ws_user_id": other_ws_user_id,
        "group_id": group_id,
        "issue_id": issue_id,
    }


async def _fetch_as(
    conn: asyncpg.Connection,
    ws_id: uuid.UUID,
    principal_id: uuid.UUID,
    issue_id: uuid.UUID,
) -> set[uuid.UUID]:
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
        rows = await conn.fetch(
            "SELECT principal_id FROM public.list_objects_manifest_role_bindings($1::uuid[])",
            [issue_id],
        )
        return {r["principal_id"] for r in rows}


@pytest.mark.migration
async def test_p6_63_access_manifest_role_bindings_rpc_lifecycle_and_acl() -> None:
    """Verify p6_63 upgrade -> downgrade -> upgrade and guest-safe capability gating."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_63_access_manifest_role_bindings_rpc")
        assert prev_rev == "p6_62_attachments_rls_view_bit_symmetry"

        await harness.upgrade("p6_63_access_manifest_role_bindings_rpc")
        ids = await _seed_rpc_fixture(harness)

        conn = await asyncpg.connect(
            user=harness.user,
            database=harness.db_name,
            host=harness.socket_dir,
        )
        try:
            member_pids = await _fetch_as(conn, ids["ws_id"], ids["member_id"], ids["issue_id"])
            assert ids["group_id"] in member_pids
            assert ids["member_id"] in member_pids
            assert ids["guest_id"] in member_pids
            assert ids["disabled_id"] not in member_pids

            guest_pids = await _fetch_as(conn, ids["ws_id"], ids["guest_id"], ids["issue_id"])
            assert guest_pids == {ids["guest_id"]}

            outsider_pids = await _fetch_as(conn, ids["ws_id"], ids["outsider_id"], ids["issue_id"])
            assert outsider_pids == set()

            cross_ws_pids = await _fetch_as(
                conn, ids["ws_other_id"], ids["other_ws_user_id"], ids["issue_id"]
            )
            assert cross_ws_pids == set()
        finally:
            await conn.close()

        await harness.downgrade(prev_rev)
        exists_down = await harness.fetchval(
            "SELECT to_regprocedure('public.list_objects_manifest_role_bindings(uuid[])')"
        )
        assert exists_down is None

        await harness.upgrade("p6_63_access_manifest_role_bindings_rpc")
        exists_up = await harness.fetchval(
            "SELECT to_regprocedure('public.list_objects_manifest_role_bindings(uuid[])')"
        )
        assert exists_up is not None
