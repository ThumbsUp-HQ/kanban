# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and RLS VIEW-bit symmetry tests for p6_62."""

from __future__ import annotations

import hashlib
import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest

from database.tests.migration_harness import MigrationHarness


async def _seed_symmetry_fixture(
    harness: MigrationHarness,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, str, bytes]:
    """Seed workspace, users, project, doc, DENY VIEW ACL, and pre-existing attachment."""
    ws_id = uuid.uuid4()
    user_denied_id = uuid.uuid4()
    user_ok_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    pre_att_id = uuid.uuid4()

    blob_sha = hashlib.sha256(b"rls-view-bit-symmetry").digest()
    blob_hex = blob_sha.hex()
    blob_key = f"sha256/{blob_hex[:2]}/{blob_hex[2:4]}/{blob_hex}"

    await harness.execute(
        "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'Symmetry WS')",
        ws_id,
        f"sym-{ws_id.hex[:6]}",
    )
    await harness.execute(
        "INSERT INTO public.principals "
        "(id, workspace_id, principal_type, status, display_name) VALUES "
        "($1, $3, 'USER', 'ACTIVE', 'Denied View Editor'), "
        "($2, $3, 'USER', 'ACTIVE', 'Ok View Editor')",
        user_denied_id,
        user_ok_id,
        ws_id,
    )
    proj_key = f"SYM{proj_id.hex[:4].upper()}"
    await harness.execute(
        "INSERT INTO public.objects "
        "(id, workspace_id, object_type, project_id, canonical_key, display_title, created_by_id) "
        "VALUES ($1, $2, 'project'::public.object_kind, NULL, $3, 'Sym Proj', $4)",
        proj_id,
        ws_id,
        proj_key,
        user_ok_id,
    )
    await harness.execute(
        "INSERT INTO public.projects (id, workspace_id, identifier, name) "
        "VALUES ($1, $2, $3, 'Sym Proj')",
        proj_id,
        ws_id,
        proj_key,
    )
    await harness.execute(
        "INSERT INTO public.objects "
        "(id, workspace_id, object_type, project_id, canonical_key, display_title, created_by_id) "
        "VALUES ($1, $2, 'doc'::public.object_kind, $3, $4, 'Sym Doc', $5)",
        doc_id,
        ws_id,
        proj_id,
        f"doc-{doc_id.hex[:6]}",
        user_ok_id,
    )
    await harness.execute(
        "INSERT INTO public.docs "
        "(id, workspace_id, project_id, title, body_markdown, hierarchy_path) "
        "VALUES ($1, $2, $3, 'Sym Doc', 'body', 'sym')",
        doc_id,
        ws_id,
        proj_id,
    )
    await harness.execute(
        "INSERT INTO public.role_bindings "
        "(workspace_id, principal_id, role, scope_type, project_id) VALUES "
        "($1, $2, 'MEMBER', 'project', $4), "
        "($1, $3, 'MEMBER', 'project', $4)",
        ws_id,
        user_denied_id,
        user_ok_id,
        proj_id,
    )
    # DENY VIEW (1) while keeping EDIT (4) allowed on doc_id for user_denied_id.
    await harness.execute(
        "INSERT INTO public.resource_acl_entries "
        "(workspace_id, object_id, principal_id, effect, capability_mask) "
        "VALUES ($1, $2, $3, 'DENY', 1)",
        ws_id,
        doc_id,
        user_denied_id,
    )
    await harness.execute(
        "SELECT public.rebuild_effective_access_for_workspace($1)",
        ws_id,
    )
    # Seed an attachment uploaded by user_denied_id on doc_id for uploader DELETE verification.
    await harness.execute(
        "INSERT INTO public.attachments "
        "(id, workspace_id, project_id, owner_object_id, owner_object_type, "
        "uploaded_by_id, storage_key, blob_sha256, byte_size, content_type, "
        "original_filename) "
        "VALUES ($1, $2, $3, $4, 'doc', $5, $6, $7, 21, 'image/png', 'pre.png')",
        pre_att_id,
        ws_id,
        proj_id,
        doc_id,
        user_denied_id,
        blob_key,
        blob_sha,
    )
    return ws_id, user_denied_id, user_ok_id, proj_id, doc_id, pre_att_id, blob_key, blob_sha


