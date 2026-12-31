# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression tests for SEC-RBAC-012 (KAN-780).

Covers:
1. Stage-2 Capability.DELETE re-verification in execute_delete for trash and permanent_purge.
2. Enforcing token_scopes, CredentialBoundary, and explicit DENY in permanent_purge.
3. Setting kanban.allow_project_delete='on' strictly after authorization.
4. Cascading project soft-trash (and symmetric restore) across all descendant objects.
5. Group-inherited PROJECT_ADMIN visibility via PrincipalGroupClosure in /admin/trash.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from database.models import ObjectRecord
from database.models.knowledge import Doc, Page, Sticky
from database.models.projects import Cycle, Module, View
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.admin.destructive import api_admin_list_trash
from kanban.security.boundary import CredentialBoundary
from kanban.security.permissions import Capability
from kanban.services.destructive_lifecycle import (
    compute_object_blast_radius,
    execute_delete,
    request_delete,
)
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_group_member,
    add_role_binding,
    create_group,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser


async def _enroll_totp(session: AsyncSession, p_id: uuid.UUID) -> None:
    """Enroll and confirm an active TOTP factor to satisfy require_admin_aal2."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": p_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": p_id},
    )
    p_row = res.mappings().first()
    if p_row:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await session.commit()


async def _bind_rls_context(
    session: AsyncSession,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    as_kanban_app: bool = False,
) -> None:
    """Bind PostgreSQL RLS context GUCs for direct service invocations."""
    if as_kanban_app:
        await session.execute(text("SET LOCAL ROLE kanban_app"))
    await session.execute(
        text(
            "SELECT "
            "set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"p_id": str(principal_id), "w_id": str(workspace_id)},
    )


async def _seed_non_issue_descendants(
    session: AsyncSession,
    ws_id: uuid.UUID,
    proj_id: uuid.UUID,
    creator_id: uuid.UUID,
    identifier: str,
) -> list[uuid.UUID]:
    """Attach doc, page, sticky, cycle, module, and view descendants to a project."""
    doc_id = await create_registered_object(
        session,
        ws_id,
        kind="doc",
        key=f"{identifier}Doc",
        title=f"{identifier}Doc",
        project_id=proj_id,
        created_by_id=creator_id,
    )
    session.add(Doc(id=doc_id, workspace_id=ws_id, project_id=proj_id, title=f"{identifier}Doc"))
    await session.flush()

    page_id = await create_registered_object(
        session,
        ws_id,
        kind="page",
        key=f"{identifier}Page",
        title=f"{identifier}Page",
        project_id=proj_id,
        created_by_id=creator_id,
    )
    session.add(
        Page(
            id=page_id,
            workspace_id=ws_id,
            doc_id=doc_id,
            title=f"{identifier}Page",
            body_markdown="page",
            hierarchy_path=page_id.hex,
        )
    )
    sticky_id = await create_registered_object(
        session,
        ws_id,
        kind="sticky",
        key=f"{identifier}Sticky",
        title=f"{identifier}Sticky",
        project_id=proj_id,
        created_by_id=creator_id,
    )
    session.add(
        Sticky(
            id=sticky_id,
            workspace_id=ws_id,
            project_id=proj_id,
            body_markdown="sticky",
        )
    )
    cycle_id = await create_registered_object(
        session,
        ws_id,
        kind="cycle",
        key=f"{identifier}Cycle",
        title=f"{identifier}Cycle",
        project_id=proj_id,
        created_by_id=creator_id,
    )
    session.add(
        Cycle(id=cycle_id, workspace_id=ws_id, project_id=proj_id, name=f"{identifier}Cycle")
    )
    module_id = await create_registered_object(
        session,
        ws_id,
        kind="module",
        key=f"{identifier}Module",
        title=f"{identifier}Module",
        project_id=proj_id,
        created_by_id=creator_id,
    )
    session.add(
        Module(id=module_id, workspace_id=ws_id, project_id=proj_id, name=f"{identifier}Module")
    )
    view_id = await create_registered_object(
        session,
        ws_id,
        kind="view",
        key=f"{identifier}View",
        title=f"{identifier}View",
        project_id=proj_id,
        created_by_id=creator_id,
    )
    session.add(
        View(
            id=view_id,
            workspace_id=ws_id,
            project_id=proj_id,
            owner_principal_id=creator_id,
            name=f"{identifier}View",
            layout="list",
        )
    )
    return [doc_id, page_id, sticky_id, cycle_id, module_id, view_id]


async def _http_two_stage_delete(
    client: httpx.AsyncClient,
    target_kind: str,
    target: str,
    mode: str,
    reason: str,
) -> None:
    """Execute Stage-1 request and Stage-2 execute cleanly via HTTP."""
    req = await client.post(
        "/api/v1/admin/destructive:request",
        json={"target_kind": target_kind, "target": target, "mode": mode},
    )
    assert req.status_code == 200
    ex = await client.post(
        "/api/v1/admin/destructive:execute",
        json={
            "target_kind": target_kind,
            "target": target,
            "mode": mode,
            "confirmation_token": req.json()["confirmation_token"],
            "confirm_phrase": req.json()["confirm_phrase"],
            "reason": reason,
        },
    )
    assert ex.status_code == 200


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_1_authorized_cascade_trash_restore_purge_and_group_list(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized cascade project trash/restore, purge, and group trash listing."""
    s_admin = await make_user("rbac12_sa", workspace_role="WORKSPACE_ADMIN")
    pa_member = await make_user("rbac12_pa_grp")
    await _enroll_totp(api_env.seed, s_admin.id)
    await _enroll_totp(api_env.seed, pa_member.id)
    await add_role_binding(
        api_env.seed, api_env.workspace_id, s_admin.id, role="SERVER_ADMIN", scope_type="server"
    )

    proj_id = await make_project("R12C1", created_by=s_admin, roles={s_admin: "PROJECT_ADMIN"})
    other_proj = await make_project("R12OT", created_by=s_admin, roles={pa_member: "PROJECT_ADMIN"})

    sa_client = as_principal(s_admin, scopes=("session",), aal_level=2)
    iss_resp = await sa_client.post(
        "/api/v1/projects/R12C1/issues", json={"summary": "Cascade Child Issue"}
    )
    assert iss_resp.status_code == 201
    issue_id = uuid.UUID(iss_resp.json()["id"])

    other_desc = await _seed_non_issue_descendants(
        api_env.seed, api_env.workspace_id, proj_id, s_admin.id, "R12C1"
    )
    desc_ids = [issue_id, *other_desc]

    # Grant pa_member PROJECT_ADMIN on proj_id ONLY via group membership (PrincipalGroupClosure)
    grp_id = await create_group(api_env.seed, api_env.workspace_id, name="R12PATeam")
    await add_group_member(api_env.seed, api_env.workspace_id, grp_id, pa_member.id)
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        grp_id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # 1. Trash entire project via HTTP and verify ALL 7 descendant types are soft-deleted
    await _http_two_stage_delete(
        sa_client, "project", "R12C1", "trash", "Cascade soft-trash all descendants"
    )

    api_env.seed.expire_all()
    for uid in [proj_id, *desc_ids]:
        rec = await api_env.seed.get(ObjectRecord, uid)
        assert rec is not None
        assert rec.deleted_at is not None

    # 2. Group-inherited PROJECT_ADMIN lists trashed items via PrincipalGroupClosure in /admin/trash
    pa_client = as_principal(pa_member, scopes=("session",), aal_level=2)
    trash_list = await pa_client.get("/api/v1/admin/trash", params={"project_id": str(proj_id)})
    assert trash_list.status_code == 200
    returned_ids = {item["id"] for item in trash_list.json()["items"]}
    assert str(proj_id) in returned_ids
    assert str(issue_id) in returned_ids
    assert other_proj != proj_id

    # 3. Restore project and verify ALL descendants restore cleanly
    res_restore = await sa_client.post(
        f"/api/v1/admin/trash/{proj_id}:restore",
        params={"reason": "Restore complete project tree"},
    )
    assert res_restore.status_code == 200
    api_env.seed.expire_all()
    for uid in [proj_id, *desc_ids]:
        rec = await api_env.seed.get(ObjectRecord, uid)
        assert rec is not None
        assert rec.deleted_at is None

    # 4. SERVER_ADMIN with admin:destructive scope permanently purges trashed issue
    dest_sa_client = as_principal(s_admin, scopes=("admin:destructive",), aal_level=2)
    await _http_two_stage_delete(
        dest_sa_client, "issue", str(issue_id), "trash", "Trash issue before purge test"
    )
    await _http_two_stage_delete(
        dest_sa_client,
        "issue",
        str(issue_id),
        "permanent_purge",
        "Authorized permanent purge check",
    )
    api_env.seed.expire_all()
    assert await api_env.seed.get(ObjectRecord, issue_id) is None


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2a_stage2_trash_toctou_and_burned_token(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2a: Stage-2 TOCTOU fails closed after DELETE revocation and burns token."""
    s_admin = await make_user("rbac12_c2a_sa", workspace_role="WORKSPACE_ADMIN")
    pa_user = await make_user("rbac12_c2a_pa")
    await _enroll_totp(api_env.seed, s_admin.id)
    await _enroll_totp(api_env.seed, pa_user.id)
    await make_project("R12C2A", created_by=s_admin, roles={pa_user: "PROJECT_ADMIN"})

    sa_client = as_principal(s_admin, scopes=("session",), aal_level=2)
    iss_resp = await sa_client.post(
        "/api/v1/projects/R12C2A/issues", json={"summary": "TOCTOU Target"}
    )
    assert iss_resp.status_code == 201
    issue_key = iss_resp.json()["key"]
    issue_1 = uuid.UUID(iss_resp.json()["id"])

    # Stage-1 -> Stage-2 TOCTOU in mode='trash' after Capability.DELETE revoked via ACL DENY
    pa_client = as_principal(pa_user, scopes=("session",), aal_level=2)
    req_1 = await pa_client.post(
        "/api/v1/admin/destructive:request",
        json={"target_kind": "issue", "target": issue_key, "mode": "trash"},
    )
    assert req_1.status_code == 200
    tok_1 = req_1.json()["confirmation_token"]
    phrase_1 = req_1.json()["confirm_phrase"]

    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        issue_1,
        pa_user.id,
        effect="DENY",
        capability_mask=int(Capability.DELETE),
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    exec_revoked = await pa_client.post(
        "/api/v1/admin/destructive:execute",
        json={
            "target_kind": "issue",
            "target": issue_key,
            "mode": "trash",
            "confirmation_token": tok_1,
            "confirm_phrase": phrase_1,
            "reason": "TOCTOU exploit after delete revoke",
        },
    )
    assert exec_revoked.status_code == 403
    assert exec_revoked.json()["code"] == "INSUFFICIENT_CAPABILITY"

    api_env.seed.expire_all()
    rec_1 = await api_env.seed.get(ObjectRecord, issue_1)
    assert rec_1 is not None
    assert rec_1.deleted_at is None

    # Token MUST stay burned even if DENY entry is removed afterwards (no replay)
    await api_env.seed.execute(
        text("DELETE FROM resource_acl_entries WHERE object_id = :oid AND principal_id = :pid"),
        {"oid": issue_1, "pid": pa_user.id},
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()
    replay_resp = await pa_client.post(
        "/api/v1/admin/destructive:execute",
        json={
            "target_kind": "issue",
            "target": issue_key,
            "mode": "trash",
            "confirmation_token": tok_1,
            "confirm_phrase": phrase_1,
            "reason": "Replay burned token attempt",
        },
    )
    assert replay_resp.status_code == 409
    assert replay_resp.json()["code"] == "CONFIRMATION_TOKEN_INVALID_OR_EXPIRED"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2b_permanent_purge_scope_boundary_and_acl_deny(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2b: permanent_purge rejects bounded/read SERVER_ADMIN tokens and ACL DENY."""
    s_admin = await make_user("rbac12_c2b_sa", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, s_admin.id)
    await add_role_binding(
        api_env.seed, api_env.workspace_id, s_admin.id, role="SERVER_ADMIN", scope_type="server"
    )
    await make_project("R12C2B", created_by=s_admin, roles={s_admin: "PROJECT_ADMIN"})

    sa_full = as_principal(s_admin, scopes=("session",), aal_level=2)
    iss_resp = await sa_full.post(
        "/api/v1/projects/R12C2B/issues", json={"summary": "Purge Guard Target"}
    )
    assert iss_resp.status_code == 201
    issue_key = iss_resp.json()["key"]
    issue_2 = uuid.UUID(iss_resp.json()["id"])

    # Soft-trash issue_2 first
    req_t2 = await sa_full.post(
        "/api/v1/admin/destructive:request",
        json={"target_kind": "issue", "target": issue_key, "mode": "trash"},
    )
    assert req_t2.status_code == 200
    assert (
        await sa_full.post(
            "/api/v1/admin/destructive:execute",
            json={
                "target_kind": "issue",
                "target": issue_key,
                "mode": "trash",
                "confirmation_token": req_t2.json()["confirmation_token"],
                "confirm_phrase": req_t2.json()["confirm_phrase"],
                "reason": "Trash issue 2 prior to purge tests",
            },
        )
    ).status_code == 200

    # Stage 1 permanent_purge blocked for read / admin:write / boundary-limited SERVER_ADMIN
    # p6_71 rejects ("read",) at _is_server_admin (SERVER_ADMIN_REQUIRED); ("admin:write",)
    # passes role check and fails at require_capability(DELETE) (INSUFFICIENT_CAPABILITY).
    for bad_scopes, expected_code in (
        (("read",), "SERVER_ADMIN_REQUIRED"),
        (("admin:write",), "INSUFFICIENT_CAPABILITY"),
    ):
        api_env.resolver.principal = PrincipalContext(
            principal_id=s_admin.id,
            workspace_id=api_env.workspace_id,
            token_scopes=bad_scopes,
            aal_level=2,
            is_server_admin=True,
        )
        bad_req = await api_env.client.post(
            "/api/v1/admin/destructive:request",
            json={"target_kind": "issue", "target": issue_key, "mode": "permanent_purge"},
        )
        assert bad_req.status_code == 403
        assert bad_req.json()["code"] == expected_code

    no_proj_boundary = CredentialBoundary(
        scope_tier="project",
        surface="admin",
        workspace_allowlist=frozenset({api_env.workspace_id}),
        project_allowlist=frozenset(),
        capability_mask=Capability.ALL,
        has_aal2_provenance=True,
    )
    api_env.resolver.principal = PrincipalContext(
        principal_id=s_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
        credential_boundary=no_proj_boundary,
    )
    bnd_req = await api_env.client.post(
        "/api/v1/admin/destructive:request",
        json={"target_kind": "issue", "target": issue_key, "mode": "permanent_purge"},
    )
    assert bnd_req.status_code == 403
    assert bnd_req.json()["code"] == "SERVER_ADMIN_REQUIRED"

    view_only_boundary = CredentialBoundary(
        scope_tier="global",
        surface="admin",
        workspace_allowlist=frozenset({api_env.workspace_id}),
        capability_mask=Capability.VIEW,
        has_aal2_provenance=True,
    )
    api_env.resolver.principal = PrincipalContext(
        principal_id=s_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
        credential_boundary=view_only_boundary,
    )
    mask_req = await api_env.client.post(
        "/api/v1/admin/destructive:request",
        json={"target_kind": "issue", "target": issue_key, "mode": "permanent_purge"},
    )
    assert mask_req.status_code == 403
    assert mask_req.json()["code"] == "SERVER_ADMIN_REQUIRED"

    # Mint Stage 1 permanent_purge with full session, then downgrade Stage 2 to read scope
    req_p2 = await as_principal(s_admin, scopes=("session",), aal_level=2).post(
        "/api/v1/admin/destructive:request",
        json={"target_kind": "issue", "target": issue_key, "mode": "permanent_purge"},
    )
    assert req_p2.status_code == 200
    tok_p2 = req_p2.json()["confirmation_token"]
    phrase_p2 = req_p2.json()["confirm_phrase"]

    api_env.resolver.principal = PrincipalContext(
        principal_id=s_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("read",),
        aal_level=2,
        is_server_admin=True,
    )
    exec_read_purge = await api_env.client.post(
        "/api/v1/admin/destructive:execute",
        json={
            "target_kind": "issue",
            "target": issue_key,
            "mode": "permanent_purge",
            "confirmation_token": tok_p2,
            "confirm_phrase": phrase_p2,
            "reason": "Read-scoped Stage 2 purge bypass",
        },
    )
    assert exec_read_purge.status_code == 403
    # p6_71 suppresses SERVER_ADMIN role in app_principal_has_role for ("read",) scope.
    assert exec_read_purge.json()["code"] == "SERVER_ADMIN_REQUIRED"

    # Explicit ACL DENY DELETE blocks SERVER_ADMIN from Stage-2 permanent_purge too
    req_p3 = await as_principal(s_admin, scopes=("session",), aal_level=2).post(
        "/api/v1/admin/destructive:request",
        json={"target_kind": "issue", "target": issue_key, "mode": "permanent_purge"},
    )
    assert req_p3.status_code == 200
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        issue_2,
        s_admin.id,
        effect="DENY",
        capability_mask=int(Capability.DELETE),
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    exec_acl_deny = await as_principal(s_admin, scopes=("session",), aal_level=2).post(
        "/api/v1/admin/destructive:execute",
        json={
            "target_kind": "issue",
            "target": issue_key,
            "mode": "permanent_purge",
            "confirmation_token": req_p3.json()["confirmation_token"],
            "confirm_phrase": req_p3.json()["confirm_phrase"],
            "reason": "Purge despite explicit ACL DENY",
        },
    )
    assert exec_acl_deny.status_code == 403
    assert exec_acl_deny.json()["code"] == "INSUFFICIENT_CAPABILITY"
    api_env.seed.expire_all()
    assert await api_env.seed.get(ObjectRecord, issue_2) is not None


@pytest.mark.asyncio
async def test_case_3_direct_service_allow_project_delete_and_trash_parity(
    db_session: AsyncSession,
) -> None:
    """Case 3: Direct services never flip allow_project_delete early; group trash parity."""
    ws_id = await create_workspace(db_session, name="RBAC12-Case3")
    sa_id = await create_user(db_session, ws_id, handle="@sa12c3", display_name="SA 12 C3")
    pa_id = await create_user(db_session, ws_id, handle="@pa12c3", display_name="PA 12 C3")
    guest_id = await create_user(db_session, ws_id, handle="@g12c3", display_name="Guest 12 C3")
    await add_role_binding(db_session, ws_id, sa_id, role="SERVER_ADMIN", scope_type="server")

    proj_a = await create_project(db_session, ws_id, identifier="C3A", created_by_id=sa_id)
    grp_id = await create_group(db_session, ws_id, name="C3PAGroup")
    await add_group_member(db_session, ws_id, grp_id, pa_id)
    await add_role_binding(
        db_session, ws_id, grp_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_a
    )
    mod_id = await create_registered_object(
        db_session,
        ws_id,
        kind="module",
        key="C3Mod",
        title="C3Mod",
        project_id=proj_a,
        created_by_id=sa_id,
    )
    db_session.add(Module(id=mod_id, workspace_id=ws_id, project_id=proj_a, name="C3Mod"))
    await rebuild_era(db_session, ws_id)

    # Bind SA RLS context; read-scoped SERVER_ADMIN fails and never sets allow_project_delete
    await _bind_rls_context(db_session, sa_id, ws_id)
    read_sa_ctx = PrincipalContext(
        principal_id=sa_id,
        workspace_id=ws_id,
        token_scopes=("read",),
        aal_level=2,
        is_server_admin=True,
    )
    with pytest.raises(ProblemException) as exc_req:
        await request_delete(db_session, read_sa_ctx, "module", "C3Mod", mode="permanent_purge")
    assert exc_req.value.status == 403

    guc_val = (
        await db_session.execute(
            text("SELECT current_setting('kanban.allow_project_delete', true)")
        )
    ).scalar_one_or_none()
    assert guc_val in (None, "")

    # Guest caller cannot compute_object_blast_radius and never sets allow_project_delete
    await _bind_rls_context(db_session, guest_id, ws_id)
    guest_ctx = PrincipalContext(
        principal_id=guest_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
    )
    with pytest.raises(ProblemException) as exc_blast:
        await compute_object_blast_radius(db_session, guest_ctx, "project", "C3A", mode="trash")
    assert exc_blast.value.status == 404

    guc_after_blast = (
        await db_session.execute(
            text("SELECT current_setting('kanban.allow_project_delete', true)")
        )
    ).scalar_one_or_none()
    assert guc_after_blast in (None, "")

    # Direct group-only PROJECT_ADMIN (zero direct role_bindings) sees trashed items via closure
    await _bind_rls_context(db_session, pa_id, ws_id)
    trashed_doc = await create_registered_object(
        db_session,
        ws_id,
        kind="doc",
        key="C3Doc",
        title="C3Doc",
        project_id=proj_a,
        created_by_id=sa_id,
    )
    await db_session.execute(
        text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = :id"),
        {"id": trashed_doc},
    )
    await rebuild_era(db_session, ws_id)
    pa_ctx = PrincipalContext(
        principal_id=pa_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
    )
    listed = await api_admin_list_trash(caller=pa_ctx, session=db_session)
    assert any(item.id == trashed_doc for item in listed.items)

    # Authorized SERVER_ADMIN succeeds for module blast + request_delete
    await _bind_rls_context(db_session, sa_id, ws_id)
    full_sa_ctx = PrincipalContext(
        principal_id=sa_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
    )
    req_mod = await request_delete(
        db_session, full_sa_ctx, "module", "C3Mod", mode="permanent_purge"
    )
    assert req_mod.target_kind == "module"
    assert req_mod.target == "C3Mod"


@pytest.mark.asyncio
async def test_case_4_rls_kanban_app_tenant_isolation_and_reason_bounds(
    db_session: AsyncSession,
) -> None:
    """Case 4: Runs under kanban_app FORCE RLS with cross-tenant isolation and reason bounds."""
    ws_a = await create_workspace(db_session, name="RBAC12-TenantA")
    ws_b = await create_workspace(db_session, name="RBAC12-TenantB")
    sa_a = await create_user(db_session, ws_a, handle="@sa_a12", display_name="SA A12")
    proj_b = await create_project(db_session, ws_b, identifier="T12B", created_by_id=sa_a)
    issue_b = await create_registered_object(
        db_session, ws_b, kind="issue", key="T12B-1", project_id=proj_b, created_by_id=sa_a
    )
    await add_role_binding(db_session, ws_a, sa_a, role="SERVER_ADMIN", scope_type="server")
    await rebuild_era(db_session, ws_a)

    # Drop to kanban_app with FORCE ROW LEVEL SECURITY active
    await _bind_rls_context(db_session, sa_a, ws_a, as_kanban_app=True)
    assert (await db_session.execute(text("SELECT current_user"))).scalar_one() == "kanban_app"

    ctx_a = PrincipalContext(
        principal_id=sa_a,
        workspace_id=ws_a,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
    )
    # Cross-tenant target hidden by FORCE RLS -> 404 NOT_FOUND
    with pytest.raises(ProblemException) as exc_cross:
        await request_delete(db_session, ctx_a, "issue", str(issue_b), mode="trash")
    assert exc_cross.value.status == 404

    # Exact reason boundary check (9 chars fails 422)
    with pytest.raises(ProblemException) as exc_reason:
        await execute_delete(
            db_session,
            ctx_a,
            "issue",
            str(issue_b),
            "trash",
            "kb_del_unused",
            "TRASH ISSUE T12B-1",
            reason="123456789",
        )
    assert exc_reason.value.status == 422
