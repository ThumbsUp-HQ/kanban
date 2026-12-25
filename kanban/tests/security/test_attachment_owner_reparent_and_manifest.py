# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: PLR0913, PLR0915, SLF001
"""Security regression & Hypothesis tests for KAN-862 (attachment owner, reparent, manifest)."""

from __future__ import annotations

import hashlib
import io
import logging
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from PIL import Image
from sqlalchemy import select, text
from starlette.requests import Request

from database.models import (
    Attachment,
    AttachmentReference,
    CustomFieldDefinition,
    Doc,
    Issue,
    IssueCustomFieldValue,
    ObjectKind,
    Page,
    Principal,
    PrincipalRoleLabel,
    Project,
    RbacRoleModel,
    Sticky,
)
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1 import attachments as attachments_api
from kanban.api.v1.schemas.comments import CommentCreate
from kanban.api.v1.schemas.docs import DocCreate, DocUpdate, PageCreate, PageUpdate
from kanban.api.v1.schemas.issue_copy import IssueCopyRequest
from kanban.api.v1.schemas.issues import IssueCreate, IssuePatch
from kanban.api.v1.schemas.public_share import PublicShareCreateRequest
from kanban.api.v1.schemas.stickies import StickyCreate, StickyPromoteRequest
from kanban.attachments.reference_guard import (
    extract_attachment_ids,
)
from kanban.attachments.service import (
    AttachmentService,
    reparent_attachment,
    require_attachment_view,
)
from kanban.attachments.sniff import MAX_ATTACHMENT_BYTES
from kanban.attachments.storage import (
    BlobStorageError,
    LocalFilesystemBlobStore,
    acquire_cas_storage_key_locks,
    compute_storage_key,
)
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.custom_fields.values_service import IssueCustomFieldValueService
from kanban.issues.workpad_service import put_issue_workpad
from kanban.security.access_manifest import (
    _load_draft_admin_principals,
    build_access_manifest,
    build_attachment_access_manifest,
    hydrate_access_manifest_batch,
)
from kanban.security.envelope import StaticKekProvider
from kanban.security.keys import KeyMaterial
from kanban.security.lemmas.primitives import CredentialBoundary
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

    # Admin with SHARE but allow_access_widening=False fails 409 ATTACHMENT_REPARENT_WIDENS_ACCESS
    with pytest.raises(ProblemException) as exc_flag_false:
        await reparent_attachment(
            db_session,
            admin_ctx,
            d_stk,
            new_owner_id=iss_id,
            new_owner_type=ObjectKind.ISSUE,
            allow_access_widening=False,
        )
    assert exc_flag_false.value.status == 409
    assert exc_flag_false.value.code == "ATTACHMENT_REPARENT_WIDENS_ACCESS"
    assert exc_flag_false.value.extra is not None
    assert exc_flag_false.value.extra["widened_principal_count"] >= 1
    assert str(restricted_id) not in str(exc_flag_false.value.extra)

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