async def _bind_kanban_app(
    conn: asyncpg.Connection,
    ws_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> None:
    """Switch session to kanban_app with workspace/principal GUCs on an open connection."""
    await conn.execute("SET LOCAL ROLE kanban_app")
    await conn.execute(
        "SELECT set_config('app.workspace_id', $1, true), "
        "set_config('app.principal_id', $2, true), "
        "set_config('app.aal_level', '2', true), "
        "set_config('app.token_scopes', 'session', true)",
        str(ws_id),
        str(principal_id),
    )


async def _verify_rls_view_bit_runtime(
    harness: MigrationHarness,
    fixture: tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, str, bytes],
) -> None:
    """Verify DENIED-VIEW user is blocked and VIEW|EDIT user succeeds under kanban_app."""
    (
        ws_id,
        user_denied_id,
        user_ok_id,
        proj_id,
        doc_id,
        pre_att_id,
        blob_key,
        blob_sha,
    ) = fixture
    ok_att_id = uuid.uuid4()
    conn = await asyncpg.connect(
        user=harness.user,
        database=harness.db_name,
        host=harness.socket_dir,
    )
    try:
        # user_denied_id (MEMBER + DENY VIEW) CANNOT direct-SQL INSERT or uploader DELETE.
        async with conn.transaction():
            await _bind_kanban_app(conn, ws_id, user_denied_id)
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.execute(
                        "INSERT INTO public.attachments "
                        "(id, workspace_id, project_id, owner_object_id, owner_object_type, "
                        "uploaded_by_id, storage_key, blob_sha256, byte_size, content_type, "
                        "original_filename) "
                        "VALUES ($1, $2, $3, $4, 'doc', $5, $6, $7, 21, 'image/png', "
                        "'blocked.png')",
                        uuid.uuid4(),
                        ws_id,
                        proj_id,
                        doc_id,
                        user_denied_id,
                        blob_key,
                        blob_sha,
                    )
            del_cnt = await conn.fetchval(
                "WITH d AS (DELETE FROM public.attachments WHERE id = $1 RETURNING id) "
                "SELECT count(*) FROM d",
                pre_att_id,
            )
            assert del_cnt == 0

        # user_ok_id (holding VIEW|EDIT) CAN direct-SQL INSERT and uploader DELETE.
        async with conn.transaction():
            await _bind_kanban_app(conn, ws_id, user_ok_id)
            await conn.execute(
                "INSERT INTO public.attachments "
                "(id, workspace_id, project_id, owner_object_id, owner_object_type, "
                "uploaded_by_id, storage_key, blob_sha256, byte_size, content_type, "
                "original_filename) "
                "VALUES ($1, $2, $3, $4, 'doc', $5, $6, $7, 21, 'image/png', 'ok.png')",
                ok_att_id,
                ws_id,
                proj_id,
                doc_id,
                user_ok_id,
                blob_key,
                blob_sha,
            )
            ok_del_cnt = await conn.fetchval(
                "WITH d AS (DELETE FROM public.attachments WHERE id = $1 RETURNING id) "
                "SELECT count(*) FROM d",
                ok_att_id,
            )
            assert ok_del_cnt == 1
    finally:
        await conn.close()

    assert (
        await harness.fetchval("SELECT count(*) FROM public.attachments WHERE id = $1", pre_att_id)
        == 1
    )
    assert (
        await harness.fetchval("SELECT count(*) FROM public.attachments WHERE id = $1", ok_att_id)
        == 0
    )


@pytest.mark.migration
async def test_p6_62_attachments_rls_view_bit_symmetry_migration_lifecycle() -> None:
    """Verify p6_62 upgrade -> downgrade -> upgrade and VIEW-bit RLS enforcement."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_62_attachments_rls_view_bit_symmetry")
        assert prev_rev == "p6_61_cas_refcount_include_user_avatars"

        await harness.upgrade("p6_62_attachments_rls_view_bit_symmetry")
        fixture = await _seed_symmetry_fixture(harness)
        await _verify_rls_view_bit_runtime(harness, fixture)

        # Verify downgrade -> upgrade restores p6_60 policy and re-applies p6_62 cleanly.
        await harness.downgrade(prev_rev)
        ins_down = await harness.fetchval(
            "SELECT with_check FROM pg_policies "
            "WHERE schemaname = 'public' AND tablename = 'attachments' "
            "AND policyname = 'attachments_insert_rls'"
        )
        assert isinstance(ins_down, str)
        assert "4, false" in ins_down
        await harness.upgrade("p6_62_attachments_rls_view_bit_symmetry")
        ins_qual = await harness.fetchval(
            "SELECT with_check FROM pg_policies "
            "WHERE schemaname = 'public' AND tablename = 'attachments' "
            "AND policyname = 'attachments_insert_rls'"
        )
        del_qual = await harness.fetchval(
            "SELECT qual FROM pg_policies "
            "WHERE schemaname = 'public' AND tablename = 'attachments' "
            "AND policyname = 'attachments_delete_rls'"
        )
        assert isinstance(ins_qual, str)
        assert isinstance(del_qual, str)
        assert "5, false" in ins_qual
        assert "3, false" in ins_qual
        assert "5, false" in del_qual
        assert "3, false" in del_qual
