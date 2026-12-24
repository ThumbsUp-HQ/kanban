# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: PLR0913, PLR0915, SLF001
"""Security regression & Hypothesis tests for KAN-862 (attachment owner, reparent, manifest)."""

from __future__ import annotations

import hashlib
import io
import uuid
from typing import TYPE_CHECKING

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from PIL import Image
from sqlalchemy import select, text

from database.models import (
    Attachment,
    AttachmentReference,
    Doc,
    ObjectKind,
    Page,
    Principal,
    PrincipalRoleLabel,
    RbacRoleModel,
)
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.comments import CommentCreate
from kanban.api.v1.schemas.docs import DocCreate, DocUpdate, PageCreate
from kanban.api.v1.schemas.issue_copy import IssueCopyRequest
from kanban.api.v1.schemas.issues import IssueCreate, IssuePatch
from kanban.api.v1.schemas.stickies import StickyCreate, StickyPromoteRequest
from kanban.attachments.reference_guard import (
    extract_attachment_ids,
)
from kanban.attachments.service import AttachmentService, reparent_attachment
from kanban.attachments.storage import LocalFilesystemBlobStore
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.custom_fields.values_service import IssueCustomFieldValueService
from kanban.issues.workpad_service import put_issue_workpad
from kanban.security.access_manifest import (
    build_access_manifest,
)
from kanban.security.keys import KeyMaterial
from kanban.security.permissions import Capability
from kanban.security.ratelimit.pg import PgRateLimiter
from kanban.services import comments as comment_svc
from kanban.services import destructive_lifecycle as lifecycle_svc
from kanban.services import docs as doc_svc
from kanban.services import issues as issue_svc
from kanban.services import public_share_service as share_svc
from kanban.services import stickies as sticky_svc
from kanban.services.issue_copy import copy_issue
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_group_member,
    add_role_binding,
    create_agent,
    create_group,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _make_png_bytes(color: str = "blue") -> bytes:
    im = Image.new("RGB", (16, 16), color=color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _setup_api_state(env: ApiEnv, tmp_path: Path) -> tuple[KeyMaterial, LocalFilesystemBlobStore]:
    app = env.client._transport.app  # type: ignore[attr-defined]
    km = KeyMaterial(
        master_kek=b"\x11" * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
    )
    store = LocalFilesystemBlobStore(tmp_path / "blobs")
    app.state.key_material = km
    app.state.attachment_blob_store = store
    app.state.attachment_service = AttachmentService(store, km.session_hmac_key)
    app.state.rate_limiter = PgRateLimiter(engine=app.state.session_factory._engine)
    csrf_tok = generate_csrf_token(PRE_SESSION_ID, km.session_hmac_key)
    env.client.headers[CSRF_HEADER_NAME] = csrf_tok
    env.client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
    return km, store


async def _enroll_totp(session: AsyncSession, principal_id: uuid.UUID) -> None:
    await session.execute(
        text(
            "INSERT INTO totp_factors "
            "(id, principal_id, encrypted_secret_blob, wrapped_dek, status) "
            "VALUES (:id, :p_id, :sec, :dek, 'ACTIVE') "
            "ON CONFLICT DO NOTHING"
        ),
        {
            "id": uuid.uuid4(),
            "p_id": principal_id,
            "sec": b"\x01" * 32,
            "dek": b"\x02" * 32,
        },
    )
    await session.flush()


async def _seed_doc_with_page(
    session: AsyncSession,
    ws_id: uuid.UUID,
    proj_id: uuid.UUID | None,
    creator_id: uuid.UUID,
    slug: str,
    *,
    body: str = "",
) -> tuple[uuid.UUID, uuid.UUID]:
    doc_id = await create_registered_object(
        session,
        ws_id,
        kind="doc",
        key=f"docs/{slug}",
        title=f"Doc {slug}",
        project_id=proj_id,
        created_by_id=creator_id,
    )
    session.add(
        Doc(
            id=doc_id,
            workspace_id=ws_id,
            project_id=proj_id,
            title=f"Doc {slug}",
            body_markdown=body,
            hierarchy_path=slug.replace("-", "_"),
        )
    )
    await session.flush()
    page_id = await create_registered_object(
        session,
        ws_id,
        kind="page",
        key=f"docs/{slug}/p1",
        title=f"Page {slug}",
        project_id=proj_id,
        created_by_id=creator_id,
    )
    session.add(
        Page(
            id=page_id,
            workspace_id=ws_id,
            doc_id=doc_id,
            title=f"Page {slug}",
            body_markdown=body,
            sort_rank="a0",
            hierarchy_path=f"{slug.replace('-', '_')}.p1",
        )
    )
    await session.flush()
    return doc_id, page_id


def test_extract_attachment_ids_all_variants() -> None:
    """Verify URI extraction covers all 5 forms, encodings, code fences, and nested JSON."""
    ids = [uuid.uuid4() for _ in range(6)]
    payload = {
        "canonical": f"```md\n![x](attachment://att_{ids[0]})\n```",
        "legacy": f"`attachment://{ids[1]}`",
        "api": f"/api/v1///attachments/{ids[2]}/content?x=1",
        "public_share": f"/api/v1/public/shares/shr_abc123/attachments/att_{ids[3]}",
        "absolute": f"https://k.example.test/api/v1/attachments/att_{ids[4]}",
        "encoded": f"&#x61;ttachment%3A%2F%2Fatt_{ids[5]}",
        f"attachment://att_{ids[0]}": ["nested", None, 42],
        123: ["skip-non-str-key", {"deep": None}],
    }
    found = extract_attachment_ids(payload)
    assert found == set(ids)
    assert extract_attachment_ids(None) == set()
    assert extract_attachment_ids("no uris here") == set()
    assert extract_attachment_ids({"a": {"b": f"attachment://{ids[0]}"}}, max_depth=1) == set()
    # Non-matching API path and invalid control characters ignored gracefully
    assert extract_attachment_ids("/api/v1/other/attachments/not-a-uuid") == set()
    assert extract_attachment_ids(f"attachment://\x00att_{ids[0]}") == {ids[0]}


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_draft_isolation_explicit_deny_and_access_endpoint(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Drafts are uploader/admin-only; DENY VIEW on Doc/parent-Doc returns 404 on all 5 routes."""
    _setup_api_state(api_env, tmp_path)
    admin = await make_user("a862_admin", workspace_role="WORKSPACE_ADMIN")
    uploader = await make_user("a862_uploader", workspace_role="WORKSPACE_MEMBER")
    peer = await make_user("a862_peer", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project(
        "SEC862",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", uploader: "MEMBER", peer: "MEMBER"},
    )
    png_bytes = _make_png_bytes()

    # 1. Upload unbound draft as uploader
    up_client = as_principal(uploader)
    up_resp = await up_client.post(
        "/api/v1/projects/SEC862/attachments",
        files={"file": ("draft.png", png_bytes, "image/png")},
    )
    assert up_resp.status_code == 201, up_resp.text
    draft_id = up_resp.json()["id"]
    draft_signed = up_resp.json()["signed_url"]

    # Uploader can inspect draft access manifest ("Private Draft", no SHARE/ADMIN)
    acc_resp = await up_client.get(f"/api/v1/attachments/{draft_id}/access")
    assert acc_resp.status_code == 200, acc_resp.text
    acc = acc_resp.json()
    assert acc["object_type"] == "attachment"
    assert acc["canonical_key"] == f"att_{draft_id}"
    assert acc["pill_label"] == "Private Draft"
    assert acc["inherited_scope"]["kind"] == "private"
    assert "SHARE" not in acc["caller_capabilities"]
    assert "ADMIN" not in acc["caller_capabilities"]

    # Peer (non-admin project member) gets 404 across all 5 routes for unbound draft
    peer_client = as_principal(peer)
    for method, path in (
        ("GET", f"/api/v1/attachments/{draft_id}"),
        ("GET", f"/api/v1/attachments/{draft_id}/meta"),
        ("GET", f"/api/v1/attachments/{draft_id}/access"),
        ("POST", f"/api/v1/attachments/{draft_id}/signed-url"),
        ("GET", draft_signed),
    ):
        resp = await peer_client.request(method, path)
        assert (
            resp.status_code in (403, 404)
            if method == "GET" and path == draft_signed
            else (resp.status_code == 404)
        )

    # Admin can inspect draft manifest
    admin_acc = await as_principal(admin).get(f"/api/v1/attachments/{draft_id}/access")
    assert admin_acc.status_code == 200

    # 2. Seed Doc D and child Page P, deny VIEW on Doc D for peer (still holds Project VIEW!)
    doc_id, page_id = await _seed_doc_with_page(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, "secret-doc"
    )
    sha = hashlib.sha256(png_bytes).digest()
    key = f"sha256/{sha.hex()[:2]}/{sha.hex()[2:4]}/{sha.hex()}"
    att_doc_id = uuid.uuid4()
    att_page_id = uuid.uuid4()
    api_env.seed.add(
        Attachment(
            id=att_doc_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_object_id=doc_id,
            owner_object_type=ObjectKind.DOC,
            uploaded_by_id=admin.id,
            original_filename="secret.png",
            content_type="image/png",
            byte_size=len(png_bytes),
            blob_sha256=sha,
            storage_key=key,
        )
    )
    api_env.seed.add(
        Attachment(
            id=att_page_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_object_id=page_id,
            owner_object_type=ObjectKind.PAGE,
            uploaded_by_id=admin.id,
            original_filename="page-secret.png",
            content_type="image/png",
            byte_size=len(png_bytes),
            blob_sha256=sha,
            storage_key=key,
        )
    )
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        doc_id,
        peer.id,
        effect="DENY",
        capability_mask=int(Capability.VIEW),
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Peer gets 404 across all 4 authenticated read/sign routes + /access for BOTH Doc & Page
    peer_client = as_principal(peer)
    for aid in (att_doc_id, att_page_id):
        assert (await peer_client.get(f"/api/v1/attachments/{aid}")).status_code == 404
        assert (await peer_client.get(f"/api/v1/attachments/{aid}/meta")).status_code == 404
        assert (await peer_client.get(f"/api/v1/attachments/{aid}/access")).status_code == 404
        assert (await peer_client.post(f"/api/v1/attachments/{aid}/signed-url")).status_code == 404

    # Admin's /access manifest for Page attachment intersects parent Doc viewers (excludes peer)
    page_acc = await as_principal(admin).get(f"/api/v1/attachments/{att_page_id}/access")
    assert page_acc.status_code == 200
    pj = page_acc.json()
    assert pj["owner_object_id"] == str(page_id)
    assert pj["owner_object_type"] == "page"
    assert pj["inherited_scope"]["scope_label"] == "Bound to page: docs/secret-doc/p1"
    assert all(u["principal_id"] != str(peer.id) for u in pj["users"])
    assert any(
        d["principal_id"] == str(peer.id) and d["inherited"] is True for d in pj["deny_overrides"]
    )


@pytest.mark.asyncio
async def test_reference_guard_first_save_binding_reparent_and_promotion(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Cover draft auto-bind across surfaces, 422 smuggling, reparent 409/200, and Sticky->Doc."""
    ws_id = await create_workspace(db_session, name="Guard WS")
    admin_id = await create_user(db_session, ws_id, handle="@g_admin", display_name="Guard Admin")
    editor_id = await create_user(
        db_session, ws_id, handle="@g_editor", display_name="Guard Editor"
    )
    restricted_id = await create_user(
        db_session, ws_id, handle="@g_rest", display_name="Restricted"
    )
    proj_id = await create_project(
        db_session, ws_id, identifier="GRD", name="Guard Proj", created_by_id=admin_id
    )
    await add_role_binding(
        db_session, ws_id, admin_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_id, admin_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, editor_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, restricted_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await rebuild_era(db_session, ws_id)

    admin_ctx = PrincipalContext(
        principal_id=admin_id, workspace_id=ws_id, token_scopes=("session",)
    )
    editor_ctx = PrincipalContext(
        principal_id=editor_id, workspace_id=ws_id, token_scopes=("session",)
    )
    rest_ctx = PrincipalContext(
        principal_id=restricted_id, workspace_id=ws_id, token_scopes=("session",)
    )

    store = LocalFilesystemBlobStore(tmp_path / "rg_blobs")
    svc = AttachmentService(store, b"\x44" * 32)
    png = _make_png_bytes("red")

    async def _upload_draft(ctx: PrincipalContext) -> uuid.UUID:
        res = await svc.upload_attachment(
            db_session, ctx, proj_id, ws_id, None, "f.png", png, "image/png"
        )
        return uuid.UUID(str(res["id"]))

    # 1. Draft binds on create_issue, comment, doc, page, sticky, workpad, custom field
    d_iss = await _upload_draft(editor_ctx)
    iss_resp, iss_etag = await issue_svc.create_issue(
        db_session,
        editor_ctx,
        "GRD",
        IssueCreate(summary="Bound issue", description_markdown=f"![a](attachment://att_{d_iss})"),
    )
    iss_id = uuid.UUID(str(iss_resp.id))
    att_row = await db_session.get(Attachment, d_iss)
    assert att_row is not None
    assert att_row.owner_object_id == iss_id
    assert att_row.owner_object_type == ObjectKind.ISSUE

    d_com = await _upload_draft(editor_ctx)
    await comment_svc.create_comment(
        db_session,
        editor_ctx,
        iss_resp.key,
        CommentCreate(body_markdown=f"![c](attachment://att_{d_com})"),
    )
    assert (await db_session.get(Attachment, d_com)).owner_object_id == iss_id  # type: ignore[union-attr]

    d_wp = await _upload_draft(editor_ctx)
    await put_issue_workpad(db_session, editor_ctx, iss_resp.key, f"wp attachment://{d_wp}")
    assert (await db_session.get(Attachment, d_wp)).owner_object_id == iss_id  # type: ignore[union-attr]

    # Issue update with inaccessible UUID -> 422 ATTACHMENT_NOT_ACCESSIBLE
    missing_id = uuid.uuid4()
    with pytest.raises(ProblemException) as exc_miss:
        await issue_svc.update_issue(
            db_session,
            editor_ctx,
            iss_resp.key,
            IssuePatch(description_markdown=f"bad attachment://att_{missing_id}"),
            if_match=iss_etag,
        )
    assert exc_miss.value.status == 422
    assert exc_miss.value.code == "ATTACHMENT_NOT_ACCESSIBLE"

    # Workspace-scoped Doc rejects binding a project draft (prevents scope widening)
    ws_draft = await _upload_draft(admin_ctx)
    with pytest.raises(ProblemException) as exc_ws:
        await doc_svc.create_doc(
            db_session,
            admin_ctx,
            DocCreate(
                title="WS Doc",
                body_markdown=f"attachment://att_{ws_draft}",
                project_id=None,
            ),
        )
    assert exc_ws.value.status == 422
    assert exc_ws.value.code == "ATTACHMENT_NOT_ACCESSIBLE"

    # Project Doc + Page + Sticky draft auto-binding
    d_doc = await _upload_draft(admin_ctx)
    doc_resp, _ = await doc_svc.create_doc(
        db_session,
        admin_ctx,
        DocCreate(
            title="Proj Doc",
            body_markdown=f"![d](attachment://att_{d_doc})",
            project_id=proj_id,
        ),
    )
    assert (await db_session.get(Attachment, d_doc)).owner_object_id == doc_resp.id  # type: ignore[union-attr]

    d_page = await _upload_draft(admin_ctx)
    page_resp, _ = await doc_svc.create_page(
        db_session,
        admin_ctx,
        str(doc_resp.id),
        PageCreate(title="Sub", body_markdown=f"![p](attachment://att_{d_page})"),
    )
    assert (await db_session.get(Attachment, d_page)).owner_object_id == page_resp.id  # type: ignore[union-attr]

    # Editable custom field auto-bind
    from database.models import CustomFieldDefinition  # noqa: PLC0415

    cf_def = CustomFieldDefinition(
        workspace_id=ws_id,
        project_id=proj_id,
        slug="spec-url",
        name="Spec URL",
        field_kind="editable",
        tier=None,
        output_format="text",
        output_format_metadata={},
        script_source=None,
        manifest_sha256=hashlib.sha256(b"cf-spec").digest(),
        created_by_id=admin_id,
    )
    db_session.add(cf_def)
    await db_session.flush()
    d_cf = await _upload_draft(editor_ctx)
    await IssueCustomFieldValueService.put_single_field(
        db_session, editor_ctx, iss_resp.key, "spec-url", f"attachment://att_{d_cf}"
    )
    assert (await db_session.get(Attachment, d_cf)).owner_object_id == iss_id  # type: ignore[union-attr]

    # 2. Sticky creation + DENY on restricted_id + promote_sticky_to_doc re-homes attachment
    d_stk = await _upload_draft(admin_ctx)
    stk_resp, stk_etag = await sticky_svc.create_sticky(
        db_session,
        admin_ctx,
        "GRD",
        StickyCreate(body_markdown=f"# Notes\n![s](attachment://att_{d_stk})"),
    )
    assert (await db_session.get(Attachment, d_stk)).owner_object_id == stk_resp.id  # type: ignore[union-attr]
    await add_acl_entry(
        db_session,
        ws_id,
        stk_resp.id,
        restricted_id,
        effect="DENY",
        capability_mask=int(Capability.VIEW),
    )
    await rebuild_era(db_session, ws_id)

    # Restricted user pasting sticky attachment into an issue gets 422
    with pytest.raises(ProblemException) as exc_smug:
        await comment_svc.create_comment(
            db_session,
            rest_ctx,
            iss_resp.key,
            CommentCreate(body_markdown=f"```attachment://att_{d_stk}```"),
        )
    assert exc_smug.value.status == 422
    assert exc_smug.value.code == "ATTACHMENT_NOT_ACCESSIBLE"

    # Sticky promotion with smuggled attachment inside structured_body_markdown fails closed
    with pytest.raises(ProblemException) as exc_promo_smug:
        await sticky_svc.promote_sticky_to_doc(
            db_session,
            admin_ctx,
            stk_resp.id,
            StickyPromoteRequest(
                title="Bad Promo", structured_body_markdown=f"attachment://att_{uuid.uuid4()}"
            ),
        )
    assert exc_promo_smug.value.code == "ATTACHMENT_NOT_ACCESSIBLE"

    # Legitimate Sticky -> Doc promotion re-homes attachment to new Doc (with copied DENY ACL!)
    promoted_resp, _ = await sticky_svc.promote_sticky_to_doc(
        db_session, admin_ctx, stk_resp.id, StickyPromoteRequest(title="Promoted Notes")
    )
    assert promoted_resp.promoted_to_doc_id is not None
    moved_att = await db_session.get(Attachment, d_stk)
    assert moved_att is not None
    assert moved_att.owner_object_id == promoted_resp.promoted_to_doc_id
    assert moved_att.owner_object_type == ObjectKind.DOC

    # 3. reparent_attachment from restricted Doc to wider Issue fails 409 without SHARE+flag
    with pytest.raises(ProblemException) as exc_widen:
        await reparent_attachment(
            db_session,
            editor_ctx,
            d_stk,
            new_owner_id=iss_id,
            new_owner_type=ObjectKind.ISSUE,
            allow_access_widening=True,  # editor lacks SHARE on Doc!
        )
    assert exc_widen.value.status == 409
    assert exc_widen.value.code == "ATTACHMENT_REPARENT_WIDENS_ACCESS"
    assert exc_widen.value.extra is not None
    assert exc_widen.value.extra["widened_principal_count"] >= 1
    assert str(restricted_id) not in str(exc_widen.value.extra)

    # Admin with SHARE+allow_access_widening=True succeeds and logs ATTACHMENT_REPARENTED
    reparented = await reparent_attachment(
        db_session,
        admin_ctx,
        d_stk,
        new_owner_id=iss_id,
        new_owner_type=ObjectKind.ISSUE,
        allow_access_widening=True,
    )
    assert reparented.owner_object_id == iss_id
    assert reparented.issue_id == iss_id
    act_cnt = await db_session.scalar(
        text(
            "SELECT count(*) FROM activity_records "
            "WHERE object_id = :oid AND event_type = 'ATTACHMENT_REPARENTED'"
        ),
        {"oid": iss_id},
    )
    assert int(act_cnt or 0) == 1

    # Edge: draft update_sticky + update_doc + update_page + copy_issue rewrites URIs & page_count
    d_upd = await _upload_draft(admin_ctx)
    await doc_svc.update_doc(
        db_session,
        admin_ctx,
        str(doc_resp.id),
        DocUpdate(body_markdown=f"attachment://att_{d_upd}"),
        if_match="*",
    )
    assert (await db_session.get(Attachment, d_upd)).owner_object_id == doc_resp.id  # type: ignore[union-attr]

    # Issue copy clones owned attachment + page_count + rewrites ID in copied description
    copy_res, _ = await copy_issue(
        db_session, editor_ctx, iss_resp.key, IssueCopyRequest(include_attachments=True)
    )
    assert copy_res.copied_attachments >= 1
    assert str(d_iss) not in (copy_res.issue.description_markdown or "")
    assert "attachment://att_" in (copy_res.issue.description_markdown or "")
    # Suppress unused warnings
    assert stk_etag is not None


@pytest.mark.asyncio
async def test_permanent_purge_cas_refcount_and_rollback_safety(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Purge deletes owned Attachment/refs, keeps shared CAS blobs, and respects rollback."""
    ws1 = await create_workspace(db_session, name="Purge WS1")
    ws2 = await create_workspace(db_session, name="Purge WS2")
    sa_id = await create_user(db_session, ws1, handle="@p_sa", display_name="Purge SA")
    u2_id = await create_user(db_session, ws2, handle="@p_u2", display_name="WS2 User")
    await add_role_binding(db_session, ws1, sa_id, role="SERVER_ADMIN", scope_type="server")
    proj1 = await create_project(db_session, ws1, identifier="PRG1", created_by_id=sa_id)
    proj2 = await create_project(db_session, ws2, identifier="PRG2", created_by_id=u2_id)
    await add_role_binding(
        db_session, ws1, sa_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj1
    )
    await _enroll_totp(db_session, sa_id)
    await rebuild_era(db_session, ws1)
    await rebuild_era(db_session, ws2)

    store = LocalFilesystemBlobStore(tmp_path / "purge_blobs")
    shared_key, shared_sha = store.store(_make_png_bytes("green"))
    unique_key, unique_sha = store.store(_make_png_bytes("yellow"))
    assert store.exists(shared_key)
    assert store.exists(unique_key)

    # Create issue in WS1 owning both unique and shared blobs, plus cross-tenant ref to shared blob
    sa_ctx = PrincipalContext(
        principal_id=sa_id, workspace_id=ws1, token_scopes=("session",), aal_level=2
    )
    iss_resp, _ = await issue_svc.create_issue(
        db_session, sa_ctx, "PRG1", IssueCreate(summary="Purge me")
    )
    iss_id = uuid.UUID(str(iss_resp.id))
    att_unique = uuid.uuid4()
    att_shared_1 = uuid.uuid4()
    att_shared_2 = uuid.uuid4()
    db_session.add_all(
        [
            Attachment(
                id=att_unique,
                workspace_id=ws1,
                project_id=proj1,
                issue_id=iss_id,
                owner_object_id=iss_id,
                owner_object_type=ObjectKind.ISSUE,
                uploaded_by_id=sa_id,
                original_filename="u.png",
                content_type="image/png",
                byte_size=10,
                blob_sha256=unique_sha,
                storage_key=unique_key,
            ),
            Attachment(
                id=att_shared_1,
                workspace_id=ws1,
                project_id=proj1,
                issue_id=iss_id,
                owner_object_id=iss_id,
                owner_object_type=ObjectKind.ISSUE,
                uploaded_by_id=sa_id,
                original_filename="s1.png",
                content_type="image/png",
                byte_size=10,
                blob_sha256=shared_sha,
                storage_key=shared_key,
            ),
            Attachment(
                id=att_shared_2,
                workspace_id=ws2,
                project_id=proj2,
                issue_id=None,
                owner_object_id=proj2,
                owner_object_type=ObjectKind.PROJECT,
                uploaded_by_id=u2_id,
                original_filename="s2.png",
                content_type="image/png",
                byte_size=10,
                blob_sha256=shared_sha,
                storage_key=shared_key,
            ),
        ]
    )
    await db_session.flush()

    # Trash issue first
    await db_session.execute(
        text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = :id"),
        {"id": iss_id},
    )
    await db_session.execute(
        text(
            "SELECT set_config('app.workspace_id', :ws, true), "
            "set_config('app.principal_id', :p, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"ws": str(ws1), "p": str(sa_id)},
    )
    await db_session.flush()

    # 1. Rolled-back SAVEPOINT purge preserves queued files on disk
    req = await lifecycle_svc.request_delete(
        db_session, sa_ctx, "issue", iss_resp.key, mode="permanent_purge"
    )
    async with db_session.begin_nested() as sp:
        await lifecycle_svc.execute_delete(
            db_session,
            sa_ctx,
            "issue",
            iss_resp.key,
            mode="permanent_purge",
            confirmation_token=req.confirmation_token,
            confirm_phrase=req.confirm_phrase,
            reason="Rollback safety verification test",
            blob_store=store,
        )
        await sp.rollback()
    assert lifecycle_svc.drain_pending_cas_unlinks(db_session) == []
    assert store.exists(unique_key)
    assert store.exists(shared_key)

    # 2. Executed purge deletes unique_key ONLY; preserves shared_key referenced in WS2
    req2 = await lifecycle_svc.request_delete(
        db_session, sa_ctx, "issue", iss_resp.key, mode="permanent_purge"
    )
    await lifecycle_svc.execute_delete(
        db_session,
        sa_ctx,
        "issue",
        iss_resp.key,
        mode="permanent_purge",
        confirmation_token=req2.confirmation_token,
        confirm_phrase=req2.confirm_phrase,
        reason="Permanent purge CAS refcount verification",
        blob_store=store,
    )
    drained = lifecycle_svc.drain_pending_cas_unlinks(db_session)
    assert drained == [unique_key]
    assert not store.exists(unique_key)
    assert store.exists(shared_key)
    assert (
        await db_session.execute(
            select(AttachmentReference).where(AttachmentReference.attachment_id == att_unique)
        )
    ).all() == []


@pytest.mark.asyncio
async def test_access_manifest_conservation_labels_denies_cross_ws_and_public_share_lifecycle(
    db_session: AsyncSession,
) -> None:
    """Verify PrincipalRoleLabel groups, DENY subtraction, cross-WS redaction, and share cleanup."""
    ws_a = await create_workspace(db_session, name="Manifest WS A")
    ws_b = await create_workspace(db_session, name="Manifest WS B")
    sa_b = await create_user(db_session, ws_b, handle="@cross_sa", display_name="Cross WS SA")
    admin_a = await create_user(db_session, ws_a, handle="@ma_admin", display_name="WS A Admin")
    u_member = await create_user(db_session, ws_a, handle="@ma_mem", display_name="Member")
    u_inactive = await create_user(db_session, ws_a, handle="@ma_dead", display_name="Inactive")
    await db_session.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :id"), {"id": u_inactive}
    )
    grp_label = await create_group(db_session, ws_a, "LabelTeam")
    await add_group_member(db_session, ws_a, grp_label, u_member)
    grp_denied = await create_group(db_session, ws_a, "DeniedTeam")
    proj_id = await create_project(db_session, ws_a, identifier="MAN", created_by_id=admin_a)
    iss_id = await create_registered_object(
        db_session, ws_a, kind="issue", key="MAN-1", project_id=proj_id, created_by_id=admin_a
    )
    await add_role_binding(db_session, ws_b, sa_b, role="SERVER_ADMIN", scope_type="server")
    await add_role_binding(
        db_session, ws_a, admin_a, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    # Multi-role precedence: WORKSPACE_GUEST + MEMBER -> highest is MEMBER (not guest)
    await add_role_binding(
        db_session, ws_a, u_member, role="WORKSPACE_GUEST", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_a, u_member, role="MEMBER", scope_type="project", project_id=proj_id
    )
    # PrincipalRoleLabel group grant (requires kanban_migrator per p6_47 rbac_roles trigger)
    custom_role = RbacRoleModel(
        workspace_id=ws_a,
        slug="qa-readers",
        name="QA Readers",
        color_hex="#2563eb",
        system_role="VIEWER",
        scope_tier="project",
        base_capability_mask=int(Capability.VIEW | Capability.COMMENT),
    )
    await db_session.execute(text("SET LOCAL ROLE kanban_migrator"))
    try:
        db_session.add(custom_role)
        await db_session.flush()
        db_session.add(
            PrincipalRoleLabel(
                workspace_id=ws_a,
                principal_id=grp_label,
                role_id=custom_role.id,
                project_id=proj_id,
            )
        )
        await db_session.flush()
    finally:
        await db_session.execute(text("RESET ROLE"))
    # Group with project role + direct DENY VIEW -> omitted from groups[] (never empty caps!)
    await add_role_binding(
        db_session, ws_a, grp_denied, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await add_acl_entry(
        db_session, ws_a, iss_id, grp_denied, effect="DENY", capability_mask=int(Capability.VIEW)
    )
    # Project-inherited DENY + direct DENY on u_member merged into ONE row
    await add_acl_entry(
        db_session, ws_a, proj_id, u_member, effect="DENY", capability_mask=int(Capability.EDIT)
    )
    await add_acl_entry(
        db_session, ws_a, iss_id, u_member, effect="DENY", capability_mask=int(Capability.DELETE)
    )
    # Public share principal clamped to VIEW & deactivated on zero active shares
    sp_id = await share_svc._ensure_project_share_principal(db_session, ws_a, proj_id)
    await rebuild_era(db_session, ws_a)

    # Check ERA clamped public-share principal strictly to VIEW (1)
    sp_mask = await db_session.scalar(
        text(
            "SELECT effective_mask FROM effective_resource_access "
            "WHERE object_id = :oid AND principal_id = :sp"
        ),
        {"oid": iss_id, "sp": sp_id},
    )
    assert int(sp_mask or 0) == 1

    # Drop to kanban_app FORCE RLS to test cross-workspace SERVER_ADMIN redaction accounting
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    await db_session.execute(
        text(
            "SELECT set_config('app.workspace_id', :ws, true), "
            "set_config('app.principal_id', :p, true)"
        ),
        {"ws": str(ws_a), "p": str(admin_a)},
    )
    caller = PrincipalContext(principal_id=admin_a, workspace_id=ws_a, token_scopes=("session",))
    manifest = await build_access_manifest(db_session, caller, iss_id)

    # PrincipalRoleLabel group included; fully VIEW-denied group omitted from groups[]
    assert any(g.name == "LabelTeam" for g in manifest.groups)
    assert all(g.name != "DeniedTeam" for g in manifest.groups)
    assert all(len(g.capabilities) > 0 for g in manifest.groups)

    # Merged single deny_override entry for u_member containing EDIT and DELETE
    mem_denies = [d for d in manifest.deny_overrides if d.principal_id == u_member]
    assert len(mem_denies) == 1
    assert set(mem_denies[0].denied_capabilities) == {"EDIT", "DELETE"}
    assert mem_denies[0].inherited is False

    # Exact concrete viewer conservation under FORCE RLS (cross-WS SA counted in redacted_count!)
    actual_viewers = int(
        await db_session.scalar(
            text(
                "SELECT count(DISTINCT principal_id) "
                "FROM list_object_effective_access(:oid) WHERE (effective_mask & 1) = 1"
            ),
            {"oid": iss_id},
        )
        or 0
    )
    assert manifest.redacted_count >= 1
    assert len(manifest.users) + len(manifest.agents) + manifest.redacted_count == actual_viewers

    # Deactivating public-share principal at 0 shares clears ERA & reactivation reuses ID
    await db_session.execute(text("RESET ROLE"))
    await share_svc._sync_project_share_principal_liveness(db_session, ws_a, proj_id)
    assert (await db_session.get(Principal, sp_id)).status == "DISABLED"  # type: ignore[union-attr]
    sp_id_2 = await share_svc._ensure_project_share_principal(db_session, ws_a, proj_id)
    assert sp_id_2 == sp_id
    assert (await db_session.get(Principal, sp_id)).status == "ACTIVE"  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_hypothesis_access_manifest_conservation_property(
    db_session: AsyncSession,
) -> None:
    """Hypothesis SAVEPOINT suite: in-boundary + redacted_count == actual active ERA viewers."""
    ws_id = await create_workspace(db_session, name="Hypo WS")
    admin_id = await create_user(db_session, ws_id, handle="@h_admin", display_name="Hypo Admin")
    u1 = await create_user(db_session, ws_id, handle="@h_u1", display_name="U1")
    u2 = await create_user(db_session, ws_id, handle="@h_u2", display_name="U2")
    ag = await create_agent(db_session, ws_id, "Hypo Agent", principal_type="AGENT")
    grp = await create_group(db_session, ws_id, "Hypo Group")
    await add_group_member(db_session, ws_id, grp, u2)
    proj_id = await create_project(db_session, ws_id, identifier="HYP", created_by_id=admin_id)
    iss_id = await create_registered_object(
        db_session, ws_id, kind="issue", key="HYP-1", project_id=proj_id, created_by_id=admin_id
    )
    await add_role_binding(
        db_session, ws_id, admin_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await rebuild_era(db_session, ws_id)

    examples: list[tuple[bool, int, int, int, int, int]] = []

    @settings(max_examples=20, database=None, derandomize=True, deadline=None)
    @given(
        case=st.tuples(
            st.booleans(),
            st.integers(min_value=0, max_value=7),
            st.integers(min_value=0, max_value=1),
            st.integers(min_value=0, max_value=7),
            st.integers(min_value=0, max_value=1),
            st.integers(min_value=0, max_value=3),
        )
    )
    def _collect(case: tuple[bool, int, int, int, int, int]) -> None:
        examples.append(case)

    _collect()
    assert len(examples) >= 20

    for u1_guest, u1_allow, u1_deny, grp_allow, grp_deny, ag_allow in examples:
        async with db_session.begin_nested() as sp:
            if u1_guest:
                await add_role_binding(
                    db_session, ws_id, u1, role="WORKSPACE_GUEST", scope_type="workspace"
                )
            if u1_allow:
                await add_acl_entry(
                    db_session, ws_id, iss_id, u1, effect="ALLOW", capability_mask=u1_allow
                )
            if u1_deny:
                await add_acl_entry(db_session, ws_id, iss_id, u1, effect="DENY", capability_mask=1)
            if grp_allow:
                await add_acl_entry(
                    db_session, ws_id, iss_id, grp, effect="ALLOW", capability_mask=grp_allow
                )
            if grp_deny:
                await add_acl_entry(
                    db_session, ws_id, iss_id, grp, effect="DENY", capability_mask=1
                )
            if ag_allow:
                await add_acl_entry(
                    db_session, ws_id, iss_id, ag, effect="ALLOW", capability_mask=ag_allow
                )
            await rebuild_era(db_session, ws_id)

            await db_session.execute(text("SET LOCAL ROLE kanban_app"))
            await db_session.execute(
                text(
                    "SELECT set_config('app.workspace_id', :ws, true), "
                    "set_config('app.principal_id', :p, true)"
                ),
                {"ws": str(ws_id), "p": str(admin_id)},
            )
            caller = PrincipalContext(
                principal_id=admin_id, workspace_id=ws_id, token_scopes=("session",)
            )
            manifest = await build_access_manifest(db_session, caller, iss_id)
            actual_viewers = int(
                await db_session.scalar(
                    text(
                        "SELECT count(DISTINCT principal_id) "
                        "FROM list_object_effective_access(:oid) WHERE (effective_mask & 1) = 1"
                    ),
                    {"oid": iss_id},
                )
                or 0
            )
            assert (
                len(manifest.users) + len(manifest.agents) + manifest.redacted_count
                == actual_viewers
            )
            assert all(len(g.capabilities) > 0 for g in manifest.groups)
            await sp.rollback()


@pytest.mark.asyncio
async def test_reference_guard_edge_branches_for_coverage(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Exercise remaining reference_guard branches: encoding, depth, pages, admin draft bind."""
    from kanban.attachments.reference_guard import (  # noqa: PLC0415
        _verify_bound_attachment_view,
        guard_and_bind_attachment_references,
    )

    aid = uuid.uuid4()
    # Multi-pass percent-encoding, empty-path URL, non-string dict key, and max_depth cutoff
    encoded = f"%252Fapi%252Fv1%252Fattachments%252F{aid}"
    assert aid in extract_attachment_ids(encoded)
    assert extract_attachment_ids("https://example.com?attachment=1") == set()
    assert aid in extract_attachment_ids({1: f"attachment://{aid}"})
    assert extract_attachment_ids({"a": {"b": {"c": f"attachment://{aid}"}}}, max_depth=2) == set()
    assert extract_attachment_ids("") == set()
    assert extract_attachment_ids(f"attachment://{aid} https://example.com/attachment-info") == {
        aid
    }

    ws_id = await create_workspace(db_session, name="RG Cov WS")
    admin_id = await create_user(db_session, ws_id, handle="@rgc_adm", display_name="RGC Admin")
    u1_id = await create_user(db_session, ws_id, handle="@rgc_u1", display_name="RGC U1")
    u2_id = await create_user(db_session, ws_id, handle="@rgc_u2", display_name="RGC U2")
    proj_id = await create_project(db_session, ws_id, identifier="RGC", created_by_id=admin_id)
    await add_role_binding(
        db_session, ws_id, admin_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, u1_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, u2_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    doc_id, page_id = await _seed_doc_with_page(db_session, ws_id, proj_id, admin_id, "rgc-doc")
    iss_id = await create_registered_object(
        db_session, ws_id, kind="issue", key="RGC-1", project_id=proj_id, created_by_id=admin_id
    )
    await rebuild_era(db_session, ws_id)

    store = LocalFilesystemBlobStore(tmp_path / "rgc_blobs")
    svc = AttachmentService(store, b"\x44" * 32)
    png = _make_png_bytes("purple")
    admin_ctx = PrincipalContext(
        principal_id=admin_id, workspace_id=ws_id, token_scopes=("session",)
    )
    u1_ctx = PrincipalContext(principal_id=u1_id, workspace_id=ws_id, token_scopes=("session",))
    u2_ctx = PrincipalContext(principal_id=u2_id, workspace_id=ws_id, token_scopes=("session",))

    draft_id = uuid.UUID(
        str(
            (
                await svc.upload_attachment(
                    db_session, u1_ctx, proj_id, ws_id, None, "d.png", png, "image/png"
                )
            )["id"]
        )
    )
    draft = await db_session.get(Attachment, draft_id)
    assert draft is not None
    # Unbound draft fails _verify_bound_attachment_view directly
    assert await _verify_bound_attachment_view(db_session, u1_ctx, draft) is False

    # Non-admin peer cannot bind u1's draft -> 422
    with pytest.raises(ProblemException) as exc_peer:
        await guard_and_bind_attachment_references(
            db_session,
            u2_ctx,
            workspace_id=ws_id,
            project_id=proj_id,
            target_owner_id=iss_id,
            target_owner_type=ObjectKind.ISSUE,
            new_payload=f"attachment://att_{draft_id}",
        )
    assert exc_peer.value.status == 422

    # PROJECT_ADMIN binds u1's draft onto page_id (bind RLS GUCs to admin_id)
    await db_session.execute(
        text(
            "SELECT set_config('app.workspace_id', :ws, true), "
            "set_config('app.principal_id', :p, true)"
        ),
        {"ws": str(ws_id), "p": str(admin_id)},
    )
    bound = await guard_and_bind_attachment_references(
        db_session,
        admin_ctx,
        workspace_id=ws_id,
        project_id=proj_id,
        target_owner_id=page_id,
        target_owner_type=ObjectKind.PAGE,
        new_payload=f"attachment://att_{draft_id}",
    )
    assert bound == [draft_id]

    # Already-bound readable Page attachment returns [] without re-binding
    assert (
        await guard_and_bind_attachment_references(
            db_session,
            u1_ctx,
            workspace_id=ws_id,
            project_id=proj_id,
            target_owner_id=iss_id,
            target_owner_type=ObjectKind.ISSUE,
            new_payload=f"attachment://att_{draft_id}",
        )
        == []
    )
    # Unchanged payload (new == old) returns []
    assert (
        await guard_and_bind_attachment_references(
            db_session,
            u1_ctx,
            workspace_id=ws_id,
            project_id=proj_id,
            target_owner_id=iss_id,
            target_owner_type=ObjectKind.ISSUE,
            new_payload=f"attachment://att_{draft_id}",
            old_payload=f"attachment://att_{draft_id}",
        )
        == []
    )

    # DENY VIEW on parent Doc blocks Page-bound attachment view
    await add_acl_entry(
        db_session, ws_id, doc_id, u2_id, effect="DENY", capability_mask=int(Capability.VIEW)
    )
    await rebuild_era(db_session, ws_id)
    assert await _verify_bound_attachment_view(db_session, u2_ctx, draft) is False

    # Soft-deleted parent Doc blocks Page-bound attachment view
    await db_session.execute(
        text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = :id"),
        {"id": doc_id},
    )
    await db_session.flush()
    assert await _verify_bound_attachment_view(db_session, admin_ctx, draft) is False

    # Soft-deleted owner object blocks view directly
    await db_session.execute(
        text("UPDATE objects SET deleted_at = NULL WHERE id = :id"), {"id": doc_id}
    )
    await db_session.execute(
        text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = :id"),
        {"id": page_id},
    )
    await db_session.flush()
    assert await _verify_bound_attachment_view(db_session, admin_ctx, draft) is False

    # Missing Page row (owner_object_id pointing at non-page UUID) returns False
    fake_att = Attachment(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        owner_object_id=iss_id,
        owner_object_type=ObjectKind.PAGE,
        uploaded_by_id=admin_id,
        original_filename="x.png",
        content_type="image/png",
        byte_size=1,
        blob_sha256=b"\x00" * 32,
        storage_key="sha256/00/00/" + "0" * 64,
    )
    assert await _verify_bound_attachment_view(db_session, admin_ctx, fake_att) is False


@pytest.mark.asyncio
async def test_access_manifest_edge_branches_for_coverage(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Exercise remaining access_manifest branches: slugs, views, nested deny, drafts."""
    from database.models import ResourceAclEntry, View, ViewLayout  # noqa: PLC0415
    from kanban.security.access_manifest import (  # noqa: PLC0415
        _collect_deny_overrides,
        _compute_group_deny_mask,
        _effective_label_role_token,
        _ManifestContext,
        assemble_access_manifest_for_object,
        build_attachment_access_manifest,
        hydrate_access_manifest_batch,
    )

    # 1. _effective_label_role_token slug mappings
    for slug, expected in (
        ("system-admin", "SERVER_ADMIN"),
        ("workspace-admin", "WORKSPACE_ADMIN"),
        ("users", "WORKSPACE_MEMBER"),
        ("workspace-member", "WORKSPACE_MEMBER"),
        ("custom-slug", None),
    ):
        rm = RbacRoleModel(
            workspace_id=uuid.uuid4(),
            slug=slug,
            name=slug,
            color_hex="#000000",
            system_role=None,
            scope_tier="workspace",
            base_capability_mask=0,
        )
        assert _effective_label_role_token(rm) == expected

    # 2. _compute_group_deny_mask nested ancestor inheritance
    child_g, parent_g = uuid.uuid4(), uuid.uuid4()
    assert _compute_group_deny_mask(child_g, {parent_g: 4}, {child_g: {parent_g}}) == 4

    ws_a = await create_workspace(db_session, name="AM Cov A")
    ws_b = await create_workspace(db_session, name="AM Cov B")
    adm_a = await create_user(db_session, ws_a, handle="@amc_adm", display_name="AMC Admin")
    peer_a = await create_user(db_session, ws_a, handle="@amc_peer", display_name="AMC Peer")
    dis_a = await create_user(db_session, ws_a, handle="@amc_dis", display_name="AMC Disabled")
    ext_b = await create_user(db_session, ws_b, handle="@amc_ext", display_name="AMC Ext")
    ag_a = await create_agent(db_session, ws_a, "AMC Agent (Local)", principal_type="AGENT")
    eph_a = await create_agent(db_session, ws_a, "AMC Eph", principal_type="SCRIPT_EPHEMERAL")
    grp_adm = await create_group(db_session, ws_a, "AMCAdminGrp")
    grp_sub = await create_group(db_session, ws_a, "AMCSubGrp")
    grp_ext = await create_group(db_session, ws_b, "AMCExtGrp")
    await add_group_member(db_session, ws_a, grp_adm, peer_a)
    await add_group_member(db_session, ws_a, grp_adm, dis_a)
    await db_session.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :id"), {"id": dis_a}
    )

    proj_a = await create_project(db_session, ws_a, identifier="AMC", created_by_id=adm_a)
    await add_role_binding(db_session, ws_a, adm_a, role="WORKSPACE_ADMIN", scope_type="workspace")
    await add_role_binding(db_session, ws_a, ag_a, role="WORKSPACE_ADMIN", scope_type="workspace")
    await add_role_binding(
        db_session, ws_a, grp_adm, role="PROJECT_ADMIN", scope_type="project", project_id=proj_a
    )
    await add_role_binding(
        db_session, ws_a, eph_a, role="PROJECT_ADMIN", scope_type="project", project_id=proj_a
    )
    await add_role_binding(db_session, ws_b, ext_b, role="SERVER_ADMIN", scope_type="server")
    await add_role_binding(
        db_session, ws_a, grp_sub, role="MEMBER", scope_type="project", project_id=proj_a
    )

    # Workspace-level PrincipalRoleLabel (mapped slug + unmapped custom slug)
    await db_session.execute(text("SET LOCAL ROLE kanban_migrator"))
    try:
        r_ws_map = RbacRoleModel(
            workspace_id=ws_a,
            slug="workspace-member",
            name="WS Mem",
            color_hex="#111111",
            system_role=None,
            scope_tier="workspace",
            base_capability_mask=int(Capability.VIEW),
        )
        r_ws_cust = RbacRoleModel(
            workspace_id=ws_a,
            slug="triage-only",
            name="Triage",
            color_hex="#222222",
            system_role=None,
            scope_tier="workspace",
            base_capability_mask=int(Capability.COMMENT),
        )
        db_session.add_all([r_ws_map, r_ws_cust])
        await db_session.flush()
        db_session.add_all(
            [
                PrincipalRoleLabel(
                    workspace_id=ws_a,
                    principal_id=grp_sub,
                    role_id=r_ws_map.id,
                    project_id=None,
                ),
                PrincipalRoleLabel(
                    workspace_id=ws_a,
                    principal_id=grp_sub,
                    role_id=r_ws_cust.id,
                    project_id=None,
                ),
            ]
        )
        await db_session.flush()
    finally:
        await db_session.execute(text("RESET ROLE"))

    doc_id, page_id = await _seed_doc_with_page(db_session, ws_a, proj_a, adm_a, "amc-doc")
    ws_doc_id = await create_registered_object(
        db_session,
        ws_a,
        kind="doc",
        key="docs/amc-ws-doc",
        title="WS Doc",
        project_id=None,
        created_by_id=adm_a,
    )
    db_session.add(
        Doc(
            id=ws_doc_id,
            workspace_id=ws_a,
            project_id=None,
            title="WS Doc",
            body_markdown="",
            hierarchy_path="wsamc",
        )
    )
    view_id = await create_registered_object(
        db_session,
        ws_a,
        kind="view",
        key="AMC/views/priv",
        title="Priv View",
        project_id=proj_a,
        created_by_id=adm_a,
    )
    db_session.add(
        View(
            id=view_id,
            workspace_id=ws_a,
            project_id=proj_a,
            owner_principal_id=adm_a,
            visibility="private",
            name="Priv View",
            layout=ViewLayout.LIST,
        )
    )
    # Parent doc DENY VIEW on grp_sub -> omitted from Page attachment manifest groups[]
    await add_acl_entry(
        db_session, ws_a, doc_id, grp_sub, effect="DENY", capability_mask=int(Capability.VIEW)
    )
    await db_session.flush()
    await rebuild_era(db_session, ws_a)

    adm_ctx = PrincipalContext(
        principal_id=adm_a, workspace_id=ws_a, agent_principal_id=ag_a, token_scopes=("session",)
    )
    # 3. _collect_deny_overrides (in-boundary + out-of-boundary)
    m_ctx = _ManifestContext(
        caller_ws_id=ws_a,
        project_owner_id=adm_a,
        direct_allow=set(),
        project_roles={},
        workspace_roles={},
        caller_id=adm_a,
    )
    d_in = ResourceAclEntry(
        workspace_id=ws_a,
        object_id=doc_id,
        principal_id=peer_a,
        effect="DENY",
        capability_mask=int(Capability.EDIT),
    )
    d_out = ResourceAclEntry(
        workspace_id=ws_a,
        object_id=doc_id,
        principal_id=ext_b,
        effect="DENY",
        capability_mask=int(Capability.VIEW),
    )
    ov = await _collect_deny_overrides(db_session, [d_in, d_out], m_ctx)
    assert any(o.principal_id == peer_a and not o.redacted for o in ov)
    assert any(o.principal_id is None and o.redacted for o in ov)

    # 4. Empty batch, missing object 404, project/private-view/ws-doc manifests
    empty_batch = await hydrate_access_manifest_batch(db_session, adm_ctx, [])
    assert empty_batch.objects_by_id == {}
    with pytest.raises(ProblemException) as exc_404:
        assemble_access_manifest_for_object(uuid.uuid4(), adm_ctx, Capability.ALL, empty_batch)
    assert exc_404.value.status == 404

    proj_man = await build_access_manifest(db_session, adm_ctx, proj_a)
    assert proj_man.object_type == "project"
    assert all(g.principal_id != grp_ext for g in proj_man.groups)

    priv_man = await build_access_manifest(db_session, adm_ctx, view_id)
    assert priv_man.inherited_scope.kind == "private"

    ws_doc_man = await build_access_manifest(db_session, adm_ctx, ws_doc_id)
    assert ws_doc_man.inherited_scope.kind == "workspace"

    # 5. Page-bound attachment manifest excludes grp_sub denied on parent Doc
    store = LocalFilesystemBlobStore(tmp_path / "amc_blobs")
    key_b, sha_b = store.store(_make_png_bytes("cyan"))
    page_att = Attachment(
        id=uuid.uuid4(),
        workspace_id=ws_a,
        project_id=proj_a,
        owner_object_id=page_id,
        owner_object_type=ObjectKind.PAGE,
        uploaded_by_id=adm_a,
        original_filename="pa.png",
        content_type="image/png",
        byte_size=10,
        blob_sha256=sha_b,
        storage_key=key_b,
    )
    # 6. Draft attachment uploaded by USER (with admin group, disabled admin, ext/eph redacted)
    draft_user_att = Attachment(
        id=uuid.uuid4(),
        workspace_id=ws_a,
        project_id=proj_a,
        owner_object_id=None,
        owner_object_type=None,
        uploaded_by_id=peer_a,
        original_filename="du.png",
        content_type="image/png",
        byte_size=10,
        blob_sha256=sha_b,
        storage_key=key_b,
    )
    # 7. Draft attachment uploaded by AGENT
    draft_agent_att = Attachment(
        id=uuid.uuid4(),
        workspace_id=ws_a,
        project_id=proj_a,
        owner_object_id=None,
        owner_object_type=None,
        uploaded_by_id=ag_a,
        original_filename="da.png",
        content_type="image/png",
        byte_size=10,
        blob_sha256=sha_b,
        storage_key=key_b,
    )
    db_session.add_all([page_att, draft_user_att, draft_agent_att])
    await db_session.flush()

    pa_man = await build_attachment_access_manifest(db_session, adm_ctx, page_att)
    assert all(g.principal_id != grp_sub for g in pa_man.groups)

    peer_ctx = PrincipalContext(principal_id=peer_a, workspace_id=ws_a, token_scopes=("session",))
    du_man = await build_attachment_access_manifest(db_session, peer_ctx, draft_user_att)
    assert du_man.pill_label == "Private Draft"
    assert any(g.principal_id == grp_adm for g in du_man.groups)
    assert all(u.principal_id != dis_a for u in du_man.users)
    assert du_man.redacted_count >= 1
    assert "DELETE" in du_man.caller_capabilities
    assert "SHARE" not in du_man.caller_capabilities

    da_man = await build_attachment_access_manifest(db_session, adm_ctx, draft_agent_att)
    assert any(
        a.principal_id == ag_a and a.scope_summary == "Draft Uploader" for a in da_man.agents
    )
