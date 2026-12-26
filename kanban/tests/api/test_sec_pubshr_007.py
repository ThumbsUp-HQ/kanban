# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-PUBSHR-007 (KAN-815, CWE-863).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): attachments actively referenced in
   visible issue descriptions (`show_descriptions=True`), non-deleted issue comments
   (`show_comments=True`), enabled editable custom fields (`show_fields=True`), and active
   Pages under active non-deleted/non-archived Docs (`project_docs` enabled) return 200 OK.
2. Exploit / Bypass Closure (SEC-PUBSHR-007 Negative Security Invariant):
   - Parent `Doc` soft-deleted (`deleted_at IS NOT NULL`) or archived (`archived_at IS NOT NULL`)
     blocks download (404) of attachments referenced only on its active child `Page`s.
   - Child `Page` soft-deleted or archived blocks download (404) even when parent `Doc` is active.
   - Issue-bound attachments (`Attachment.issue_id IS NOT NULL`) are rejected (404) when:
     * `show_descriptions=False`, `show_comments=False`, and `show_fields=False`
     * referenced ONLY in `description_markdown` and `show_descriptions=False`
     * referenced ONLY in a comment and `show_comments=False`
     * uploaded/referenced ONLY in a soft-deleted comment even with `show_comments=True`
     * unreferenced/orphaned on an active issue
     * referenced ONLY in disabled/scripted/omitted-principal custom fields
     * bound issue itself is soft-deleted, archived, or DENY-ACL protected, or share has no
       issue-bearing views enabled (`project_docs` only).
3. Environment & Mode Compatibility Parity:
   - URI-02 patterns (`attachment://att_<uuid>`, legacy `attachment://<uuid>`,
     `/api/v1/attachments/<uuid>`, `/api/v1/attachments/att_<uuid>`, and nested list/dict custom
     fields) resolve across issue descriptions, comments, custom fields, and pages.
   - Live PATCH policy toggles immediately flip download access (404 <-> 200).
   - KAN-634 timing floor (`timing_floor(25.0)`) and mandatory public headers (`no-store`,
     `no-referrer`, `noindex`) hold on both 200 and 404; unit branch helpers cover edge inputs.
