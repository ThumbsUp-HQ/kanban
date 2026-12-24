# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle, backfill, constraint, clamping, and CAS refcount tests for p6_60."""

from __future__ import annotations

import hashlib
import uuid

import asyncpg  # type: ignore[import-untyped]
import pytest
from sqlalchemy.exc import DBAPIError

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_60_attachment_owner_and_manifest_conservation_migration_lifecycle() -> None:
    """Verify p6_60 upgrade -> downgrade -> upgrade cleanly reverts and reapplies."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_60_attachment_owner_and_manifest_conservation")
        assert prev_rev == "p6_59_webauthn_multi_origin_policy"

        await harness.upgrade("p6_60_attachment_owner_and_manifest_conservation")
        await harness.downgrade(prev_rev)

        cols_after_down = await harness.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'attachments' "
            "AND column_name IN ('owner_object_id', 'owner_object_type')"
        )
        assert cols_after_down == []

        await harness.upgrade("p6_60_attachment_owner_and_manifest_conservation")


async def _seed_p6_59_fixtures(harness: MigrationHarness) -> dict[str, uuid.UUID | str]:
    """Seed pre-p6_60 workspaces, principals, objects, shares, prose, and attachments."""
    ws1, ws2 = uuid.uuid4(), uuid.uuid4()
    u_owner, u_other = uuid.uuid4(), uuid.uuid4()
    proj1, proj2, proj_ws2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    state1, prio1, iss1, com1 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    doc_live, doc_trashed = uuid.uuid4(), uuid.uuid4()
    page1, sticky1 = uuid.uuid4(), uuid.uuid4()
    sp_orphan, sp_active, share_active = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    def _blob(tag: bytes) -> tuple[bytes, str]:
        digest = hashlib.sha256(tag).digest()
        hx = digest.hex()
        return digest, f"sha256/{hx[:2]}/{hx[2:4]}/{hx}"

    sha_a, key_a = _blob(b"blob-a")
    sha_ws2, key_ws2 = _blob(b"blob-ws2")
    sha_icon_p, key_icon_p = _blob(b"icon-proj")
    sha_icon_w, key_icon_w = _blob(b"icon-ws")
    _sha_free, key_free = _blob(b"blob-free")

    await harness.execute(
        "INSERT INTO public.workspaces "
        "(id, slug, name, icon_type, icon_storage_key, icon_content_type, icon_sha256) "
        "VALUES ($1, $2, 'WS1', 'image', $3, 'image/png', $4)",
        ws1,
        f"ws1-{ws1.hex[:6]}",
        key_icon_w,
        sha_icon_w,
    )
    await harness.execute(
        "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'WS2')",
        ws2,
        f"ws2-{ws2.hex[:6]}",
    )

    for uid, ws, ptype, name in (
        (u_owner, ws1, "USER", "Owner"),
        (u_other, ws2, "USER", "Other"),
        (sp_orphan, ws1, "SERVICE_PRINCIPAL", f"public-share:{proj1}"),
        (sp_active, ws1, "SERVICE_PRINCIPAL", f"public-share:{proj2}"),
    ):
        await harness.execute(
            "INSERT INTO public.principals "
            "(id, workspace_id, principal_type, status, display_name) "
            "VALUES ($1, $2, $3, 'ACTIVE', $4)",
            uid,
            ws,
            ptype,
            name,
        )

    await harness.execute(
        "INSERT INTO public.objects "
        "(id, workspace_id, object_type, project_id, canonical_key, display_title, created_by_id) "
        "VALUES ($1, $2, 'user'::public.object_kind, NULL, '@owner', 'Owner', $1)",
        u_owner,
        ws1,
    )
    await harness.execute(
        "INSERT INTO public.users (id, workspace_id, email) VALUES ($1, $2, 'owner@example.test')",
        u_owner,
        ws1,
    )

    p1_key = f"P1{proj1.hex[:4].upper()}"
    for oid, ws, key, title, creator in (
        (proj1, ws1, p1_key, "Proj 1", u_owner),
        (proj2, ws1, f"P2{proj2.hex[:4].upper()}", "Proj 2", u_owner),
        (proj_ws2, ws2, f"W2{proj_ws2.hex[:4].upper()}", "Proj W2", u_other),
    ):
        await harness.execute(
            "INSERT INTO public.objects "
            "(id, workspace_id, object_type, project_id, canonical_key, display_title, "
            "created_by_id) VALUES ($1, $2, 'project'::public.object_kind, NULL, $3, $4, $5)",
            oid,
            ws,
            key,
            title,
            creator,
        )
        await harness.execute(
            "INSERT INTO public.projects (id, workspace_id, identifier, name) "
            "VALUES ($1, $2, $3, $4)",
            oid,
            ws,
            key,
            title,
        )

    await harness.execute(
        "UPDATE public.projects SET icon_type = 'image', icon_storage_key = $2, "
        "icon_content_type = 'image/png', icon_sha256 = $3 WHERE id = $1",
        proj1,
        key_icon_p,
        sha_icon_p,
    )
    await harness.execute(
        "INSERT INTO public.role_bindings "
        "(workspace_id, principal_id, role, scope_type, project_id) "
        "VALUES ($1, $2, 'VIEWER', 'project', $3)",
        ws1,
        sp_active,
        proj2,
    )
    await harness.execute(
        "INSERT INTO public.project_public_shares "
        "(id, workspace_id, project_id, name, token_sha256, token_sealed, wrapped_dek, dek_kid, "
        "share_principal_id, shared_views_json, default_view, metadata_policy_json, "
        "created_by_id, acknowledged_at, acknowledged_by_id) VALUES "
        "($1, $2, $3, 'Active', $4, $5, $6, 'k1', $7, '[\"board\"]'::jsonb, 'board', '{}'::jsonb, "
        "$8, clock_timestamp(), $8)",
        share_active,
        ws1,
        proj2,
        hashlib.sha256(b"tok").digest(),
        b"sealed",
        b"dek",
        sp_active,
        u_owner,
    )
    state1_val = await harness.fetchval(
        "SELECT id FROM public.workflow_states WHERE project_id = $1 ORDER BY sort_order LIMIT 1",
        proj1,
    )
    if state1_val is None:
        state1 = uuid.uuid4()
        await harness.execute(
            "INSERT INTO public.workflow_states "
            "(id, workspace_id, project_id, name, state_group, color_hex, sort_order, is_default) "
            "VALUES ($1, $2, $3, 'Todo', 'unstarted', '#64748b', 1, true)",
            state1,
            ws1,
            proj1,
        )
    else:
        state1 = uuid.UUID(str(state1_val))
    prio1_val = await harness.fetchval(
        "SELECT id FROM public.project_priorities "
        "WHERE project_id = $1 ORDER BY sort_order LIMIT 1",
        proj1,
    )
    if prio1_val is None:
        prio1 = uuid.uuid4()
        await harness.execute(
            "INSERT INTO public.project_priorities "
            "(id, workspace_id, project_id, slug, label, color_hex, sort_order, is_default) "
            "VALUES ($1, $2, $3, 'med', 'Med', '#f59e0b', 1, true)",
            prio1,
            ws1,
            proj1,
        )
    else:
        prio1 = uuid.UUID(str(prio1_val))

    ids: dict[str, uuid.UUID | str] = {
        "ws1": ws1,
        "u_owner": u_owner,
        "proj1": proj1,
        "proj2": proj2,
        "iss1": iss1,
        "doc_live": doc_live,
        "doc_trashed": doc_trashed,
        "page1": page1,
        "sticky1": sticky1,
        "sp_orphan": sp_orphan,
        "sp_active": sp_active,
        "key_a": key_a,
        "key_ws2": key_ws2,
        "key_icon_p": key_icon_p,
        "key_icon_w": key_icon_w,
        "key_free": key_free,
        "att_issue": uuid.uuid4(),
        "att_comment": uuid.uuid4(),
        "att_doc": uuid.uuid4(),
        "att_trashed_doc": uuid.uuid4(),
        "att_page": uuid.uuid4(),
        "att_sticky": uuid.uuid4(),
        "att_legacy": uuid.uuid4(),
    }
    att_ws2 = uuid.uuid4()

    for oid, okind, key, title, deleted in (
        (iss1, "issue", f"{p1_key}-1", "Issue 1", False),
        (doc_live, "doc", f"docs/live-{doc_live.hex[:4]}", "Live Doc", False),
        (doc_trashed, "doc", f"docs/trash-{doc_trashed.hex[:4]}", "Trash Doc", True),
        (page1, "page", f"docs/live/p-{page1.hex[:4]}", "Page 1", False),
        (sticky1, "sticky", f"stickies/{sticky1.hex[:6]}", "Sticky 1", False),
    ):
        await harness.execute(
            "INSERT INTO public.objects "
            "(id, workspace_id, object_type, project_id, canonical_key, display_title, "
            "created_by_id, deleted_at) VALUES ($1, $2, $3::public.object_kind, $4, $5, $6, "
            "$7, CASE WHEN $8 THEN clock_timestamp() ELSE NULL END)",
            oid,
            ws1,
            okind,
            proj1,
            key,
            title,
            u_owner,
            deleted,
        )

    await harness.execute(
        "UPDATE public.projects SET issue_seq_counter = 1 WHERE id = $1",
        proj1,
    )
    await harness.execute(
        "INSERT INTO public.issues "
        "(id, workspace_id, project_id, sequence_id, state_id, priority_id, summary, "
        "description_markdown, created_by_id, original_created_by_id, board_rank, ancestry_path) "
        "VALUES ($1, $2, $3, 1, $4, $5, 'Iss', 'body', $6, $6, 'a0', '1')",
        iss1,
        ws1,
        proj1,
        state1,
        prio1,
        u_owner,
    )
    await harness.execute(
        "INSERT INTO public.issue_comments (id, workspace_id, issue_id, author_id, body_markdown) "
        "VALUES ($1, $2, $3, $4, $5)",
        com1,
        ws1,
        iss1,
        u_owner,
        f"comment ![c](attachment://att_{ids['att_comment']})",
    )
    await harness.execute(
        "INSERT INTO public.docs "
        "(id, workspace_id, project_id, title, body_markdown, hierarchy_path) "
        "VALUES ($1, $2, $3, 'Live Doc', $4, 'live')",
        doc_live,
        ws1,
        proj1,
        f"doc ![d](attachment://att_{ids['att_doc']})",
    )
    await harness.execute(
        "INSERT INTO public.docs "
        "(id, workspace_id, project_id, title, body_markdown, hierarchy_path) "
        "VALUES ($1, $2, $3, 'Trash Doc', $4, 'trash')",
        doc_trashed,
        ws1,
        proj1,
        f"secret ![t](attachment://att_{ids['att_trashed_doc']})",
    )
    await harness.execute(
        "INSERT INTO public.pages "
        "(id, workspace_id, doc_id, title, body_markdown, hierarchy_path, sort_rank) "
        "VALUES ($1, $2, $3, 'Page 1', $4, 'live.p1', 'a0')",
        page1,
        ws1,
        doc_live,
        f"page ![p](attachment://att_{ids['att_page']})",
    )
    await harness.execute(
        "INSERT INTO public.stickies (id, workspace_id, project_id, body_markdown, sort_rank) "
        "VALUES ($1, $2, $3, $4, 'a0')",
        sticky1,
        ws1,
        proj1,
        f"sticky ![s](attachment://att_{ids['att_sticky']})",
    )

    for aid, ws, proj, iss_fk, uploader, fname, key, sha in (
        (ids["att_issue"], ws1, proj1, iss1, u_owner, "iss.png", key_a, sha_a),
        (ids["att_comment"], ws1, proj1, None, u_owner, "com.png", key_a, sha_a),
        (ids["att_doc"], ws1, proj1, None, u_owner, "doc.png", key_a, sha_a),
        (ids["att_trashed_doc"], ws1, proj1, None, u_owner, "tdoc.png", key_a, sha_a),
        (ids["att_page"], ws1, proj1, None, u_owner, "page.png", key_a, sha_a),
        (ids["att_sticky"], ws1, proj1, None, u_owner, "stk.png", key_a, sha_a),
        (ids["att_legacy"], ws1, proj1, None, u_owner, "legacy.png", key_a, sha_a),
        (att_ws2, ws2, proj_ws2, None, u_other, "ws2.png", key_ws2, sha_ws2),
    ):
        await harness.execute(
            "INSERT INTO public.attachments "
            "(id, workspace_id, project_id, issue_id, uploaded_by_id, original_filename, "
            "content_type, byte_size, blob_sha256, storage_key) "
            "VALUES ($1, $2, $3, $4, $5, $6, 'image/png', 10, $7, $8)",
            aid,
            ws,
            proj,
            iss_fk,
            uploader,
            fname,
            sha,
            key,
        )
    return ids


@pytest.mark.migration
async def test_p6_60_backfill_constraints_clamping_and_cas_refcount() -> None:
    """Verify 3-tier backfill (incl. trashed Doc), RESTRICT FKs, VIEW clamp, and CAS refcount."""
    async with MigrationHarness() as harness:
        await harness.upgrade("p6_59_webauthn_multi_origin_policy")
        ids = await _seed_p6_59_fixtures(harness)
        await harness.upgrade("p6_60_attachment_owner_and_manifest_conservation")

        # 1. Verify 3-tier historical backfill
        rows = await harness.fetch(
            "SELECT id, owner_object_id, owner_object_type::text AS otype, issue_id "
            "FROM public.attachments WHERE id = ANY($1::uuid[])",
            [
                ids["att_issue"],
                ids["att_comment"],
                ids["att_doc"],
                ids["att_trashed_doc"],
                ids["att_page"],
                ids["att_sticky"],
                ids["att_legacy"],
            ],
        )
        by_id = {r["id"]: r for r in rows}
        assert (by_id[ids["att_issue"]]["owner_object_id"], by_id[ids["att_issue"]]["otype"]) == (
            ids["iss1"],
            "issue",
        )
        assert (
            by_id[ids["att_comment"]]["owner_object_id"],
            by_id[ids["att_comment"]]["otype"],
            by_id[ids["att_comment"]]["issue_id"],
        ) == (ids["iss1"], "issue", ids["iss1"])
        assert (by_id[ids["att_doc"]]["owner_object_id"], by_id[ids["att_doc"]]["otype"]) == (
            ids["doc_live"],
            "doc",
        )
        # Soft-deleted confidential Doc attachment MUST stay bound to trashed Doc!
        assert (
            by_id[ids["att_trashed_doc"]]["owner_object_id"],
            by_id[ids["att_trashed_doc"]]["otype"],
        ) == (ids["doc_trashed"], "doc")
        assert (by_id[ids["att_page"]]["owner_object_id"], by_id[ids["att_page"]]["otype"]) == (
            ids["page1"],
            "page",
        )
        assert (by_id[ids["att_sticky"]]["owner_object_id"], by_id[ids["att_sticky"]]["otype"]) == (
            ids["sticky1"],
            "sticky",
        )
        assert (by_id[ids["att_legacy"]]["owner_object_id"], by_id[ids["att_legacy"]]["otype"]) == (
            ids["proj1"],
            "project",
        )

        # 2. Verify objects_id_object_type_key & ON DELETE RESTRICT & CHECK
        assert (
            await harness.fetchval(
                "SELECT 1 FROM pg_constraint WHERE conname = 'objects_id_object_type_key'"
            )
            == 1
        )
        with pytest.raises((DBAPIError, Exception)) as exc_del:
            await harness.execute("DELETE FROM public.issues WHERE id = $1", ids["iss1"])
        err_l = str(exc_del.value).lower()
        assert "violates foreign key" in err_l or "restrict" in err_l

        with pytest.raises((DBAPIError, Exception)):
            await harness.execute(
                "UPDATE public.attachments SET owner_object_type = NULL WHERE id = $1",
                ids["att_legacy"],
            )

        # 3. Verify orphan public-share principal disabled & active clamped to VIEW (mask=1)
        sp_rows = await harness.fetch(
            "SELECT id, status FROM public.principals WHERE id = ANY($1::uuid[])",
            [ids["sp_orphan"], ids["sp_active"]],
        )
        sp_status = {r["id"]: r["status"] for r in sp_rows}
        assert sp_status[ids["sp_orphan"]] == "DISABLED"
        assert sp_status[ids["sp_active"]] == "ACTIVE"

        era_sp_rows = await harness.fetch(
            "SELECT effective_mask FROM public.effective_resource_access "
            "WHERE principal_id = $1 AND object_id = $2",
            ids["sp_active"],
            ids["proj2"],
        )
        assert len(era_sp_rows) == 1
        assert int(era_sp_rows[0]["effective_mask"]) == 1

        # 4. Verify cross-tenant CAS ref-count filter excludes WS2 attachment & icons
        unref = await harness.fetchval(
            "SELECT public.app_filter_unreferenced_storage_keys($1::text[])",
            [
                ids["key_a"],
                ids["key_ws2"],
                ids["key_icon_p"],
                ids["key_icon_w"],
                ids["key_free"],
                "bad-key",
            ],
        )
        assert isinstance(unref, list)
        assert unref == [ids["key_free"]]

        conn = await asyncpg.connect(
            user=harness.user, database=harness.db_name, host=harness.socket_dir
        )
        try:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE kanban_app")
                await conn.execute(
                    "SELECT set_config('app.workspace_id', $1, true), "
                    "set_config('app.principal_id', $2, true)",
                    str(ids["ws1"]),
                    str(ids["u_owner"]),
                )
                denied_unref = await conn.fetchval(
                    "SELECT public.app_filter_unreferenced_storage_keys($1::text[])",
                    [ids["key_free"]],
                )
                assert isinstance(denied_unref, list)
                assert denied_unref == []
        finally:
            await conn.close()