@pytest.mark.asyncio
async def test_promote_sticky_to_doc_survives_sticky_purge(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Re-parented Sticky attachment survives source Sticky soft-delete and permanent purge."""
    ws_id = await create_workspace(db_session, name="Promo Purge WS")
    sa_id = await create_user(db_session, ws_id, handle="@pp_sa", display_name="Promo SA")
    await add_role_binding(db_session, ws_id, sa_id, role="SERVER_ADMIN", scope_type="server")
    proj_id = await create_project(
        db_session, ws_id, identifier="PPRG", name="Promo Purge Proj", created_by_id=sa_id
    )
    await add_role_binding(
        db_session, ws_id, sa_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await _enroll_totp(db_session, sa_id)
    await rebuild_era(db_session, ws_id)

    store = LocalFilesystemBlobStore(tmp_path / "promo_purge_blobs")
    svc = AttachmentService(store, b"\x33" * 32)
    sa_ctx = PrincipalContext(
        principal_id=sa_id, workspace_id=ws_id, token_scopes=("session",), aal_level=2
    )
    up = await svc.upload_attachment(
        db_session,
        sa_ctx,
        proj_id,
        ws_id,
        None,
        "sticky-note.png",
        _make_png_bytes("purple"),
        "image/png",
    )
    att_id = uuid.UUID(str(up["id"]))
    att_row = await db_session.get(Attachment, att_id)
    assert att_row is not None
    storage_key = att_row.storage_key
    assert store.exists(storage_key)

    stk_resp, _ = await sticky_svc.create_sticky(
        db_session,
        sa_ctx,
        "PPRG",
        StickyCreate(body_markdown=f"Keep this ![n](attachment://att_{att_id})"),
    )
    promoted_resp, _ = await sticky_svc.promote_sticky_to_doc(
        db_session, sa_ctx, stk_resp.id, StickyPromoteRequest(title="Promoted Doc Survival")
    )
    doc_id = promoted_resp.promoted_to_doc_id
    assert doc_id is not None

    # Soft-delete and permanently purge the source Sticky
    await db_session.execute(
        text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = :id"),
        {"id": stk_resp.id},
    )
    await db_session.execute(
        text(
            "SELECT set_config('app.workspace_id', :ws, true), "
            "set_config('app.principal_id', :p, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"ws": str(ws_id), "p": str(sa_id)},
    )
    await db_session.flush()
    req = await lifecycle_svc.request_delete(
        db_session, sa_ctx, "sticky", str(stk_resp.id), mode="permanent_purge"
    )
    await lifecycle_svc.execute_delete(
        db_session,
        sa_ctx,
        "sticky",
        str(stk_resp.id),
        mode="permanent_purge",
        confirmation_token=req.confirmation_token,
        confirm_phrase=req.confirm_phrase,
        reason="Verify promoted Doc attachment survives Sticky purge",
        blob_store=store,
    )
    assert lifecycle_svc.drain_pending_cas_unlinks(db_session) == []
    assert store.exists(storage_key)
    assert await db_session.get(Sticky, stk_resp.id) is None

    surviving_att = await db_session.get(Attachment, att_id)
    assert surviving_att is not None
    assert surviving_att.owner_object_id == doc_id
    assert surviving_att.owner_object_type == ObjectKind.DOC
    await require_attachment_view(db_session, sa_ctx, surviving_att)


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_private_doc_attachment_smuggled_into_public_shared_issue_returns_422_and_404(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Private Doc attachment smuggled into public-shared Issue gets 422 and anon 404."""
    _setup_api_state(api_env, tmp_path)
    admin = await make_user("ps_smug_admin", workspace_role="WORKSPACE_ADMIN")
    restricted = await make_user("ps_smug_rest", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project(
        "PSMG",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", restricted: "MEMBER"},
    )
    doc_id, _ = await _seed_doc_with_page(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, "private-smug-doc"
    )
    png_bytes = _make_png_bytes("navy")
    att_doc_key, att_doc_sha = compute_storage_key(png_bytes)
    store = api_env.client._transport.app.state.attachment_blob_store  # type: ignore[attr-defined]
    store.store(png_bytes)
    doc_att_id = uuid.uuid4()
    api_env.seed.add(
        Attachment(
            id=doc_att_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_object_id=doc_id,
            owner_object_type=ObjectKind.DOC,
            uploaded_by_id=admin.id,
            original_filename="private.png",
            content_type="image/png",
            byte_size=len(png_bytes),
            blob_sha256=att_doc_sha,
            storage_key=att_doc_key,
        )
    )
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        doc_id,
        restricted.id,
        effect="DENY",
        capability_mask=int(Capability.VIEW),
    )
    await _enroll_totp(api_env.seed, admin.id)
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # 1. Create a real project public share (enable issues/board + attachments + comments)
    share_resp = await as_principal(admin, aal_level=2).post(
        "/api/v1/projects/PSMG/public-shares",
        json={
            "name": "Public Smuggle Audit",
            "shared_views": ["board", "list"],
            "default_view": "board",
            "metadata_policy": {
                "show_descriptions": True,
                "show_fields": True,
                "show_assignees": False,
                "show_comments": True,
                "show_reactions": False,
                "show_history": False,
                "show_attachments": True,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert share_resp.status_code == 201, share_resp.text
    share_token = share_resp.json()["share_path"].rstrip("/").rsplit("/", 1)[-1]

    # 2. Upload an attachment owned by a public-shared Issue (via create_issue API)
    admin_client = as_principal(admin)
    iss_resp = await admin_client.post(
        "/api/v1/projects/PSMG/issues",
        json={"summary": "Public Issue"},
    )
    assert iss_resp.status_code == 201, iss_resp.text
    iss_key = iss_resp.json()["key"]
    iss_id = uuid.UUID(iss_resp.json()["id"])

    up_iss = await admin_client.post(
        f"/api/v1/projects/PSMG/attachments?issue_id={iss_id}",
        files={"file": ("public-ok.png", png_bytes, "image/png")},
    )
    assert up_iss.status_code == 201, up_iss.text
    iss_att_id = up_iss.json()["id"]
    patch_iss = await admin_client.patch(
        f"/api/v1/issues/{iss_key}",
        json={"description_markdown": f"Public diagram ![ok](attachment://att_{iss_att_id})"},
        headers={"If-Match": iss_resp.json()["etag"]},
    )
    assert patch_iss.status_code == 200, patch_iss.text

    # 3. Restricted user pasting private Doc attachment into shared Issue gets 422
    bad_comment = await as_principal(restricted).post(
        f"/api/v1/issues/{iss_key}/comments",
        json={"body_markdown": f"Leak attempt ![x](attachment://att_{doc_att_id})"},
    )
    assert bad_comment.status_code == 422, bad_comment.text
    assert bad_comment.json()["code"] == "ATTACHMENT_NOT_ACCESSIBLE"

    # 4. Even if a reference row is forced directly in DB, anonymous public share returns 404
    api_env.seed.add(
        AttachmentReference(
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            attachment_id=doc_att_id,
            source_type="issue",
            source_id=iss_id,
        )
    )
    await api_env.seed.commit()
    anon_bad = await api_env.client.get(
        f"/api/v1/public/shares/{share_token}/attachments/{doc_att_id}"
    )
    assert anon_bad.status_code == 404

    # 5. Legitimate attachment owned by the exposed Issue returns 200 anonymously
    anon_ok = await api_env.client.get(
        f"/api/v1/public/shares/{share_token}/attachments/{iss_att_id}"
    )
    assert anon_ok.status_code == 200, anon_ok.text


@pytest.mark.asyncio
async def test_permanent_purge_project_icon_doc_page_sticky_and_cas_error_logging(
    db_session: AsyncSession,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Project purge unlinks icon (incl. deduped att); doc/sticky purge; CAS locks & error log."""
    ws1 = await create_workspace(db_session, name="ProjPurge WS1")
    ws2 = await create_workspace(db_session, name="ProjPurge WS2")
    sa_id = await create_user(db_session, ws1, handle="@ppj_sa", display_name="PPJ SA")
    u2_id = await create_user(db_session, ws2, handle="@ppj_u2", display_name="PPJ U2")
    await add_role_binding(db_session, ws1, sa_id, role="SERVER_ADMIN", scope_type="server")
    proj_del = await create_project(db_session, ws1, identifier="PDEL", created_by_id=sa_id)
    proj_keep = await create_project(db_session, ws1, identifier="PKEEP", created_by_id=sa_id)
    proj_ws2 = await create_project(db_session, ws2, identifier="PWS2", created_by_id=u2_id)
    for pid in (proj_del, proj_keep):
        await add_role_binding(
            db_session, ws1, sa_id, role="PROJECT_ADMIN", scope_type="project", project_id=pid
        )
    await _enroll_totp(db_session, sa_id)
    await rebuild_era(db_session, ws1)
    await rebuild_era(db_session, ws2)

    store = LocalFilesystemBlobStore(tmp_path / "proj_purge_blobs")
    icon_key, icon_sha = store.store(_make_png_bytes("teal"))
    shared_key, shared_sha = store.store(_make_png_bytes("orange"))
    doc_key, doc_sha = store.store(_make_png_bytes("lime"))
    page_key, page_sha = store.store(_make_png_bytes("gray"))
    stk_key, stk_sha = store.store(_make_png_bytes("pink"))

    # Assign icon_storage_key on proj_del AND deduplicate an attachment onto the same key
    proj_del_obj = await db_session.get(Project, proj_del)
    assert proj_del_obj is not None
    proj_del_obj.icon_type = "image"
    proj_del_obj.icon_storage_key = icon_key
    proj_del_obj.icon_content_type = "image/png"
    proj_del_obj.icon_sha256 = icon_sha

    # Seed doc + child page + sticky in proj_keep
    doc_id, page_id = await _seed_doc_with_page(db_session, ws1, proj_keep, sa_id, "purge-doc")
    stk_id = await create_registered_object(
        db_session,
        ws1,
        kind="sticky",
        key="PKEEP/stickies/purge-s",
        project_id=proj_keep,
        created_by_id=sa_id,
    )
    db_session.add(
        Sticky(id=stk_id, workspace_id=ws1, project_id=proj_keep, body_markdown="bye sticky")
    )
    db_session.add_all(
        [
            Attachment(
                id=uuid.uuid4(),
                workspace_id=ws1,
                project_id=proj_del,
                owner_object_id=proj_del,
                owner_object_type=ObjectKind.PROJECT,
                uploaded_by_id=sa_id,
                original_filename="dup-icon.png",
                content_type="image/png",
                byte_size=10,
                blob_sha256=icon_sha,
                storage_key=icon_key,
            ),
            Attachment(
                id=uuid.uuid4(),
                workspace_id=ws1,
                project_id=proj_del,
                owner_object_id=proj_del,
                owner_object_type=ObjectKind.PROJECT,
                uploaded_by_id=sa_id,
                original_filename="shared-p1.png",
                content_type="image/png",
                byte_size=10,
                blob_sha256=shared_sha,
                storage_key=shared_key,
            ),
            Attachment(
                id=uuid.uuid4(),
                workspace_id=ws2,
                project_id=proj_ws2,
                owner_object_id=proj_ws2,
                owner_object_type=ObjectKind.PROJECT,
                uploaded_by_id=u2_id,
                original_filename="shared-ws2.png",
                content_type="image/png",
                byte_size=10,
                blob_sha256=shared_sha,
                storage_key=shared_key,
            ),
            Attachment(
                id=uuid.uuid4(),
                workspace_id=ws1,
                project_id=proj_keep,
                owner_object_id=doc_id,
                owner_object_type=ObjectKind.DOC,
                uploaded_by_id=sa_id,
                original_filename="doc.png",
                content_type="image/png",
                byte_size=10,
                blob_sha256=doc_sha,
                storage_key=doc_key,
            ),
            Attachment(
                id=uuid.uuid4(),
                workspace_id=ws1,
                project_id=proj_keep,
                owner_object_id=page_id,
                owner_object_type=ObjectKind.PAGE,
                uploaded_by_id=sa_id,
                original_filename="page.png",
                content_type="image/png",
                byte_size=10,
                blob_sha256=page_sha,
                storage_key=page_key,
            ),
            Attachment(
                id=uuid.uuid4(),
                workspace_id=ws1,
                project_id=proj_keep,
                owner_object_id=stk_id,
                owner_object_type=ObjectKind.STICKY,
                uploaded_by_id=sa_id,
                original_filename="stk.png",
                content_type="image/png",
                byte_size=10,
                blob_sha256=stk_sha,
                storage_key=stk_key,
            ),
        ]
    )
    await db_session.flush()

    sa_ctx = PrincipalContext(
        principal_id=sa_id, workspace_id=ws1, token_scopes=("session",), aal_level=2
    )
    await db_session.execute(
        text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = ANY(:ids)"),
        {"ids": [proj_del, doc_id, stk_id]},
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

    # 1. Project permanent_purge unlinks deduped icon_storage_key AFTER deleting projects row
    req_p = await lifecycle_svc.request_delete(
        db_session, sa_ctx, "project", "PDEL", mode="permanent_purge"
    )
    await lifecycle_svc.execute_delete(
        db_session,
        sa_ctx,
        "project",
        "PDEL",
        mode="permanent_purge",
        confirmation_token=req_p.confirmation_token,
        confirm_phrase=req_p.confirm_phrase,
        reason="Project icon CAS purge verification",
        blob_store=store,
    )
    drained_p = lifecycle_svc.drain_pending_cas_unlinks(db_session)
    assert drained_p == [icon_key]
    assert not store.exists(icon_key)
    assert store.exists(shared_key)

    # 2. Doc purge removes both Doc and child Page attachments
    req_d = await lifecycle_svc.request_delete(
        db_session, sa_ctx, "doc", str(doc_id), mode="permanent_purge"
    )
    await lifecycle_svc.execute_delete(
        db_session,
        sa_ctx,
        "doc",
        str(doc_id),
        mode="permanent_purge",
        confirmation_token=req_d.confirmation_token,
        confirm_phrase=req_d.confirm_phrase,
        reason="Doc and child Page CAS purge verification",
        blob_store=store,
    )
    assert sorted(lifecycle_svc.drain_pending_cas_unlinks(db_session)) == sorted(
        [doc_key, page_key]
    )
    assert not store.exists(doc_key)
    assert not store.exists(page_key)

    # 3. Sticky purge removes Sticky attachment
    req_s = await lifecycle_svc.request_delete(
        db_session, sa_ctx, "sticky", str(stk_id), mode="permanent_purge"
    )
    await lifecycle_svc.execute_delete(
        db_session,
        sa_ctx,
        "sticky",
        str(stk_id),
        mode="permanent_purge",
        confirmation_token=req_s.confirmation_token,
        confirm_phrase=req_s.confirm_phrase,
        reason="Sticky CAS purge verification",
        blob_store=store,
    )
    assert lifecycle_svc.drain_pending_cas_unlinks(db_session) == [stk_key]
    assert not store.exists(stk_key)

    # 4. CAS advisory lock helper validates format and locks in sorted order
    await acquire_cas_storage_key_locks(db_session, [shared_key, icon_key, shared_key])
    with pytest.raises(BlobStorageError):
        await acquire_cas_storage_key_locks(db_session, ["../etc/passwd"])

    # 5. _on_cas_after_commit and drain_pending_cas_unlinks log warning without raising on OSError
    class _FailingStore:
        def delete(self, _key: str) -> bool:
            msg = "simulated disk error"
            raise OSError(msg)

    caplog.set_level(logging.WARNING, logger="kanban.services.destructive_lifecycle")
    lifecycle_svc.queue_cas_blob_unlinks(
        db_session,
        [doc_key],
        blob_store=_FailingStore(),  # type: ignore[arg-type]
    )
    assert lifecycle_svc.drain_pending_cas_unlinks(db_session) == []
    assert any(r.message == "cas_blob_unlink_failed" for r in caplog.records)


@pytest.mark.asyncio
async def test_real_revoke_project_public_share_and_singular_era_disabled_filter(
    db_session: AsyncSession,
) -> None:
    """Real share revoke leaves zero ghost agents; singular ERA excludes disabled users."""
    ws_id = await create_workspace(db_session, name="RealShare WS")
    admin_id = await create_user(db_session, ws_id, handle="@rs_admin", display_name="RS Admin")
    user_id = await create_user(db_session, ws_id, handle="@rs_user", display_name="RS User")
    await add_role_binding(
        db_session, ws_id, admin_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    proj_id = await create_project(
        db_session, ws_id, identifier="RSH", name="Real Share Proj", created_by_id=admin_id
    )
    await add_role_binding(
        db_session, ws_id, admin_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, user_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await _enroll_totp(db_session, admin_id)
    await rebuild_era(db_session, ws_id)

    admin_ctx = PrincipalContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
        aal2_verified_at=datetime.now(UTC),
    )
    iss_resp, _ = await issue_svc.create_issue(
        db_session, admin_ctx, "RSH", IssueCreate(summary="Shared item")
    )
    iss_id = uuid.UUID(str(iss_resp.id))
    await db_session.execute(
        text(
            "SELECT set_config('app.workspace_id', :ws, true), "
            "set_config('app.principal_id', :p, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"ws": str(ws_id), "p": str(admin_id)},
    )
    await db_session.flush()

    kek = StaticKekProvider({"k1": b"\x44" * 32}, current="k1")
    created = await share_svc.create_project_public_share(
        db_session,
        admin_ctx,
        "RSH",
        PublicShareCreateRequest(
            name="Real Revoke Check",
            shared_views=["board"],
            default_view="board",
            acknowledged_public_exposure=True,
        ),
        kek=kek,
        base_url="https://example.test",
    )
    sp = (
        await db_session.execute(
            select(Principal).where(
                Principal.workspace_id == ws_id,
                Principal.display_name == f"public-share:{proj_id}",
            )
        )
    ).scalar_one()
    assert sp.status == "ACTIVE"
    await rebuild_era(db_session, ws_id)

    # Active share principal appears clamped to VIEW (mask=1) in singular ERA & AccessManifest
    era_active = (
        await db_session.execute(
            text(
                "SELECT effective_mask FROM list_object_effective_access(:oid) "
                "WHERE principal_id = :pid"
            ),
            {"oid": iss_id, "pid": sp.id},
        )
    ).scalar_one_or_none()
    assert era_active == 1
    man_active = await build_access_manifest(db_session, admin_ctx, iss_id)
    assert any(a.principal_id == sp.id for a in man_active.agents)

    # Revoke via real service: DISABLED principal, 0 ERA rows, absent from ERA & AccessManifest
    # without requiring any manual rebuild_era() call.
    await share_svc.revoke_project_public_share(db_session, admin_ctx, "RSH", created.id)
    assert (await db_session.get(Principal, sp.id)).status == "DISABLED"  # type: ignore[union-attr]
    era_cnt = int(
        await db_session.scalar(
            text("SELECT count(*) FROM effective_resource_access WHERE principal_id = :pid"),
            {"pid": sp.id},
        )
        or 0
    )
    assert era_cnt == 0
    assert (
        await db_session.execute(
            text(
                "SELECT principal_id FROM list_object_effective_access(:oid) "
                "WHERE principal_id = :pid"
            ),
            {"oid": iss_id, "pid": sp.id},
        )
    ).scalar_one_or_none() is None
    assert (
        await db_session.execute(
            text(
                "SELECT principal_id FROM list_objects_effective_access(CAST(:oids AS uuid[])) "
                "WHERE principal_id = :pid"
            ),
            {"oids": [iss_id], "pid": sp.id},
        )
    ).scalar_one_or_none() is None
    man_revoked = await build_access_manifest(db_session, admin_ctx, iss_id)
    assert all(a.principal_id != sp.id for a in man_revoked.agents)

    # Flip user_id DISABLED WITHOUT rebuilding ERA -> singular ERA immediately excludes user_id
    await db_session.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :pid"),
        {"pid": user_id},
    )
    assert (
        await db_session.execute(
            text(
                "SELECT principal_id FROM list_object_effective_access(:oid) "
                "WHERE principal_id = :pid"
            ),
            {"oid": iss_id, "pid": user_id},
        )
    ).scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_disabled_admin_group_and_role_label_draft_manifest(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """DISABLED admin GROUP never expands members; ACTIVE PrincipalRoleLabel admin GROUP appears."""
    ws_id = await create_workspace(db_session, name="DraftGrp WS")
    uploader_id = await create_user(db_session, ws_id, handle="@dg_up", display_name="DG Uploader")
    m_dis_id = await create_user(db_session, ws_id, handle="@dg_mdis", display_name="Disabled Mbr")
    m_lbl_id = await create_user(db_session, ws_id, handle="@dg_mlbl", display_name="Label Mbr")
    grp_dis = await create_group(db_session, ws_id, "Disabled Admin Group")
    grp_lbl = await create_group(db_session, ws_id, "Label Admin Group")
    await add_group_member(db_session, ws_id, grp_dis, m_dis_id)
    await add_group_member(db_session, ws_id, grp_lbl, m_lbl_id)
    await db_session.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :gid"),
        {"gid": grp_dis},
    )

    proj_id = await create_project(
        db_session, ws_id, identifier="DGR", name="Draft Grp Proj", created_by_id=uploader_id
    )
    await add_role_binding(
        db_session, ws_id, uploader_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, grp_dis, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await db_session.execute(text("SET LOCAL ROLE kanban_migrator"))
    try:
        pa_role = RbacRoleModel(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            slug="custom-proj-admin",
            name="Custom Project Admin",
            color_hex="#2563eb",
            system_role="PROJECT_ADMIN",
            scope_tier="project",
            base_capability_mask=int(Capability.ALL),
        )
        db_session.add(pa_role)
        await db_session.flush()
        db_session.add(
            PrincipalRoleLabel(
                workspace_id=ws_id,
                project_id=proj_id,
                principal_id=grp_lbl,
                role_id=pa_role.id,
            )
        )
        await db_session.flush()
    finally:
        await db_session.execute(text("RESET ROLE"))
    await rebuild_era(db_session, ws_id)

    store = LocalFilesystemBlobStore(tmp_path / "draft_grp_blobs")
    key, sha = store.store(_make_png_bytes("maroon"))
    draft_att = Attachment(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        owner_object_id=None,
        owner_object_type=None,
        uploaded_by_id=uploader_id,
        original_filename="draft.png",
        content_type="image/png",
        byte_size=10,
        blob_sha256=sha,
        storage_key=key,
    )
    db_session.add(draft_att)
    await db_session.flush()

    up_ctx = PrincipalContext(
        principal_id=uploader_id, workspace_id=ws_id, token_scopes=("session",)
    )
    # _hydrate_roles_and_labels skips disabled ancestor group grp_dis
    batch = await hydrate_access_manifest_batch(db_session, up_ctx, [proj_id])
    assert grp_dis not in batch.members_by_ancestor
    assert grp_lbl in batch.members_by_ancestor

    # _load_draft_admin_principals excludes disabled grp_dis and includes grp_lbl via role label
    princ_map, _, adm_concrete, adm_groups, _ = await _load_draft_admin_principals(
        db_session, draft_att, uploader_id
    )
    assert grp_dis not in adm_groups
    assert m_dis_id not in adm_concrete
    assert grp_lbl in adm_groups
    assert m_lbl_id in adm_concrete

    # Verify _partition_draft_principals counts missing principal (p is None) in redacted_count
    from kanban.security.access_manifest import _partition_draft_principals  # noqa: PLC0415

    orphan_admin = uuid.uuid4()
    _, _, orphan_redacted = _partition_draft_principals(
        draft_att, ws_id, princ_map, {}, {orphan_admin}
    )
    assert orphan_redacted == 1

    draft_man = await build_attachment_access_manifest(db_session, up_ctx, draft_att)
    assert all(g.principal_id != grp_dis for g in draft_man.groups)
    assert any(g.principal_id == grp_lbl for g in draft_man.groups)
    assert all(u.principal_id != m_dis_id for u in draft_man.users)
    assert any(u.principal_id == m_lbl_id and "ADMIN" in u.capabilities for u in draft_man.users)
    assert draft_man.redacted_count == 0


@pytest.mark.asyncio
async def test_low_fixes_mixed_case_copy_protocol_rel_and_custom_field_savepoint(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Verify mixed-case UUID rewrite, //api/v1/./ extraction, and patch_fields_batch rollback."""
    # 1. Protocol-relative dot-segment URL extraction
    proto_id = uuid.uuid4()
    assert extract_attachment_ids(f"//api/v1/./attachments/{proto_id}") == {proto_id}

    # 2. Mixed-case UUID rewrite in copy_issue
    ws_id = await create_workspace(db_session, name="LowFix WS")
    ed_id = await create_user(db_session, ws_id, handle="@lf_ed", display_name="LF Editor")
    proj_id = await create_project(
        db_session, ws_id, identifier="LFX", name="Low Fix Proj", created_by_id=ed_id
    )
    await add_role_binding(
        db_session, ws_id, ed_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await rebuild_era(db_session, ws_id)

    store = LocalFilesystemBlobStore(tmp_path / "lowfix_blobs")
    svc = AttachmentService(store, b"\x33" * 32)
    ed_ctx = PrincipalContext(principal_id=ed_id, workspace_id=ws_id, token_scopes=("session",))

    iss_resp, _ = await issue_svc.create_issue(
        db_session, ed_ctx, "LFX", IssueCreate(summary="Mixed Case Copy Source")
    )
    iss_id = uuid.UUID(str(iss_resp.id))
    up_src = await svc.upload_attachment(
        db_session, ed_ctx, proj_id, ws_id, iss_id, "mc.png", _make_png_bytes("gold"), "image/png"
    )
    src_uuid = str(up_src["id"])
    mixed_uuid = "".join(
        ch.upper() if i % 2 == 0 and ch.isalpha() else ch for i, ch in enumerate(src_uuid)
    )
    assert mixed_uuid != src_uuid
    assert mixed_uuid != src_uuid.upper()
    await issue_svc.update_issue(
        db_session,
        ed_ctx,
        iss_resp.key,
        IssuePatch(description_markdown=f"Mixed ![m](attachment://att_{mixed_uuid})"),
        if_match=iss_resp.etag,
    )
    copy_res, _ = await copy_issue(
        db_session, ed_ctx, iss_resp.key, IssueCopyRequest(include_attachments=True)
    )
    copied_desc = copy_res.issue.description_markdown or ""
    assert mixed_uuid.lower() not in copied_desc.lower()
    assert "attachment://att_" in copied_desc

    # 3. patch_fields_batch savepoint rolls back field #1 draft binding when field #2 fails 422
    cf1 = CustomFieldDefinition(
        workspace_id=ws_id,
        project_id=proj_id,
        slug="cf-one",
        name="CF One",
        field_kind="editable",
        tier=None,
        output_format="text",
        output_format_metadata={},
        script_source=None,
        manifest_sha256=hashlib.sha256(b"cf1").digest(),
        created_by_id=ed_id,
    )
    cf2 = CustomFieldDefinition(
        workspace_id=ws_id,
        project_id=proj_id,
        slug="cf-two",
        name="CF Two",
        field_kind="editable",
        tier=None,
        output_format="text",
        output_format_metadata={},
        script_source=None,
        manifest_sha256=hashlib.sha256(b"cf2").digest(),
        created_by_id=ed_id,
    )
    db_session.add_all([cf1, cf2])
    await db_session.flush()

    up_draft = await svc.upload_attachment(
        db_session,
        ed_ctx,
        proj_id,
        ws_id,
        None,
        "rollback.png",
        _make_png_bytes("red"),
        "image/png",
    )
    draft_id = uuid.UUID(str(up_draft["id"]))
    with pytest.raises(ProblemException) as exc_batch:
        await IssueCustomFieldValueService.patch_fields_batch(
            db_session,
            ed_ctx,
            iss_resp.key,
            {
                "cf-one": f"attachment://att_{draft_id}",
                "cf-two": f"attachment://att_{uuid.uuid4()}",
            },
        )
    assert exc_batch.value.status == 422
    assert exc_batch.value.code == "ATTACHMENT_NOT_ACCESSIBLE"
    await db_session.refresh(await db_session.get(Attachment, draft_id))
    assert (await db_session.get(Attachment, draft_id)).owner_object_id is None  # type: ignore[union-attr]
    assert (
        await db_session.execute(
            select(IssueCustomFieldValue).where(
                IssueCustomFieldValue.issue_id == iss_id,
                IssueCustomFieldValue.field_id == cf1.id,
            )
        )
    ).scalar_one_or_none() is None
    assert await db_session.get(Issue, iss_id) is not None


@pytest.mark.asyncio
async def test_attachment_service_and_storage_edge_branches(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise error/edge branches across storage.py and service.py for >=95% branch coverage."""
    import os  # noqa: PLC0415
    from pathlib import Path as _Path  # noqa: PLC0415

    from database.models import ObjectRecord  # noqa: PLC0415
    from kanban.attachments import service as att_svc_mod  # noqa: PLC0415

    # 1. storage.py edge branches: PermissionError, FileExistsError, symlink traversal, missing del
    orig_mkdir = _Path.mkdir

    def _deny_mkdir(self: _Path, *args: object, **kwargs: object) -> None:
        if "deny_root" in str(self):
            msg = "denied"
            raise PermissionError(msg)
        orig_mkdir(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(_Path, "mkdir", _deny_mkdir)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "edge-test")
    fallback_store = LocalFilesystemBlobStore(tmp_path / "deny_root")
    assert "kanban-pytest-blobs" in str(fallback_store.root_dir)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    with pytest.raises(PermissionError):
        LocalFilesystemBlobStore(tmp_path / "deny_root")
    monkeypatch.setattr(_Path, "mkdir", orig_mkdir)

    store = LocalFilesystemBlobStore(tmp_path / "edge_blobs")
    key_ok, _ = store.store(b"hello-edge")
    # Concurrent FileExistsError branch in store()
    monkeypatch.setattr(os, "open", lambda *_a, **_kw: (_ for _ in ()).throw(FileExistsError()))
    key_race, _ = store.store(b"race-edge-bytes")
    assert key_race.startswith("sha256/")
    monkeypatch.undo()

    # Symlink escaping root_dir rejected by get_path()
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"secret")
    fake_h = "ab" * 32
    fake_key = f"sha256/{fake_h[:2]}/{fake_h[2:4]}/{fake_h}"
    sym_path = store.root_dir / "sha256" / fake_h[:2] / fake_h[2:4] / fake_h
    sym_path.parent.mkdir(parents=True, exist_ok=True)
    sym_path.symlink_to(outside)
    with pytest.raises(BlobStorageError):
        store.get_path(fake_key)

    assert store.delete(key_ok) is True
    assert store.delete(key_ok) is False

    # 2. service.py edge branches
    ws_id = await create_workspace(db_session, name="SvcEdge WS")
    adm_id = await create_user(db_session, ws_id, handle="@se_adm", display_name="SE Admin")
    mem_id = await create_user(db_session, ws_id, handle="@se_mem", display_name="SE Member")
    vw_id = await create_user(db_session, ws_id, handle="@se_vw", display_name="SE Viewer")
    out_id = await create_user(db_session, ws_id, handle="@se_out", display_name="SE Outsider")
    sp_id = await create_agent(
        db_session, ws_id, f"public-share:{uuid.uuid4()}", principal_type="SERVICE_PRINCIPAL"
    )
    proj_id = await create_project(db_session, ws_id, identifier="SEDG", created_by_id=adm_id)
    await add_role_binding(
        db_session, ws_id, adm_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, mem_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, vw_id, role="VIEWER", scope_type="project", project_id=proj_id
    )
    doc_id, page_id = await _seed_doc_with_page(db_session, ws_id, proj_id, adm_id, "edge-doc")
    doc_arch_id, _ = await _seed_doc_with_page(db_session, ws_id, proj_id, adm_id, "arch-doc")
    ws_doc_id, _ = await _seed_doc_with_page(db_session, ws_id, None, adm_id, "ws-only-doc")
    doc_del_id, page_del_id = await _seed_doc_with_page(db_session, ws_id, proj_id, adm_id, "del-d")
    await db_session.execute(
        text("UPDATE objects SET archived_at = clock_timestamp() WHERE id = :id"),
        {"id": doc_arch_id},
    )
    await db_session.execute(
        text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = :id"),
        {"id": doc_del_id},
    )
    await db_session.execute(
        text("UPDATE objects SET project_id = NULL WHERE id = :id"),
        {"id": page_id},
    )
    await add_acl_entry(
        db_session, ws_id, doc_id, out_id, effect="DENY", capability_mask=int(Capability.VIEW)
    )
    await add_acl_entry(
        db_session,
        ws_id,
        ws_doc_id,
        adm_id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW | Capability.EDIT),
    )
    await rebuild_era(db_session, ws_id)

    proj_obj = await db_session.get(ObjectRecord, proj_id)
    page_obj = await db_session.get(ObjectRecord, page_id)
    assert proj_obj is not None
    assert page_obj is not None
    assert await att_svc_mod._resolve_owner_project_id(db_session, proj_obj) == proj_id
    assert await att_svc_mod._resolve_owner_project_id(db_session, page_obj) == proj_id
    await db_session.execute(
        text("UPDATE objects SET project_id = :pid WHERE id = :id"),
        {"pid": proj_id, "id": page_id},
    )
    await rebuild_era(db_session, ws_id)
    assert await att_svc_mod._check_widens_public_exposure(db_session, set()) is False
    assert await att_svc_mod._check_widens_public_exposure(db_session, {sp_id}) is True

    adm_ctx = PrincipalContext(principal_id=adm_id, workspace_id=ws_id, token_scopes=("session",))
    vw_ctx = PrincipalContext(principal_id=vw_id, workspace_id=ws_id, token_scopes=("session",))
    out_ctx = PrincipalContext(principal_id=out_id, workspace_id=ws_id, token_scopes=("session",))

    svc = AttachmentService(store, b"\x33" * 32)
    up_d = await svc.upload_attachment(
        db_session, adm_ctx, proj_id, ws_id, None, "d.png", _make_png_bytes("black"), "image/png"
    )
    draft_id = uuid.UUID(str(up_d["id"]))
    draft_att = await db_session.get(Attachment, draft_id)
    assert draft_att is not None

    # require_attachment_view edge cases: non-admin draft 404, missing page 404, deleted obj 404
    with pytest.raises(ProblemException) as e_dr:
        await require_attachment_view(db_session, vw_ctx, draft_att)
    assert e_dr.value.status == 404
    with pytest.raises(ProblemException) as e_no_pg:
        await require_attachment_view(
            db_session,
            adm_ctx,
            Attachment(
                id=uuid.uuid4(),
                workspace_id=ws_id,
                project_id=proj_id,
                owner_object_id=uuid.uuid4(),
                owner_object_type=ObjectKind.PAGE,
                uploaded_by_id=adm_id,
                original_filename="x.png",
                content_type="image/png",
                byte_size=1,
                blob_sha256=draft_att.blob_sha256,
                storage_key=draft_att.storage_key,
            ),
        )
    assert e_no_pg.value.status == 404
    with pytest.raises(ProblemException) as e_del:
        await att_svc_mod._require_live_object_view(db_session, adm_ctx, doc_del_id)
    assert e_del.value.status == 404
    with pytest.raises(ProblemException) as e_no_view:
        await att_svc_mod._require_live_object_view(db_session, out_ctx, doc_id)
    assert e_no_view.value.status == 404

    # reparent_attachment validation errors
    with pytest.raises(ProblemException) as e_bad_str:
        await reparent_attachment(
            db_session, adm_ctx, draft_id, new_owner_id=doc_id, new_owner_type="bogus"
        )
    assert e_bad_str.value.code == "INVALID_OWNER_TYPE"
    with pytest.raises(ProblemException) as e_bad_kind:
        await reparent_attachment(
            db_session, adm_ctx, draft_id, new_owner_id=doc_id, new_owner_type=ObjectKind.USER
        )
    assert e_bad_kind.value.code == "INVALID_OWNER_TYPE"
    with pytest.raises(ProblemException) as e_miss:
        await reparent_attachment(
            db_session, adm_ctx, uuid.uuid4(), new_owner_id=doc_id, new_owner_type=ObjectKind.DOC
        )
    assert e_miss.value.status == 404
    with pytest.raises(ProblemException) as e_unbound:
        await reparent_attachment(
            db_session, adm_ctx, draft_id, new_owner_id=doc_id, new_owner_type=ObjectKind.DOC
        )
    assert e_unbound.value.code == "ATTACHMENT_NOT_BOUND"

    # Bind to page_id and exercise same-owner no-op + archived/cross-scope/cap errors
    draft_att.owner_object_id = page_id
    draft_att.owner_object_type = ObjectKind.PAGE
    await db_session.flush()
    noop = await reparent_attachment(
        db_session, adm_ctx, draft_id, new_owner_id=page_id, new_owner_type=ObjectKind.PAGE
    )
    assert noop.id == draft_id
    # Page -> Page reparent exercises both current_doc_id and new_doc_id ERA intersection lines
    _doc2_id, page2_id = await _seed_doc_with_page(db_session, ws_id, proj_id, adm_id, "edge-doc-2")
    await rebuild_era(db_session, ws_id)
    moved_p2 = await reparent_attachment(
        db_session, adm_ctx, draft_id, new_owner_id=page2_id, new_owner_type=ObjectKind.PAGE
    )
    assert moved_p2.owner_object_id == page2_id
    draft_att.owner_object_id = page_id
    draft_att.owner_object_type = ObjectKind.PAGE
    await db_session.flush()

    with pytest.raises(ProblemException) as e_arch:
        await reparent_attachment(
            db_session, adm_ctx, draft_id, new_owner_id=doc_arch_id, new_owner_type=ObjectKind.DOC
        )
    assert e_arch.value.code == "OBJECT_ARCHIVED"
    with pytest.raises(ProblemException) as e_xscope:
        await reparent_attachment(
            db_session, adm_ctx, draft_id, new_owner_id=ws_doc_id, new_owner_type=ObjectKind.DOC
        )
    assert e_xscope.value.code == "CROSS_SCOPE_REPARENT_FORBIDDEN"
    with pytest.raises(ProblemException) as e_src_view:
        await reparent_attachment(
            db_session, out_ctx, draft_id, new_owner_id=doc_id, new_owner_type=ObjectKind.DOC
        )
    assert e_src_view.value.status == 404
    with pytest.raises(ProblemException) as e_src_edit:
        await reparent_attachment(
            db_session, vw_ctx, draft_id, new_owner_id=doc_id, new_owner_type=ObjectKind.DOC
        )
    assert e_src_edit.value.status == 403
    with pytest.raises(ProblemException) as e_tgt_miss:
        await reparent_attachment(
            db_session, adm_ctx, draft_id, new_owner_id=uuid.uuid4(), new_owner_type=ObjectKind.DOC
        )
    assert e_tgt_miss.value.status == 404

    # Denied parent Doc for deleted-parent page check + viewer lacking EDIT|COMMENT on target
    mem_ctx = PrincipalContext(principal_id=mem_id, workspace_id=ws_id, token_scopes=("session",))
    locked_doc_del = await db_session.get(ObjectRecord, doc_del_id)
    assert locked_doc_del is not None
    with pytest.raises(ProblemException) as e_par_del:
        await att_svc_mod._verify_reparent_caps(
            db_session,
            adm_ctx,
            (page_del_id, doc_id),
            (doc_del_id, None),
            {doc_del_id: locked_doc_del},
        )
    assert e_par_del.value.status == 404
    doc_live = await db_session.get(ObjectRecord, doc_id)
    assert doc_live is not None
    with pytest.raises(ProblemException) as e_par_view:
        await att_svc_mod._verify_reparent_caps(
            db_session,
            out_ctx,
            (page_id, doc_id),
            (doc_id, None),
            {doc_id: doc_live},
        )
    assert e_par_view.value.status == 404
    await add_acl_entry(
        db_session,
        ws_id,
        doc_id,
        mem_id,
        effect="DENY",
        capability_mask=int(Capability.EDIT | Capability.COMMENT),
    )
    # Give out_id VIEW on page_id but not doc_id, and test target VIEW 404
    await add_acl_entry(
        db_session, ws_id, ws_doc_id, mem_id, effect="DENY", capability_mask=int(Capability.VIEW)
    )
    await rebuild_era(db_session, ws_id)
    with pytest.raises(ProblemException) as e_tgt_edit:
        await att_svc_mod._verify_reparent_caps(
            db_session,
            mem_ctx,
            (page_id, doc_id),
            (None, None),
            {},
        )
    assert e_tgt_edit.value.status == 403
    with pytest.raises(ProblemException) as e_tgt_view:
        await att_svc_mod._verify_reparent_caps(
            db_session,
            mem_ctx,
            (page_id, ws_doc_id),
            (None, None),
            {},
        )
    assert e_tgt_view.value.status == 404
    await add_acl_entry(
        db_session, ws_id, page_id, out_id, effect="DENY", capability_mask=int(Capability.VIEW)
    )
    await rebuild_era(db_session, ws_id)
    with pytest.raises(ProblemException) as e_cur_view:
        await att_svc_mod._verify_reparent_caps(
            db_session,
            out_ctx,
            (page_id, doc_id),
            (None, None),
            {},
        )
    assert e_cur_view.value.status == 404

    # 3. Direct access_manifest helper branches for >=95% branch coverage on access_manifest.py
    from kanban.security.access_manifest import (  # noqa: PLC0415
        HydratedManifestBatch,
        _create_manifest_user,
        _hydrate_principals_and_groups,
        _ManifestContext,
    )

    adm_p = await db_session.get(Principal, adm_id)
    vw_p = await db_session.get(Principal, vw_id)
    assert adm_p is not None
    assert vw_p is not None
    m_ctx = _ManifestContext(
        caller_ws_id=ws_id,
        project_owner_id=adm_id,
        direct_allow=set(),
        project_roles={},
        workspace_roles={},
        caller_id=adm_id,
    )
    u_with_key = await _create_manifest_user(db_session, adm_p, int(Capability.VIEW), m_ctx)
    assert u_with_key.handle.startswith("@")
    orphan_user_id = uuid.uuid4()
    orphan_p = Principal(
        id=orphan_user_id,
        workspace_id=ws_id,
        principal_type="USER",
        status="ACTIVE",
        display_name="No Obj Key",
    )
    u_no_key = await _create_manifest_user(db_session, orphan_p, int(Capability.VIEW), m_ctx)
    assert u_no_key.handle == f"@{orphan_user_id.hex[:8]}"
    await _hydrate_principals_and_groups(db_session, [], HydratedManifestBatch(caller_ws_id=ws_id))


@pytest.mark.asyncio
async def test_cross_ws_server_admin_list_issues_and_credential_boundary_mask(
    db_session: AsyncSession,
) -> None:
    """Cross-WS SERVER_ADMIN gets 200 on list_issues (lod=full); boundary mask intersected."""
    ws_a = await create_workspace(db_session, name="CrossWS SA Home")
    ws_b = await create_workspace(db_session, name="CrossWS SA Target")
    sa_id = await create_user(db_session, ws_a, handle="@xws_sa", display_name="XWS SA")
    await add_role_binding(db_session, ws_a, sa_id, role="SERVER_ADMIN", scope_type="server")
    wsb_owner = await create_user(db_session, ws_b, handle="@xws_own", display_name="WSB Owner")
    proj_b = await create_project(db_session, ws_b, identifier="XWS", created_by_id=wsb_owner)
    await add_role_binding(
        db_session, ws_b, wsb_owner, role="PROJECT_ADMIN", scope_type="project", project_id=proj_b
    )
    await rebuild_era(db_session, ws_a)
    await rebuild_era(db_session, ws_b)

    owner_ctx = PrincipalContext(
        principal_id=wsb_owner, workspace_id=ws_b, token_scopes=("session",)
    )
    iss_resp, _ = await issue_svc.create_issue(
        db_session, owner_ctx, "XWS", IssueCreate(summary="Cross-WS issue")
    )
    iss_id = uuid.UUID(str(iss_resp.id))

    # Switch session RLS to WS_B while caller.principal_id resides in WS_A (hidden by RLS!)
    await db_session.execute(
        text(
            "SELECT set_config('app.workspace_id', :ws, true), "
            "set_config('app.principal_id', :p, true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"ws": str(ws_b), "p": str(sa_id)},
    )
    db_session.info["scoped_workspace_id"] = ws_b
    sa_ctx = PrincipalContext(
        principal_id=sa_id,
        workspace_id=ws_b,
        token_scopes=("session",),
    )
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    try:
        listed = await issue_svc.list_issues(
            db_session, sa_ctx, "XWS", cursor=None, limit=50, lod="full"
        )
        assert len(listed.items) == 1
        assert listed.items[0].id == iss_id
        assert listed.items[0].access_manifest is not None

        # Verify _batch_evaluate_capabilities intersects credential_boundary.capability_mask
        bnd_ctx = PrincipalContext(
            principal_id=sa_id,
            workspace_id=ws_b,
            token_scopes=("session",),
            credential_boundary=CredentialBoundary(capability_mask=int(Capability.VIEW)),
        )
        iss_row = await db_session.get(Issue, iss_id)
        assert iss_row is not None
        batch_ctx = await issue_svc._hydrate_batch_issue_context(
            db_session, bnd_ctx, [iss_row], lod="full"
        )
        eff = issue_svc._batch_evaluate_capabilities(bnd_ctx, iss_row, batch_ctx)
        assert eff == Capability.VIEW
    finally:
        await db_session.execute(text("RESET ROLE"))
        db_session.info.pop("scoped_workspace_id", None)


@pytest.mark.asyncio
async def test_shared_user_avatar_blob_survives_permanent_purge(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """CAS blob referenced by user_preferences.avatar_storage_key survives issue purge."""
    ws1 = await create_workspace(db_session, name="AvPurge WS1")
    ws2 = await create_workspace(db_session, name="AvPurge WS2")
    sa_id = await create_user(db_session, ws1, handle="@avp_sa", display_name="AVP SA")
    av_user = await create_user(db_session, ws2, handle="@avp_u", display_name="AVP User")
    await add_role_binding(db_session, ws1, sa_id, role="SERVER_ADMIN", scope_type="server")
    proj1 = await create_project(db_session, ws1, identifier="AVP", created_by_id=sa_id)
    await add_role_binding(
        db_session, ws1, sa_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj1
    )
    await _enroll_totp(db_session, sa_id)
    await rebuild_era(db_session, ws1)
    await rebuild_era(db_session, ws2)

    store = LocalFilesystemBlobStore(tmp_path / "avatar_purge_blobs")
    shared_key, shared_sha = store.store(_make_png_bytes("beige"))
    await db_session.execute(
        text(
            "INSERT INTO public.user_preferences "
            "(principal_id, workspace_id, avatar_storage_key, avatar_content_type, "
            "avatar_sha256) VALUES (:p, :ws, :k, 'image/png', :sha)"
        ),
        {"p": av_user, "ws": ws2, "k": shared_key, "sha": shared_sha},
    )

    sa_ctx = PrincipalContext(
        principal_id=sa_id, workspace_id=ws1, token_scopes=("session",), aal_level=2
    )
    iss_resp, _ = await issue_svc.create_issue(
        db_session, sa_ctx, "AVP", IssueCreate(summary="Avatar collision issue")
    )
    iss_id = uuid.UUID(str(iss_resp.id))
    db_session.add(
        Attachment(
            id=uuid.uuid4(),
            workspace_id=ws1,
            project_id=proj1,
            issue_id=iss_id,
            owner_object_id=iss_id,
            owner_object_type=ObjectKind.ISSUE,
            uploaded_by_id=sa_id,
            original_filename="dup-avatar.png",
            content_type="image/png",
            byte_size=10,
            blob_sha256=shared_sha,
            storage_key=shared_key,
        )
    )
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
    req = await lifecycle_svc.request_delete(
        db_session, sa_ctx, "issue", iss_resp.key, mode="permanent_purge"
    )
    await lifecycle_svc.execute_delete(
        db_session,
        sa_ctx,
        "issue",
        iss_resp.key,
        mode="permanent_purge",
        confirmation_token=req.confirmation_token,
        confirm_phrase=req.confirm_phrase,
        reason="Verify avatar CAS blob survives issue purge",
        blob_store=store,
    )
    assert lifecycle_svc.drain_pending_cas_unlinks(db_session) == []
    assert store.exists(shared_key)


@pytest.mark.asyncio
async def test_unarchive_sticky_copy_guard_and_create_comment_mention_failure_order(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """unarchive_sticky_copy fails closed 422; create_comment mention error keeps draft unbound."""
    ws_id = await create_workspace(db_session, name="StickyOrder WS")
    adm_id = await create_user(db_session, ws_id, handle="@so_adm", display_name="SO Admin")
    ed_id = await create_user(db_session, ws_id, handle="@so_ed", display_name="SO Editor")
    proj_id = await create_project(db_session, ws_id, identifier="SORD", created_by_id=adm_id)
    await add_role_binding(
        db_session, ws_id, adm_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, ed_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await rebuild_era(db_session, ws_id)

    store = LocalFilesystemBlobStore(tmp_path / "sticky_order_blobs")
    svc = AttachmentService(store, b"\x33" * 32)
    adm_ctx = PrincipalContext(principal_id=adm_id, workspace_id=ws_id, token_scopes=("session",))
    ed_ctx = PrincipalContext(principal_id=ed_id, workspace_id=ws_id, token_scopes=("session",))

    # 1. Sticky promoted to Doc; Doc denied for ed_id -> unarchive_sticky_copy fails 422 cleanly
    up_s = await svc.upload_attachment(
        db_session, adm_ctx, proj_id, ws_id, None, "s.png", _make_png_bytes("navy"), "image/png"
    )
    stk_att_id = uuid.UUID(str(up_s["id"]))
    stk_resp, _ = await sticky_svc.create_sticky(
        db_session,
        adm_ctx,
        "SORD",
        StickyCreate(body_markdown=f"Sticky ref ![s](attachment://att_{stk_att_id})"),
    )
    promoted, _ = await sticky_svc.promote_sticky_to_doc(
        db_session, adm_ctx, stk_resp.id, StickyPromoteRequest(title="Restricted Promo Doc")
    )
    assert promoted.promoted_to_doc_id is not None
    await add_acl_entry(
        db_session,
        ws_id,
        promoted.promoted_to_doc_id,
        ed_id,
        effect="DENY",
        capability_mask=int(Capability.VIEW),
    )
    await rebuild_era(db_session, ws_id)
    before_cnt = int(
        await db_session.scalar(
            text("SELECT count(*) FROM stickies WHERE project_id = :pid"),
            {"pid": proj_id},
        )
        or 0
    )
    with pytest.raises(ProblemException) as exc_unarch:
        await sticky_svc.unarchive_sticky_copy(db_session, ed_ctx, stk_resp.id)
    assert exc_unarch.value.status == 422
    assert exc_unarch.value.code == "ATTACHMENT_NOT_ACCESSIBLE"
    after_cnt = int(
        await db_session.scalar(
            text("SELECT count(*) FROM stickies WHERE project_id = :pid"),
            {"pid": proj_id},
        )
        or 0
    )
    assert after_cnt == before_cnt

    # 2. create_comment: error from resolve_mentions leaves caller's draft attachment unbound
    iss_resp, _ = await issue_svc.create_issue(
        db_session, ed_ctx, "SORD", IssueCreate(summary="Comment order target")
    )
    up_d = await svc.upload_attachment(
        db_session, ed_ctx, proj_id, ws_id, None, "draft.png", _make_png_bytes("gray"), "image/png"
    )
    draft_id = uuid.UUID(str(up_d["id"]))

    async def _fail_mentions(*_args: object, **_kwargs: object) -> tuple[list[object], ...]:
        raise ProblemException(
            code="INVALID_REFERENCE",
            status=422,
            title="Invalid Mention",
            detail="Simulated mention failure",
        )

    monkeypatch.setattr(comment_svc, "resolve_mentions", _fail_mentions)
    with pytest.raises(ProblemException) as exc_ment:
        await comment_svc.create_comment(
            db_session,
            ed_ctx,
            iss_resp.key,
            CommentCreate(body_markdown=f"Hi @someone ![d](attachment://att_{draft_id})"),
        )
    assert exc_ment.value.status == 422
    draft_after = await db_session.get(Attachment, draft_id)
    assert draft_after is not None
    assert draft_after.owner_object_id is None


@pytest.mark.asyncio
async def test_reparent_page_attachment_blocked_by_parent_doc_deny_share_admin(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """DENY SHARE|ADMIN on parent Doc blocks widening a Page-owned attachment."""
    ws_id = await create_workspace(db_session, name="PageDeny WS")
    owner_id = await create_user(db_session, ws_id, handle="@pd_owner", display_name="PD Owner")
    actor_id = await create_user(db_session, ws_id, handle="@pd_actor", display_name="PD Actor")
    viewer_id = await create_user(db_session, ws_id, handle="@pd_viewer", display_name="PD Viewer")
    await add_role_binding(
        db_session, ws_id, owner_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    proj_id = await create_project(
        db_session, ws_id, identifier="PDN", name="Page Deny Proj", created_by_id=owner_id
    )
    await add_role_binding(
        db_session, ws_id, owner_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, actor_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, viewer_id, role="VIEWER", scope_type="project", project_id=proj_id
    )
    await rebuild_era(db_session, ws_id)

    owner_ctx = PrincipalContext(
        principal_id=owner_id, workspace_id=ws_id, token_scopes=("session",)
    )
    actor_ctx = PrincipalContext(
        principal_id=actor_id, workspace_id=ws_id, token_scopes=("session",)
    )
    doc_resp, _ = await doc_svc.create_doc(
        db_session,
        owner_ctx,
        DocCreate(title="Parent Doc", body_markdown="parent", project_id=proj_id),
    )
    page_resp, _ = await doc_svc.create_page(
        db_session, owner_ctx, str(doc_resp.id), PageCreate(title="Child Page", body_markdown="pg")
    )
    iss_resp, _ = await issue_svc.create_issue(
        db_session, owner_ctx, "PDN", IssueCreate(summary="Wider Issue")
    )
    iss_id = uuid.UUID(str(iss_resp.id))

    # Block viewer_id on parent Doc so moving attachment to Issue widens access.
    await add_acl_entry(
        db_session,
        ws_id,
        doc_resp.id,
        viewer_id,
        effect="DENY",
        capability_mask=int(Capability.VIEW),
    )
    # Give actor_id EDIT|SHARE on Page, while DENY SHARE|ADMIN on parent Doc.
    await add_acl_entry(
        db_session,
        ws_id,
        page_resp.id,
        actor_id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW | Capability.EDIT | Capability.SHARE),
    )
    await add_acl_entry(
        db_session,
        ws_id,
        doc_resp.id,
        actor_id,
        effect="DENY",
        capability_mask=int(Capability.SHARE | Capability.ADMIN),
    )
    await rebuild_era(db_session, ws_id)

    svc = AttachmentService(LocalFilesystemBlobStore(tmp_path), b"k" * 32)
    up = await svc.upload_attachment(
        db_session,
        owner_ctx,
        proj_id,
        ws_id,
        None,
        "page.png",
        _make_png_bytes("teal"),
        "image/png",
    )
    att_id = uuid.UUID(str(up["id"]))
    await doc_svc.update_page(
        db_session,
        owner_ctx,
        str(page_resp.id),
        PageUpdate(body_markdown=f"![p](attachment://att_{att_id})"),
        if_match="*",
    )
    await rebuild_era(db_session, ws_id)
    att = await db_session.get(Attachment, att_id)
    assert att is not None
    assert att.owner_object_id == page_resp.id
    assert att.owner_object_type == ObjectKind.PAGE

    with pytest.raises(ProblemException) as exc_doc_deny:
        await reparent_attachment(
            db_session,
            actor_ctx,
            att_id,
            new_owner_id=iss_id,
            new_owner_type=ObjectKind.ISSUE,
            allow_access_widening=True,
        )
    assert exc_doc_deny.value.status == 409
    assert exc_doc_deny.value.code == "ATTACHMENT_REPARENT_WIDENS_ACCESS"
    assert (await db_session.get(Attachment, att_id)).owner_object_id == page_resp.id  # type: ignore[union-attr]

    # Owner with SHARE|ADMIN on both Page and parent Doc succeeds when explicitly allowed.
    moved = await reparent_attachment(
        db_session,
        owner_ctx,
        att_id,
        new_owner_id=iss_id,
        new_owner_type=ObjectKind.ISSUE,
        allow_access_widening=True,
    )
    assert moved.owner_object_id == iss_id


@pytest.mark.asyncio
async def test_manifest_group_view_bit_nested_role_label_and_draft_deny_cross_ws_sa(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Verify group VIEW bit, nested custom label mask, draft DENY VIEW, and cross-WS SA."""
    ws_a = await create_workspace(db_session, name="CrossSA WS A")
    ws_b = await create_workspace(db_session, name="CrossSA WS B")
    sa_a_id = await create_user(db_session, ws_a, handle="@sa_ws_a", display_name="SA From A")
    await add_role_binding(db_session, ws_a, sa_a_id, role="SERVER_ADMIN", scope_type="server")

    admin_b_id = await create_user(db_session, ws_b, handle="@mb_adm", display_name="MB Admin")
    uploader_b_id = await create_user(db_session, ws_b, handle="@mb_up", display_name="MB Uploader")
    denied_adm_b = await create_user(db_session, ws_b, handle="@mb_dadm", display_name="Denied Adm")
    await add_role_binding(
        db_session, ws_b, admin_b_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    proj_id = await create_project(
        db_session, ws_b, identifier="MNF", name="Manifest Edge Proj", created_by_id=admin_b_id
    )
    await add_role_binding(
        db_session, ws_b, admin_b_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session,
        ws_b,
        denied_adm_b,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await add_role_binding(
        db_session, ws_b, uploader_b_id, role="MEMBER", scope_type="project", project_id=proj_id
    )

    grp_edit_only = await create_group(db_session, ws_b, "EditOnlyNoView")
    grp_parent = await create_group(db_session, ws_b, "ParentLabelGroup")
    grp_child = await create_group(db_session, ws_b, "ChildNestedGroup")
    await add_group_member(db_session, ws_b, grp_parent, grp_child)

    # Custom role label with system_role=None and VIEW|EDIT base capability mask on parent group.
    await db_session.execute(text("SET LOCAL ROLE kanban_migrator"))
    try:
        custom_role = RbacRoleModel(
            id=uuid.uuid4(),
            workspace_id=ws_b,
            slug="custom-nested-editor",
            name="Custom Nested Editor",
            color_hex="#0d9488",
            system_role=None,
            scope_tier="project",
            base_capability_mask=int(Capability.VIEW | Capability.EDIT),
        )
        db_session.add(custom_role)
        await db_session.flush()
        db_session.add(
            PrincipalRoleLabel(
                workspace_id=ws_b,
                project_id=proj_id,
                principal_id=grp_parent,
                role_id=custom_role.id,
            )
        )
        await db_session.flush()
    finally:
        await db_session.execute(text("RESET ROLE"))

    admin_b_ctx = PrincipalContext(
        principal_id=admin_b_id, workspace_id=ws_b, token_scopes=("session",)
    )
    uploader_b_ctx = PrincipalContext(
        principal_id=uploader_b_id, workspace_id=ws_b, token_scopes=("session",)
    )
    iss_resp, _ = await issue_svc.create_issue(
        db_session, admin_b_ctx, "MNF", IssueCreate(summary="Group edge issue")
    )
    iss_id = uuid.UUID(str(iss_resp.id))

    # Direct ALLOW EDIT (mask=4, no VIEW, no DENY VIEW) on grp_edit_only.
    await add_acl_entry(
        db_session,
        ws_b,
        iss_id,
        grp_edit_only,
        effect="ALLOW",
        capability_mask=int(Capability.EDIT),
    )
    # DENY VIEW on denied_adm_b at project level -> excluded from draft users[], in deny_overrides.
    await add_acl_entry(
        db_session,
        ws_b,
        proj_id,
        denied_adm_b,
        effect="DENY",
        capability_mask=int(Capability.VIEW),
    )
    await rebuild_era(db_session, ws_a)
    await rebuild_era(db_session, ws_b)

    svc = AttachmentService(LocalFilesystemBlobStore(tmp_path), b"m" * 32)
    up = await svc.upload_attachment(
        db_session,
        uploader_b_ctx,
        proj_id,
        ws_b,
        None,
        "draft_edge.png",
        _make_png_bytes("olive"),
        "image/png",
    )
    draft_id = uuid.UUID(str(up["id"]))
    draft_att = await db_session.get(Attachment, draft_id)
    assert draft_att is not None

    # Query under SET LOCAL ROLE kanban_app in ws_b so principals_restrictive_ws_rls hides sa_a_id.
    await db_session.execute(
        text(
            "SELECT set_config('app.workspace_id', :ws, true), "
            "set_config('app.principal_id', :p, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"ws": str(ws_b), "p": str(uploader_b_id)},
    )
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    try:
        iss_manifest = await build_access_manifest(db_session, uploader_b_ctx, iss_id)
        group_ids = {g.principal_id for g in iss_manifest.groups}
        assert grp_edit_only not in group_ids
        assert grp_parent in group_ids
        assert grp_child in group_ids
        child_g = next(g for g in iss_manifest.groups if g.principal_id == grp_child)
        assert "VIEW" in child_g.capabilities
        assert "EDIT" in child_g.capabilities

        draft_manifest = await build_attachment_access_manifest(
            db_session, uploader_b_ctx, draft_att
        )
        draft_user_ids = {u.principal_id for u in draft_manifest.users}
        assert uploader_b_id in draft_user_ids
        assert admin_b_id in draft_user_ids
        assert denied_adm_b not in draft_user_ids
        assert sa_a_id not in draft_user_ids
        assert draft_manifest.redacted_count >= 1
        assert any(
            d.principal_id == denied_adm_b and "VIEW" in d.denied_capabilities
            for d in draft_manifest.deny_overrides
        )
    finally:
        await db_session.execute(text("RESET ROLE"))


def test_attachments_api_helper_branches_for_coverage() -> None:
    """Exercise pure attachment API parsing and response helper edge branches."""
    # Non-multipart content-type falls through cleanly.
    fn, ct, target_id, raw = attachments_api._parse_multipart_body(
        "application/octet-stream", b"hello"
    )
    assert (fn, ct, target_id, raw) == ("attachment", None, None, b"hello")

    # Multipart with blank issue_id, valid issue_id, ignored field, nested multipart, and file part.
    expected_issue_id = uuid.uuid4()
    mp_body = (
        b"--bnd\r\n"
        b'Content-Disposition: form-data; name="issue_id"\r\n\r\n'
        b"   \r\n"
        b"--bnd\r\n"
        b'Content-Disposition: form-data; name="issue_id"\r\n\r\n'
        + str(expected_issue_id).encode("ascii")
        + b"\r\n"
        b"--bnd\r\n"
        b'Content-Disposition: form-data; name="ignored"\r\n\r\n'
        b"skip\r\n"
        b"--bnd\r\n"
        b'Content-Disposition: form-data; name="nested"\r\n'
        b"Content-Type: multipart/mixed; boundary=inner\r\n\r\n"
        b"--inner\r\n"
        b"Content-Type: text/plain\r\n\r\n"
        b"x\r\n"
        b"--inner--\r\n"
        b"--bnd\r\n"
        b'Content-Disposition: form-data; name="file"; filename="a.png"\r\n'
        b"Content-Type: image/png\r\n\r\n"
        b"PNGDATA\r\n"
        b"--bnd--\r\n"
    )
    fn2, ct2, tid2, raw2 = attachments_api._parse_multipart_body(
        'multipart/form-data; boundary="bnd"', mp_body
    )
    assert fn2 == "a.png"
    assert ct2 == "image/png"
    assert tid2 == expected_issue_id
    assert raw2 == b"PNGDATA"

    # Oversized raw upload raises 413 PAYLOAD_TOO_LARGE.
    raw_req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/projects/P/attachments",
            "query_string": b"",
            "headers": [(b"content-type", b"image/png")],
        }
    )
    with pytest.raises(ProblemException) as exc_big:
        attachments_api._parse_upload_body(raw_req, b"x" * (MAX_ATTACHMENT_BYTES + 1))
    assert exc_big.value.status == 413
    assert exc_big.value.code == "PAYLOAD_TOO_LARGE"

    # All raster response helper branches.
    for media_type in ("image/jpeg", "image/webp", "image/avif", "image/gif"):
        resp = attachments_api._build_raster_attachment_response(b"img", media_type, {})
        assert resp.media_type == media_type

    # Unknown media type returns octet-stream attachment disposition.
    dl_req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/attachments/test/content",
            "query_string": b"download=1",
            "headers": [],
        }
    )
    octet_resp = attachments_api._build_attachment_response(
        content=b"bin",
        raw_content_type="application/x-unknown",
        original_filename="blob.bin",
        request=dl_req,
        headers={},
    )
    assert octet_resp.media_type == "application/octet-stream"
    assert "attachment;" in octet_resp.headers["content-disposition"]

    png_dl_resp = attachments_api._build_attachment_response(
        content=b"png",
        raw_content_type="image/png",
        original_filename="pic.png",
        request=dl_req,
        headers={},
    )
    assert png_dl_resp.media_type == "image/png"
    assert "attachment;" in png_dl_resp.headers["content-disposition"]


@pytest.mark.asyncio
async def test_draft_manifest_admin_agent_guest_boundary_and_non_issue_comment_reparent_403(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Verify draft admin-agent conservation, guest redaction, and non-issue COMMENT 403."""
    ws_id = await create_workspace(db_session, name="R4Fixes WS")
    admin_id = await create_user(db_session, ws_id, handle="@r4_adm", display_name="R4 Admin")
    member_id = await create_user(db_session, ws_id, handle="@r4_mem", display_name="R4 Member")
    guest_id = await create_user(db_session, ws_id, handle="@r4_gst", display_name="R4 Guest")
    adm_agent_id = await create_agent(db_session, ws_id, display_name="R4 Admin Agent")
    await add_role_binding(
        db_session, ws_id, admin_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_id, guest_id, role="WORKSPACE_GUEST", scope_type="workspace"
    )
    proj_id = await create_project(
        db_session, ws_id, identifier="RFX", name="R4 Fixes Proj", created_by_id=admin_id
    )
    await add_role_binding(
        db_session, ws_id, admin_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session,
        ws_id,
        adm_agent_id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await add_role_binding(
        db_session, ws_id, member_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    # Give guest_id VIEW|EDIT on project so they can upload a draft attachment.
    await add_acl_entry(
        db_session,
        ws_id,
        proj_id,
        guest_id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW | Capability.EDIT),
    )
    await rebuild_era(db_session, ws_id)

    admin_ctx = PrincipalContext(
        principal_id=admin_id, workspace_id=ws_id, token_scopes=("session",)
    )
    member_ctx = PrincipalContext(
        principal_id=member_id, workspace_id=ws_id, token_scopes=("session",)
    )
    guest_ctx = PrincipalContext(
        principal_id=guest_id, workspace_id=ws_id, token_scopes=("session",)
    )

    svc = AttachmentService(LocalFilesystemBlobStore(tmp_path), b"r" * 32)
    up_mem = await svc.upload_attachment(
        db_session,
        member_ctx,
        proj_id,
        ws_id,
        None,
        "mem.png",
        _make_png_bytes("lime"),
        "image/png",
    )
    mem_att = await db_session.get(Attachment, uuid.UUID(str(up_mem["id"])))
    assert mem_att is not None

    # 1. Non-uploader admin AGENT appears in draft manifest agents[] preserving conservation.
    mem_man = await build_attachment_access_manifest(db_session, member_ctx, mem_att)
    ag_entry = next((a for a in mem_man.agents if a.principal_id == adm_agent_id), None)
    assert ag_entry is not None
    assert ag_entry.scope_summary == "Workspace Scoped"
    assert ag_entry.capabilities == ["VIEW", "ADMIN", "DELETE"]
    assert len(mem_man.users) + len(mem_man.agents) + mem_man.redacted_count >= 3

    # 2. WORKSPACE_GUEST uploader only sees themselves; admins redacted into redacted_count.
    up_gst = await svc.upload_attachment(
        db_session,
        guest_ctx,
        proj_id,
        ws_id,
        None,
        "gst.png",
        _make_png_bytes("cyan"),
        "image/png",
    )
    gst_att = await db_session.get(Attachment, uuid.UUID(str(up_gst["id"])))
    assert gst_att is not None
    gst_man = await build_attachment_access_manifest(db_session, guest_ctx, gst_att)
    assert [u.principal_id for u in gst_man.users] == [guest_id]
    assert gst_man.agents == []
    assert gst_man.redacted_count >= 2
    assert "R4 Admin" not in str(gst_man.model_dump())

    # 3. Reparent onto non-ISSUE (Doc) with COMMENT-only target raises 403 INSUFFICIENT_CAPABILITY.
    src_iss, _ = await issue_svc.create_issue(
        db_session, admin_ctx, "RFX", IssueCreate(summary="Source Issue")
    )
    src_iss_id = uuid.UUID(str(src_iss.id))
    dst_doc, _ = await doc_svc.create_doc(
        db_session,
        admin_ctx,
        DocCreate(title="CommentOnly Doc", body_markdown="doc body", project_id=proj_id),
    )
    # Deny EDIT on dst_doc for member_id while keeping VIEW|COMMENT allowed.
    await add_acl_entry(
        db_session,
        ws_id,
        dst_doc.id,
        member_id,
        effect="DENY",
        capability_mask=int(Capability.EDIT),
    )
    await rebuild_era(db_session, ws_id)

    up_src = await svc.upload_attachment(
        db_session,
        member_ctx,
        proj_id,
        ws_id,
        src_iss_id,
        "src.png",
        _make_png_bytes("pink"),
        "image/png",
    )
    src_att_id = uuid.UUID(str(up_src["id"]))
    with pytest.raises(ProblemException) as exc_403:
        await reparent_attachment(
            db_session,
            member_ctx,
            src_att_id,
            new_owner_id=dst_doc.id,
            new_owner_type=ObjectKind.DOC,
        )
    assert exc_403.value.status == 403
    assert exc_403.value.code == "INSUFFICIENT_CAPABILITY"


@pytest.mark.asyncio
async def test_page_manifest_excludes_page_only_group_and_draft_shows_rb_admin_grp(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Verify Page parent-Doc group VIEW intersection and draft RB admin group visibility."""
    ws_id = await create_workspace(db_session, name="R3Fixes WS")
    admin_id = await create_user(db_session, ws_id, handle="@r3_adm", display_name="R3 Admin")
    uploader_id = await create_user(db_session, ws_id, handle="@r3_upl", display_name="R3 Uploader")
    guest_id = await create_user(db_session, ws_id, handle="@r3_gst", display_name="R3 Guest")
    pg_member_id = await create_user(db_session, ws_id, handle="@r3_pgm", display_name="R3 PGM")
    grp_admin_member_id = await create_user(
        db_session, ws_id, handle="@r3_gam", display_name="R3 GroupAdminMem"
    )
    page_only_grp_id = await create_group(db_session, ws_id, name="PageOnlyGroup")
    rb_admin_grp_id = await create_group(db_session, ws_id, name="ProjAdminsGrp")
    await add_group_member(db_session, ws_id, page_only_grp_id, pg_member_id)
    await add_group_member(db_session, ws_id, rb_admin_grp_id, grp_admin_member_id)

    proj_id = await create_project(
        db_session, ws_id, identifier="R3FX", name="R3 Fixes Proj", created_by_id=admin_id
    )
    await add_role_binding(
        db_session, ws_id, admin_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session,
        ws_id,
        rb_admin_grp_id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await add_role_binding(
        db_session, ws_id, uploader_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, guest_id, role="WORKSPACE_GUEST", scope_type="workspace"
    )
    await add_acl_entry(
        db_session,
        ws_id,
        proj_id,
        guest_id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW | Capability.EDIT),
    )

    doc_id, page_id = await _seed_doc_with_page(db_session, ws_id, proj_id, admin_id, "r3-parent")
    # Grant PageOnlyGroup direct ALLOW VIEW strictly on child Page P (no grant on parent Doc D).
    await add_acl_entry(
        db_session,
        ws_id,
        page_id,
        page_only_grp_id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW),
    )
    await rebuild_era(db_session, ws_id)

    store = LocalFilesystemBlobStore(tmp_path / "r3_blobs")
    svc = AttachmentService(store, b"\x55" * 32)
    admin_ctx = PrincipalContext(
        principal_id=admin_id, workspace_id=ws_id, token_scopes=("session",)
    )
    uploader_ctx = PrincipalContext(
        principal_id=uploader_id, workspace_id=ws_id, token_scopes=("session",)
    )
    guest_ctx = PrincipalContext(
        principal_id=guest_id, workspace_id=ws_id, token_scopes=("session",)
    )

    key_p, sha_p = store.store(_make_png_bytes("teal"))
    page_att = Attachment(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        owner_object_id=page_id,
        owner_object_type=ObjectKind.PAGE,
        uploaded_by_id=admin_id,
        original_filename="page-only.png",
        content_type="image/png",
        byte_size=10,
        blob_sha256=sha_p,
        storage_key=key_p,
    )
    db_session.add(page_att)
    await db_session.flush()

    # 1a. PageOnlyGroup lacks VIEW on parent Doc D -> excluded from Page attachment manifest.
    pa_man_before = await build_attachment_access_manifest(db_session, admin_ctx, page_att)
    assert all(g.principal_id != page_only_grp_id for g in pa_man_before.groups)
    assert all(u.principal_id != pg_member_id for u in pa_man_before.users)

    # 1b. Granting VIEW on parent Doc D too -> PageOnlyGroup appears with VIEW.
    await add_acl_entry(
        db_session,
        ws_id,
        doc_id,
        page_only_grp_id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW),
    )
    await rebuild_era(db_session, ws_id)
    pa_man_after = await build_attachment_access_manifest(db_session, admin_ctx, page_att)
    pg_entry = next((g for g in pa_man_after.groups if g.principal_id == page_only_grp_id), None)
    assert pg_entry is not None
    assert "VIEW" in pg_entry.capabilities

    # 2. Draft attachment manifests under SET LOCAL ROLE kanban_app (FORCE RLS):
    # RoleBinding-backed PROJECT_ADMIN group (no PrincipalRoleLabel) is visible to
    # non-admin MEMBER uploader and hidden from WORKSPACE_GUEST uploader.
    up_mem = await svc.upload_attachment(
        db_session,
        uploader_ctx,
        proj_id,
        ws_id,
        None,
        "member-draft.png",
        _make_png_bytes("gold"),
        "image/png",
    )
    up_gst = await svc.upload_attachment(
        db_session,
        guest_ctx,
        proj_id,
        ws_id,
        None,
        "guest-draft.png",
        _make_png_bytes("silver"),
        "image/png",
    )
    mem_att_id = uuid.UUID(str(up_mem["id"]))
    gst_att_id = uuid.UUID(str(up_gst["id"]))

    async with db_session.begin_nested():
        await db_session.execute(text("SET LOCAL ROLE kanban_app"))
        await db_session.execute(
            text(
                "SELECT set_config('app.workspace_id', :ws, true), "
                "set_config('app.principal_id', :p, true), "
                "set_config('app.aal_level', '1', true), "
                "set_config('app.token_scopes', 'session', true)"
            ),
            {"ws": str(ws_id), "p": str(uploader_id)},
        )
        mem_att = await db_session.get(Attachment, mem_att_id)
        assert mem_att is not None
        mem_man = await build_attachment_access_manifest(db_session, uploader_ctx, mem_att)
        assert any(g.principal_id == rb_admin_grp_id for g in mem_man.groups)

    async with db_session.begin_nested():
        await db_session.execute(text("SET LOCAL ROLE kanban_app"))
        await db_session.execute(
            text(
                "SELECT set_config('app.workspace_id', :ws, true), "
                "set_config('app.principal_id', :p, true), "
                "set_config('app.aal_level', '1', true), "
                "set_config('app.token_scopes', 'session', true)"
            ),
            {"ws": str(ws_id), "p": str(guest_id)},
        )
        gst_att = await db_session.get(Attachment, gst_att_id)
        assert gst_att is not None
        gst_man = await build_attachment_access_manifest(db_session, guest_ctx, gst_att)
        assert all(g.principal_id != rb_admin_grp_id for g in gst_man.groups)
        assert [u.principal_id for u in gst_man.users] == [guest_id]