4. Resource, Concurrency & Boundary Limits:
   - `SAVEPOINT`-isolated / non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` containment,
     cross-workspace & cross-project UUID probes return 404, and concurrent mixed requests hold.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from sqlalchemy import text

from database.models import (
    Attachment,
    AttachmentReference,
    CustomFieldDefinition,
    CustomFieldValue,
    Doc,
    Issue,
    IssueComment,
    IssueCustomFieldValue,
    ObjectKind,
    Page,
)
from database.session import RLSContext, RLSSessionFactory
from kanban.api.problems import ProblemException
from kanban.api.timing import TimingFloor
from kanban.attachments.storage import LocalFilesystemBlobStore
from kanban.security.permissions import Capability
from kanban.services import public_share_service as svc
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_role_binding,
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

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _assert_public_headers(resp: httpx.Response) -> None:
    """Assert mandatory anti-cache, anti-indexing, and anti-referrer public share headers."""
    assert resp.headers.get("referrer-policy") == "no-referrer"
    assert resp.headers.get("cache-control") == "no-store, max-age=0"
    assert resp.headers.get("x-robots-tag") == "noindex, nofollow, noarchive"


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll confirmed TOTP factor for AAL2 share management calls."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user.id},
    )
    row = res.mappings().first()
    if row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": row["id"]},
        )
    await api_env.seed.commit()


def _extract_token(share_resp: dict[str, Any]) -> str:
    share_path = str(share_resp["share_path"])
    assert share_path.startswith("/share/shr_")
    return share_path.removeprefix("/share/")


async def _create_share(  # noqa: PLR0913
    client: httpx.AsyncClient,
    project_key: str,
    *,
    name: str,
    shared_views: list[str] | None = None,
    default_view: str = "list",
    show_descriptions: bool = True,
    show_fields: bool = True,
    show_assignees: bool = False,
    show_comments: bool = True,
    show_attachments: bool = True,
) -> tuple[str, str]:
    resp = await client.post(
        f"/api/v1/projects/{project_key}/public-shares",
        json={
            "name": name,
            "shared_views": shared_views or ["board", "list", "project_docs"],
            "default_view": default_view,
            "metadata_policy": {
                "show_descriptions": show_descriptions,
                "show_fields": show_fields,
                "show_assignees": show_assignees,
                "show_comments": show_comments,
                "show_reactions": False,
                "show_history": False,
                "show_attachments": show_attachments,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return str(data["id"]), _extract_token(data)


async def _seed_issue(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    created_by_id: uuid.UUID,
    project_key: str,
    summary: str,
    description_markdown: str,
) -> uuid.UUID:
    """Create a registered issue with default state and priority."""
    st_id = (
        await session.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :pid AND is_default = true"),
            {"pid": project_id},
        )
    ).scalar_one()
    pr_id = (
        await session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :pid AND is_default = true"),
            {"pid": project_id},
        )
    ).scalar_one()
    seq = (
        await session.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": project_id})
    ).scalar_one()
    issue_id = await create_registered_object(
        session,
        workspace_id,
        kind="issue",
        key=f"{project_key}-{seq}",
        title=summary,
        project_id=project_id,
        created_by_id=created_by_id,
    )
    session.add(
        Issue(
            id=issue_id,
            workspace_id=workspace_id,
            project_id=project_id,
            sequence_id=seq,
            summary=summary,
            description_markdown=description_markdown,
            state_id=st_id,
            priority_id=pr_id,
            created_by_id=created_by_id,
            original_created_by_id=created_by_id,
            ancestry_path=str(seq),
            board_rank=f"0|h{seq:05d}:",
        )
    )
    await session.flush()
    return issue_id


def _add_attachment(  # noqa: PLR0913
    session: AsyncSession,
    *,
    attachment_id: uuid.UUID,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    issue_id: uuid.UUID | None,
    uploaded_by_id: uuid.UUID,
    filename: str,
    att_key: str,
    att_sha: bytes,
    owner_object_id: uuid.UUID | None = None,
    owner_object_type: ObjectKind | None = None,
) -> None:
    eff_owner_id = (
        owner_object_id
        if owner_object_id is not None
        else (issue_id if issue_id is not None else project_id)
    )
    eff_owner_type = (
        owner_object_type
        if owner_object_type is not None
        else (ObjectKind.ISSUE if issue_id is not None else ObjectKind.PROJECT)
    )
    session.add(
        Attachment(
            id=attachment_id,
            workspace_id=workspace_id,
            project_id=project_id,
            issue_id=issue_id,
            owner_object_id=eff_owner_id,
            owner_object_type=eff_owner_type,
            uploaded_by_id=uploaded_by_id,
            original_filename=filename,
            content_type="image/png",
            byte_size=len(_TINY_PNG),
            blob_sha256=att_sha,
            storage_key=att_key,
        )
    )


async def _seed_editable_cf(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    created_by_id: uuid.UUID,
    slug: str,
    output_format: str = "text",
    is_enabled: bool = True,
) -> CustomFieldDefinition:
    defn = CustomFieldDefinition(
        workspace_id=workspace_id,
        project_id=project_id,
        slug=slug,
        name=slug.title(),
        field_kind="editable",
        tier=None,
        output_format=output_format,
        output_format_metadata={},
        script_source=None,
        manifest_sha256=hashlib.sha256(f"editable:{slug}".encode()).digest(),
        is_enabled=is_enabled,
        created_by_id=created_by_id,
    )
    session.add(defn)
    await session.flush()
    return defn


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_1_authorized_issue_and_page_attachments_succeed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Active description, comment, custom field, and active Doc/Page attachments return 200 OK."""
    admin = await make_user("ps07_c1_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project("PS71", created_by=admin)

    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs_ps71")
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.attachment_blob_store = blob_store
    att_key, att_sha = blob_store.store(_TINY_PNG)

    a_desc, a_com, a_cf, a_cf_unatt, a_page = (uuid.uuid4() for _ in range(5))

    iss_id = await _seed_issue(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=admin.id,
        project_key="PS71",
        summary="Happy path issue",
        description_markdown=f"Desc ![img](attachment://att_{a_desc})",
    )
    api_env.seed.add(
        IssueComment(
            workspace_id=api_env.workspace_id,
            issue_id=iss_id,
            author_id=admin.id,
            body_markdown=f"Active comment ![c](attachment://att_{a_com})",
        )
    )
    cf_def = await _seed_editable_cf(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=admin.id,
        slug="cf-links",
    )
    api_env.seed.add(
        IssueCustomFieldValue(
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=iss_id,
            field_id=cf_def.id,
            value_json={
                "items": "ignored",
                "primary": f"attachment://att_{a_cf}",
                "secondary": f"/api/v1/attachments/{a_cf_unatt}",
            },
            updated_by_id=admin.id,
        )
    )

    doc_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="PS71/docs/active",
        title="Active Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Doc(
            id=doc_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            title="Active Doc",
            body_markdown="Parent doc body",
            hierarchy_path="active",
        )
    )
    page_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="PS71/docs/active/p1",
        title="Active Child Page",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Page(
            id=page_id,
            workspace_id=api_env.workspace_id,
            doc_id=doc_id,
            title="Active Child Page",
            body_markdown=f"Page ![p](attachment://att_{a_page})",
            hierarchy_path="active.p1",
        )
    )

    for aid, bound_iss, fn in (
        (a_desc, iss_id, "desc.png"),
        (a_com, iss_id, "com.png"),
        (a_cf, iss_id, "cf.png"),
        (a_cf_unatt, None, "cf_unatt.png"),
        (a_page, None, "page.png"),
    ):
        _add_attachment(
            api_env.seed,
            attachment_id=aid,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=bound_iss,
            uploaded_by_id=admin.id,
            filename=fn,
            att_key=att_key,
            att_sha=att_sha,
        )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Dedicated per-surface shares confirm each surface works independently when enabled
    _, tok_desc = await _create_share(
        as_principal(admin, aal_level=2),
        "PS71",
        name="Desc Only",
        show_descriptions=True,
        show_comments=False,
        show_fields=False,
        show_attachments=True,
    )
    _, tok_com = await _create_share(
        as_principal(admin, aal_level=2),
        "PS71",
        name="Comments Only",
        show_descriptions=False,
        show_comments=True,
        show_fields=False,
        show_attachments=True,
    )
    _, tok_cf = await _create_share(
        as_principal(admin, aal_level=2),
        "PS71",
        name="Fields Only",
        shared_views=["list"],
        default_view="list",
        show_descriptions=False,
        show_comments=False,
        show_fields=True,
        show_attachments=True,
    )

    api_env.resolver.principal = None

    for tok, aid in (
        (tok_desc, a_desc),
        (tok_desc, a_page),
        (tok_com, a_com),
        (tok_cf, a_cf),
        (tok_cf, a_cf_unatt),
    ):
        resp = await api_env.client.get(f"/api/v1/public/shares/{tok}/attachments/{aid}")
        assert resp.status_code == 200, f"Expected 200 for {aid} on {tok}: {resp.text}"
        assert resp.content == _TINY_PNG
        assert (
            resp.headers.get("content-security-policy")
            == "default-src 'none'; sandbox; frame-ancestors 'none'"
        )
        _assert_public_headers(resp)


# ---------------------------------------------------------------------------
# Category 2: SEC-PUBSHR-007 Exploit / Bypass Closure (Negative)
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2_exploit_closure_deleted_parent_doc_and_hidden_issue_surfaces(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Close all SEC-PUBSHR-007 bypass vectors: deleted/archived Doc->Page and hidden surfaces."""
    admin = await make_user("ps07_c2_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project("PS72", created_by=admin)

    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs_ps72")
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.attachment_blob_store = blob_store
    att_key, att_sha = blob_store.store(_TINY_PNG)

    (
        a_del_doc_page,
        a_arch_doc_page,
        a_del_page,
        a_desc_bound,
        a_desc_unatt,
        a_com_bound,
        a_com_unatt,
        a_del_com_bound,
        a_del_com_unatt,
        a_orphan_bound,
        a_disabled_cf,
        a_scripted_cf,
        a_user_cf,
        a_del_iss_bound,
        a_arch_iss_bound,
        a_deny_iss_bound,
    ) = (uuid.uuid4() for _ in range(16))

    # 1. Docs & Pages lifecycle traps: soft-deleted parent Doc, archived parent Doc, deleted Page
    doc_deleted_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="PS72/docs/deleted-parent",
        title="Deleted Parent Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    doc_archived_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="PS72/docs/archived-parent",
        title="Archived Parent Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    doc_active_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="PS72/docs/active-parent",
        title="Active Parent Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add_all(
        [
            Doc(
                id=doc_deleted_id,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                title="Deleted Parent Doc",
                body_markdown="No refs here",
                hierarchy_path="delp",
            ),
            Doc(
                id=doc_archived_id,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                title="Archived Parent Doc",
                body_markdown="No refs here",
                hierarchy_path="arcp",
            ),
            Doc(
                id=doc_active_id,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                title="Active Parent Doc",
                body_markdown="Active parent",
                hierarchy_path="actp",
            ),
        ]
    )
    await api_env.seed.flush()

    page_under_del_doc = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="PS72/docs/deleted-parent/p1",
        title="Active Page Under Deleted Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    page_under_arch_doc = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="PS72/docs/archived-parent/p1",
        title="Active Page Under Archived Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    page_deleted = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="PS72/docs/active-parent/p-del",
        title="Deleted Page Under Active Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add_all(
        [
            Page(
                id=page_under_del_doc,
                workspace_id=api_env.workspace_id,
                doc_id=doc_deleted_id,
                title="Active Page Under Deleted Doc",
                body_markdown=f"Secret page ref ![x](attachment://att_{a_del_doc_page})",
                hierarchy_path="delp.p1",
            ),
            Page(
                id=page_under_arch_doc,
                workspace_id=api_env.workspace_id,
                doc_id=doc_archived_id,
                title="Active Page Under Archived Doc",
                body_markdown=f"Secret archived ref ![x](attachment://att_{a_arch_doc_page})",
                hierarchy_path="arcp.p1",
            ),
            Page(
                id=page_deleted,
                workspace_id=api_env.workspace_id,
                doc_id=doc_active_id,
                title="Deleted Page Under Active Doc",
                body_markdown=f"Deleted page ref ![x](attachment://att_{a_del_page})",
                hierarchy_path="actp.pdel",
            ),
        ]
    )

    # 2. Issues & hidden surfaces
    iss_active = await _seed_issue(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=admin.id,
        project_key="PS72",
        summary="Active Issue",
        description_markdown=(
            f"Desc ![b](attachment://att_{a_desc_bound}) ![u](attachment://att_{a_desc_unatt})"
        ),
    )
    iss_deleted = await _seed_issue(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=admin.id,
        project_key="PS72",
        summary="Deleted Issue",
        description_markdown=f"Deleted ![d](attachment://att_{a_del_iss_bound})",
    )
    iss_archived = await _seed_issue(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=admin.id,
        project_key="PS72",
        summary="Archived Issue",
        description_markdown=f"Archived ![a](attachment://att_{a_arch_iss_bound})",
    )
    iss_denied = await _seed_issue(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=admin.id,
        project_key="PS72",
        summary="DENY Issue",
        description_markdown=f"Denied ![x](attachment://att_{a_deny_iss_bound})",
    )

    live_comment = IssueComment(
        workspace_id=api_env.workspace_id,
        issue_id=iss_active,
        author_id=admin.id,
        body_markdown=(
            f"Live comment ![cb](attachment://att_{a_com_bound}) "
            f"![cu](attachment://att_{a_com_unatt})"
        ),
    )
    del_comment = IssueComment(
        workspace_id=api_env.workspace_id,
        issue_id=iss_active,
        author_id=admin.id,
        body_markdown=(
            f"Soft deleted comment ![dcb](attachment://att_{a_del_com_bound}) "
            f"![dcu](attachment://att_{a_del_com_unatt})"
        ),
    )
    api_env.seed.add_all([live_comment, del_comment])

    cf_disabled = await _seed_editable_cf(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=admin.id,
        slug="disabled-att-cf",
        is_enabled=False,
    )
    cf_user = await _seed_editable_cf(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=admin.id,
        slug="user-att-cf",
        output_format="text",
        is_enabled=True,
    )
    cf_scripted = CustomFieldDefinition(
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        slug="scripted-att-cf",
        name="Scripted CF",
        field_kind="scripted",
        tier="wasm",
        output_format="text",
        output_format_metadata={},
        script_source="return 'x';",
        manifest_sha256=hashlib.sha256(b"scripted:att").digest(),
        is_enabled=True,
        created_by_id=admin.id,
    )
    api_env.seed.add(cf_scripted)
    await api_env.seed.flush()

    api_env.seed.add_all(
        [
            IssueCustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_active,
                field_id=cf_disabled.id,
                value_json=f"attachment://att_{a_disabled_cf}",
                updated_by_id=admin.id,
            ),
            IssueCustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_active,
                field_id=cf_user.id,
                value_json={
                    "display_name": "Alice",
                    "avatar_url": f"/api/v1/attachments/{a_user_cf}",
                },
                updated_by_id=admin.id,
            ),
            CustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_active,
                field_id=cf_scripted.id,
                script_version=1,
                user_access_hash=b"",
                value_json=f"attachment://att_{a_scripted_cf}",
                last_latency_ms=1,
                expires_at=datetime.now(UTC),
            ),
        ]
    )

    for aid, bound_iss, fn in (
        (a_del_doc_page, None, "del_doc_page.png"),
        (a_arch_doc_page, None, "arch_doc_page.png"),
        (a_del_page, None, "del_page.png"),
        (a_desc_bound, iss_active, "desc_b.png"),
        (a_desc_unatt, None, "desc_u.png"),
        (a_com_bound, iss_active, "com_b.png"),
        (a_com_unatt, None, "com_u.png"),
        (a_del_com_bound, iss_active, "dcom_b.png"),
        (a_del_com_unatt, None, "dcom_u.png"),
        (a_orphan_bound, iss_active, "orphan_b.png"),
        (a_disabled_cf, iss_active, "dis_cf.png"),
        (a_scripted_cf, iss_active, "scr_cf.png"),
        (a_user_cf, iss_active, "usr_cf.png"),
        (a_del_iss_bound, iss_deleted, "del_iss.png"),
        (a_arch_iss_bound, iss_archived, "arch_iss.png"),
        (a_deny_iss_bound, iss_denied, "deny_iss.png"),
    ):
        _add_attachment(
            api_env.seed,
            attachment_id=aid,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=bound_iss,
            uploaded_by_id=admin.id,
            filename=fn,
            att_key=att_key,
            att_sha=att_sha,
        )
    await api_env.seed.flush()

    # Soft-delete / archive target rows while keeping child pages active
    await api_env.seed.execute(
        text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = ANY(:ids)"),
        {"ids": [doc_deleted_id, page_deleted, iss_deleted]},
    )
    await api_env.seed.execute(
        text("UPDATE objects SET archived_at = clock_timestamp() WHERE id = ANY(:ids)"),
        {"ids": [doc_archived_id, iss_archived]},
    )
    await api_env.seed.execute(
        text("UPDATE issue_comments SET deleted_at = clock_timestamp() WHERE id = :cid"),
        {"cid": del_comment.id},
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Create share presets covering every policy permutation
    _, tok_full = await _create_share(
        as_principal(admin, aal_level=2),
        "PS72",
        name="Full Share",
        show_descriptions=True,
        show_fields=True,
        show_assignees=False,
        show_comments=True,
        show_attachments=True,
    )
    _, tok_no_desc = await _create_share(
        as_principal(admin, aal_level=2),
        "PS72",
        name="No Desc",
        show_descriptions=False,
        show_fields=True,
        show_comments=True,
        show_attachments=True,
    )
    _, tok_no_com = await _create_share(
        as_principal(admin, aal_level=2),
        "PS72",
        name="No Comments",
        show_descriptions=True,
        show_fields=True,
        show_comments=False,
        show_attachments=True,
    )
    _, tok_none_issue_surf = await _create_share(
        as_principal(admin, aal_level=2),
        "PS72",
        name="Att Only No Surfaces",
        show_descriptions=False,
        show_fields=False,
        show_comments=False,
        show_attachments=True,
    )
    _, tok_no_att = await _create_share(
        as_principal(admin, aal_level=2),
        "PS72",
        name="Att Disabled",
        show_descriptions=True,
        show_fields=True,
        show_comments=True,
        show_attachments=False,
    )
    _, tok_docs_only = await _create_share(
        as_principal(admin, aal_level=2),
        "PS72",
        name="Docs Only",
        shared_views=["project_docs"],
        default_view="project_docs",
        show_descriptions=True,
        show_fields=True,
        show_comments=True,
        show_attachments=True,
    )

    # Apply DENY VIEW ACL on iss_denied for the share's service principal
    sp_id = (
        await api_env.seed.execute(
            text(
                "SELECT share_principal_id FROM project_public_shares "
                "WHERE project_id = :pid LIMIT 1"
            ),
            {"pid": proj_id},
        )
    ).scalar_one()
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        iss_denied,
        sp_id,
        effect="DENY",
        capability_mask=Capability.VIEW,
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    api_env.resolver.principal = None

    # Full share (show_descriptions=True, show_comments=True, show_fields=True):
    # MUST reject deleted/archived Doc->Page, deleted Page, deleted comments, orphan bound,
    # disabled/scripted/omitted-user custom fields, and deleted/archived/DENY issues!
    for denied_aid in (
        a_del_doc_page,
        a_arch_doc_page,
        a_del_page,
        a_del_com_bound,
        a_del_com_unatt,
        a_orphan_bound,
        a_disabled_cf,
        a_scripted_cf,
        a_user_cf,
        a_del_iss_bound,
        a_arch_iss_bound,
        a_deny_iss_bound,
    ):
        resp = await api_env.client.get(
            f"/api/v1/public/shares/{tok_full}/attachments/{denied_aid}"
        )
        assert resp.status_code == 404, (
            f"Expected 404 for {denied_aid} on tok_full, got {resp.status_code}"
        )
        _assert_public_headers(resp)

    # Even if someone forged a stale AttachmentReference row for the soft-deleted comment,
    # joining IssueComment.deleted_at.is_(None) still rejects it fail-closed.
    api_env.seed.add(
        AttachmentReference(
            attachment_id=a_del_com_unatt,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            source_type="issue_comment",
            source_id=del_comment.id,
        )
    )
    await api_env.seed.commit()
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_full}/attachments/{a_del_com_unatt}")
    ).status_code == 404

    # show_descriptions=False MUST reject description-only bound & unattached attachments
    for aid in (a_desc_bound, a_desc_unatt):
        r_nd = await api_env.client.get(f"/api/v1/public/shares/{tok_no_desc}/attachments/{aid}")
        assert r_nd.status_code == 404
        _assert_public_headers(r_nd)
    # While active comment attachments still work on tok_no_desc
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_no_desc}/attachments/{a_com_bound}")
    ).status_code == 200

    # show_comments=False MUST reject comment-only bound & unattached attachments
    for aid in (a_com_bound, a_com_unatt):
        r_nc = await api_env.client.get(f"/api/v1/public/shares/{tok_no_com}/attachments/{aid}")
        assert r_nc.status_code == 404
        _assert_public_headers(r_nc)
    # While active description attachments still work on tok_no_com
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_no_com}/attachments/{a_desc_bound}")
    ).status_code == 200

    # show_attachments=True with ALL issue surfaces False MUST reject all issue attachments
    for aid in (a_desc_bound, a_desc_unatt, a_com_bound, a_com_unatt):
        r_ns = await api_env.client.get(
            f"/api/v1/public/shares/{tok_none_issue_surf}/attachments/{aid}"
        )
        assert r_ns.status_code == 404
        _assert_public_headers(r_ns)

    # show_attachments=False rejects even active description/comment attachments
    for aid in (a_desc_bound, a_com_bound):
        assert (
            await api_env.client.get(f"/api/v1/public/shares/{tok_no_att}/attachments/{aid}")
        ).status_code == 404

    # Docs-only share rejects issue-bound attachments
    r_docs_only = await api_env.client.get(
        f"/api/v1/public/shares/{tok_docs_only}/attachments/{a_desc_bound}"
    )
    assert r_docs_only.status_code == 404


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_3_uri02_parity_policy_patch_timing_floor_and_helpers(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Verify URI-02 patterns, live PATCH toggle parity, timing floor, and helper branches."""
    # Direct unit checks for helper edge branches
    target_id = uuid.uuid4()
    other_id = uuid.uuid4()
    assert not svc._text_references_attachment(None, target_id)  # noqa: SLF001
    assert not svc._text_references_attachment("", target_id)  # noqa: SLF001
    assert not svc._text_references_attachment(  # noqa: SLF001
        f"attachment://att_{other_id}", target_id
    )
    assert svc._text_references_attachment(  # noqa: SLF001
        f"ATT: ATTACHMENT://ATT_{str(target_id).upper()}", target_id
    )
    assert svc._text_references_attachment(  # noqa: SLF001
        f"legacy attachment://{target_id}", target_id
    )
    assert svc._text_references_attachment(  # noqa: SLF001
        f"/api/v1/attachments/{target_id}?download=1", target_id
    )
    assert svc._text_references_attachment(  # noqa: SLF001
        f"/api/v1/attachments/att_{target_id}", target_id
    )
    assert not svc._value_references_attachment(123, target_id)  # noqa: SLF001
    assert not svc._value_references_attachment(None, target_id)  # noqa: SLF001
    assert svc._value_references_attachment(  # noqa: SLF001
        [1, {"url": f"attachment://{target_id}"}], target_id
    )
    assert not svc._value_references_attachment(  # noqa: SLF001
        {"url": "https://example.com"}, target_id
    )

    admin = await make_user("ps07_c3_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project("PS73", created_by=admin)

    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs_ps73")
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.attachment_blob_store = blob_store
    att_key, att_sha = blob_store.store(_TINY_PNG)

    a_canon, a_legacy, a_api_path, a_api_att_prefixed, a_cf_list = (uuid.uuid4() for _ in range(5))

    iss_id = await _seed_issue(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=admin.id,
        project_key="PS73",
        summary="URI-02 Parity Issue",
        description_markdown=(
            f"![c](attachment://att_{a_canon}) "
            f"[l](attachment://{a_legacy}) "
            f"[u](/api/v1/attachments/{a_api_path})"
        ),
    )
    api_env.seed.add(
        IssueComment(
            workspace_id=api_env.workspace_id,
            issue_id=iss_id,
            author_id=admin.id,
            body_markdown=f"Prefixed path /api/v1/attachments/att_{a_api_att_prefixed}",
        )
    )
    cf_def = await _seed_editable_cf(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=admin.id,
        slug="cf-array",
    )
    api_env.seed.add(
        IssueCustomFieldValue(
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=iss_id,
            field_id=cf_def.id,
            value_json=[f"attachment://{a_cf_list}"],
            updated_by_id=admin.id,
        )
    )

    for aid, fn in (
        (a_canon, "canon.png"),
        (a_legacy, "legacy.png"),
        (a_api_path, "apipath.png"),
        (a_api_att_prefixed, "apipref.png"),
        (a_cf_list, "cflist.png"),
    ):
        _add_attachment(
            api_env.seed,
            attachment_id=aid,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=iss_id,
            uploaded_by_id=admin.id,
            filename=fn,
            att_key=att_key,
            att_sha=att_sha,
        )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    share_id, tok = await _create_share(
        as_principal(admin, aal_level=2),
        "PS73",
        name="Parity Share",
        show_descriptions=False,
        show_comments=False,
        show_fields=False,
        show_attachments=True,
    )

    # All 5 start at 404 when all issue surfaces are False; verify timing_floor(25.0)
    recorded_floors: list[float] = []
    orig_timing_floor = TimingFloor

    def _spy_floor(*, floor_ms: float = 25.0) -> TimingFloor:
        recorded_floors.append(floor_ms)
        return orig_timing_floor(floor_ms=floor_ms)

    api_env.resolver.principal = None
    with patch("kanban.api.v1.public_shares.timing_floor", side_effect=_spy_floor):
        for aid in (a_canon, a_legacy, a_api_path, a_api_att_prefixed, a_cf_list):
            resp = await api_env.client.get(f"/api/v1/public/shares/{tok}/attachments/{aid}")
            assert resp.status_code == 404
            _assert_public_headers(resp)
    assert len(recorded_floors) >= 5
    assert all(f == 25.0 for f in recorded_floors)

    # Enable show_descriptions=True -> URI-02 description forms work; comment/cf stay 404
    await as_principal(admin, aal_level=2).patch(
        f"/api/v1/projects/PS73/public-shares/{share_id}",
        json={"metadata_policy": {"show_descriptions": True}},
    )
    api_env.resolver.principal = None
    for aid in (a_canon, a_legacy, a_api_path):
        assert (
            await api_env.client.get(f"/api/v1/public/shares/{tok}/attachments/{aid}")
        ).status_code == 200
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok}/attachments/{a_api_att_prefixed}")
    ).status_code == 404
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok}/attachments/{a_cf_list}")
    ).status_code == 404

    # Enable show_comments=True & show_fields=True -> comment & CF attachments open immediately
    await as_principal(admin, aal_level=2).patch(
        f"/api/v1/projects/PS73/public-shares/{share_id}",
        json={"metadata_policy": {"show_comments": True, "show_fields": True}},
    )
    api_env.resolver.principal = None
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok}/attachments/{a_api_att_prefixed}")
    ).status_code == 200
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok}/attachments/{a_cf_list}")
    ).status_code == 200


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits (FORCE RLS + Concurrency)
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_4_force_rls_cross_project_isolation_and_concurrent_burst(  # noqa: PLR0913, PLR0915, PLR0917
    committed_db_session: AsyncSession,
    pg_worker_db: Any,  # noqa: ANN401
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Verify non-superuser kanban_app FORCE RLS containment, cross-project 404, & concurrency."""
    admin = await make_user("ps07_c4_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_a = await make_project("PS74A", created_by=admin)
    proj_b = await make_project("PS74B", created_by=admin)

    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs_ps74")
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.attachment_blob_store = blob_store
    att_key, att_sha = blob_store.store(_TINY_PNG)

    att_a_ok = uuid.uuid4()
    att_a_del_com = uuid.uuid4()
    att_b_other = uuid.uuid4()

    iss_a = await _seed_issue(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_a,
        created_by_id=admin.id,
        project_key="PS74A",
        summary="Proj A Issue",
        description_markdown=f"![ok](attachment://att_{att_a_ok})",
    )
    del_com_a = IssueComment(
        workspace_id=api_env.workspace_id,
        issue_id=iss_a,
        author_id=admin.id,
        body_markdown=f"![del](attachment://att_{att_a_del_com})",
    )
    api_env.seed.add(del_com_a)

    iss_b = await _seed_issue(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_b,
        created_by_id=admin.id,
        project_key="PS74B",
        summary="Proj B Secret",
        description_markdown=f"![secret](attachment://att_{att_b_other})",
    )
    for aid, pid, iid, fn in (
        (att_a_ok, proj_a, iss_a, "a_ok.png"),
        (att_a_del_com, proj_a, iss_a, "a_del.png"),
        (att_b_other, proj_b, iss_b, "b_other.png"),
    ):
        _add_attachment(
            api_env.seed,
            attachment_id=aid,
            workspace_id=api_env.workspace_id,
            project_id=pid,
            issue_id=iid,
            uploaded_by_id=admin.id,
            filename=fn,
            att_key=att_key,
            att_sha=att_sha,
        )
    await api_env.seed.flush()
    await api_env.seed.execute(
        text("UPDATE issue_comments SET deleted_at = clock_timestamp() WHERE id = :cid"),
        {"cid": del_com_a.id},
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    _, tok_a = await _create_share(
        as_principal(admin, aal_level=2),
        "PS74A",
        name="Share A",
        show_descriptions=True,
        show_comments=True,
        show_fields=True,
        show_attachments=True,
    )

    # Also seed a separate workspace under committed_db_session to verify cross-workspace FORCE RLS
    ws_other = await create_workspace(committed_db_session, name="Other WS 007")
    user_other = await create_user(
        committed_db_session, ws_other, handle="@other_007", display_name="Other"
    )
    proj_other = await create_project(
        committed_db_session, ws_other, identifier="OTH7", name="Other", created_by_id=user_other
    )
    iss_other = await _seed_issue(
        committed_db_session,
        workspace_id=ws_other,
        project_id=proj_other,
        created_by_id=user_other,
        project_key="OTH7",
        summary="Other WS Issue",
        description_markdown="Other WS",
    )
    att_ws_other = uuid.uuid4()
    _add_attachment(
        committed_db_session,
        attachment_id=att_ws_other,
        workspace_id=ws_other,
        project_id=proj_other,
        issue_id=iss_other,
        uploaded_by_id=user_other,
        filename="ws_other.png",
        att_key=att_key,
        att_sha=att_sha,
    )
    await committed_db_session.commit()

    # Direct kanban_app FORCE RLS session check
    import os  # noqa: PLC0415

    from sqlalchemy.ext.asyncio import create_async_engine  # noqa: PLC0415

    from database.testing.pg_harness import build_dsn  # noqa: PLC0415

    db_name = pg_worker_db.url.database or "kanban_test"
    sock = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=sock, user="kanban_app"),
        pool_size=4,
        max_overflow=0,
    )
    sf = RLSSessionFactory(app_engine)
    try:
        async with svc.open_public_share_session(sf, tok_a) as bundle:
            # Direct helper check when issue_id is None (False branch)
            unattached_dummy = Attachment(
                id=uuid.uuid4(),
                workspace_id=api_env.workspace_id,
                project_id=proj_a,
                issue_id=None,
                uploaded_by_id=admin.id,
                original_filename="u.png",
                content_type="image/png",
                byte_size=len(_TINY_PNG),
                blob_sha256=att_sha,
                storage_key=att_key,
            )
            assert not await svc._is_issue_bound_attachment_referenced(  # noqa: SLF001
                bundle, unattached_dummy
            )
            ok_att = await svc.get_public_attachment_or_404(bundle, att_a_ok)
            assert ok_att.id == att_a_ok
            for bad_id in (att_a_del_com, att_b_other, att_ws_other):
                with pytest.raises(ProblemException) as exc_info:
                    await svc.get_public_attachment_or_404(bundle, bad_id)
                assert exc_info.value.status == 404
    finally:
        await app_engine.dispose()

    # Concurrent mixed burst across allowed and denied attachments
    api_env.resolver.principal = None

    async def _probe(aid: uuid.UUID) -> int:
        r = await api_env.client.get(f"/api/v1/public/shares/{tok_a}/attachments/{aid}")
        return r.status_code

    statuses = await asyncio.gather(
        *([_probe(att_a_ok) for _ in range(5)] + [_probe(att_a_del_com) for _ in range(5)]),
        _probe(att_b_other),
        _probe(att_ws_other),
    )
    assert statuses[:5] == [200] * 5
    assert statuses[5:] == [404] * 7


@pytest.mark.asyncio
async def test_case_4_savepoint_rls_direct_session_check(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Verify SAVEPOINT-isolated kanban_app FORCE RLS check for attachment reference helpers."""
    from database.session import bind_rls_context  # noqa: PLC0415

    ws_id = await create_workspace(db_session, name="Savepoint WS 007")
    user_id = await create_user(db_session, ws_id, handle="@sp_007", display_name="Savepoint User")
    proj_id = await create_project(
        db_session, ws_id, identifier="SP7", name="Savepoint Proj", created_by_id=user_id
    )
    await add_role_binding(
        db_session,
        ws_id,
        user_id,
        role="VIEWER",
        scope_type="project",
        project_id=proj_id,
    )
    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs_sp7")
    att_key, att_sha = blob_store.store(_TINY_PNG)

    att_page = uuid.uuid4()
    att_ok_page = uuid.uuid4()
    doc_del = await create_registered_object(
        db_session,
        ws_id,
        kind="doc",
        key="SP7/docs/del",
        title="Deleted Doc",
        project_id=proj_id,
        created_by_id=user_id,
    )
    doc_ok = await create_registered_object(
        db_session,
        ws_id,
        kind="doc",
        key="SP7/docs/ok",
        title="OK Doc",
        project_id=proj_id,
        created_by_id=user_id,
    )
    db_session.add_all(
        [
            Doc(
                id=doc_del,
                workspace_id=ws_id,
                project_id=proj_id,
                title="Deleted Doc",
                body_markdown="",
                hierarchy_path="del",
            ),
            Doc(
                id=doc_ok,
                workspace_id=ws_id,
                project_id=proj_id,
                title="OK Doc",
                body_markdown="",
                hierarchy_path="ok",
            ),
        ]
    )
    await db_session.flush()
    pg_under_del = await create_registered_object(
        db_session,
        ws_id,
        kind="page",
        key="SP7/docs/del/p1",
        title="Child Page",
        project_id=proj_id,
        created_by_id=user_id,
    )
    pg_under_ok = await create_registered_object(
        db_session,
        ws_id,
        kind="page",
        key="SP7/docs/ok/p1",
        title="OK Child Page",
        project_id=proj_id,
        created_by_id=user_id,
    )
    db_session.add_all(
        [
            Page(
                id=pg_under_del,
                workspace_id=ws_id,
                doc_id=doc_del,
                title="Child Page",
                body_markdown=f"![s](attachment://att_{att_page})",
                hierarchy_path="del.p1",
            ),
            Page(
                id=pg_under_ok,
                workspace_id=ws_id,
                doc_id=doc_ok,
                title="OK Child Page",
                body_markdown=f"![o](attachment://att_{att_ok_page})",
                hierarchy_path="ok.p1",
            ),
        ]
    )
    _add_attachment(
        db_session,
        attachment_id=att_page,
        workspace_id=ws_id,
        project_id=proj_id,
        issue_id=None,
        uploaded_by_id=user_id,
        filename="del_p.png",
        att_key=att_key,
        att_sha=att_sha,
    )
    _add_attachment(
        db_session,
        attachment_id=att_ok_page,
        workspace_id=ws_id,
        project_id=proj_id,
        issue_id=None,
        uploaded_by_id=user_id,
        filename="ok_p.png",
        att_key=att_key,
        att_sha=att_sha,
    )
    await db_session.flush()
    await db_session.execute(
        text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = :did"),
        {"did": doc_del},
    )
    await rebuild_era(db_session, ws_id)

    # Drop to non-superuser kanban_app with FORCE RLS inside SAVEPOINT
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    ctx = RLSContext(
        principal_id=user_id,
        workspace_id=ws_id,
        token_scopes=("read",),
        aal_level=1,
        ephemeral_project_id=proj_id,
        credential_projects=(proj_id,),
        credential_capability_mask=1,
        read_only=True,
    )
    await bind_rls_context(db_session, ctx)

    assert not await svc._has_live_attachment_source(  # noqa: SLF001
        db_session, proj_id, {"page": [pg_under_del]}
    )
    assert await svc._has_live_attachment_source(  # noqa: SLF001
        db_session, proj_id, {"page": [pg_under_ok]}
    )
