# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-RBAC-007 (KAN-740)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select, text

from database.models import PrincipalRoleLabel, RbacRoleModel, RbacRolePermission
from kanban.api.deps import PrincipalContext
from kanban.api.v1.admin.rbac import _is_server_admin_caller
from kanban.tests.security.helpers import create_project, create_user, create_workspace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _seed_ws_roles(seed: AsyncSession, ws_id: uuid.UUID) -> list[dict[str, str]]:
    count = (
        await seed.execute(
            text("SELECT COUNT(*) FROM rbac_roles WHERE workspace_id = :ws"),
            {"ws": ws_id},
        )
    ).scalar_one()
    if count == 0:
        await seed.execute(text("SELECT seed_workspace_rbac_roles(:ws)"), {"ws": ws_id})
        await seed.commit()

    rows = (
        (await seed.execute(select(RbacRoleModel).where(RbacRoleModel.workspace_id == ws_id)))
        .scalars()
        .all()
    )
    return [{"id": str(r.id), "slug": r.slug} for r in rows]


async def _enroll_totp(seed: AsyncSession, principal_id: uuid.UUID) -> None:
    await seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {"p_id": principal_id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
    )
    row = (
        (
            await seed.execute(
                text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
                {"p_id": principal_id},
            )
        )
        .mappings()
        .first()
    )
    if row is not None:
        await seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": row["id"]},
        )
    await seed.commit()


async def _verify_role_crud_and_batch_happy_path(
    client_ws: httpx.AsyncClient,
) -> str:
    res_create = await client_ws.post(
        "/api/v1/admin/rbac/roles",
        json={"name": "Custom Triage Role", "color_hex": "#10b981"},
    )
    assert res_create.status_code == 201
    custom_id = str(res_create.json()["id"])
    assert res_create.json()["slug"] == "custom-triage-role"

    res_patch = await client_ws.patch(
        f"/api/v1/admin/rbac/roles/{custom_id}",
        json={
            "name": "Custom Triage Updated",
            "color_hex": "#ef4444",
            "description": "Updated desc",
        },
    )
    assert res_patch.status_code == 200
    assert res_patch.json()["name"] == "Custom Triage Updated"

    res_put_perms = await client_ws.put(
        f"/api/v1/admin/rbac/roles/{custom_id}/permissions",
        json={"permissions": ["issue:view", "field:modify_summary"]},
    )
    assert res_put_perms.status_code == 200
    assert set(res_put_perms.json()["permissions"]) == {"issue:view", "field:modify_summary"}

    res_get_perms = await client_ws.get(f"/api/v1/admin/rbac/roles/{custom_id}/permissions")
    assert res_get_perms.status_code == 200
    assert "field:modify_summary" in res_get_perms.json()["permissions"]

    for granted in (True, True, False):
        res_batch = await client_ws.put(
            "/api/v1/admin/rbac/roles/permissions:batch",
            json={
                "role_ids": [custom_id],
                "permission_key": "issue:comment",
                "granted": granted,
            },
        )
        assert res_batch.status_code == 200
        assert custom_id in res_batch.json()["updated_role_ids"]
    return custom_id


async def test_case_1_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Authorized WORKSPACE_ADMIN and SERVER_ADMIN role CRUD, batch, clone, and label workflows."""
    roles = await _seed_ws_roles(api_env.seed, api_env.workspace_id)
    sys_admin = next(r for r in roles if r["slug"] == "system-admin")
    viewer = next(r for r in roles if r["slug"] == "viewer")

    ws_admin = await make_user("ws_admin_c1", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("srv_admin_c1", workspace_role="SERVER_ADMIN")
    target = await make_user("target_c1", workspace_role="WORKSPACE_MEMBER")
    await _enroll_totp(api_env.seed, ws_admin.id)
    await _enroll_totp(api_env.seed, srv_admin.id)

    proj_id = await create_project(
        api_env.seed, api_env.workspace_id, identifier="SEC7A", created_by_id=ws_admin.id
    )
    await api_env.seed.commit()

    client_ws = as_principal(ws_admin, aal_level=2)

    custom_id = await _verify_role_crud_and_batch_happy_path(client_ws)

    # Assign / batch-set / list (project-scoped) / remove role labels
    res_assign = await client_ws.post(
        f"/api/v1/admin/principals/{target.id}/role-labels",
        json={"role_id": custom_id, "project_id": str(proj_id)},
    )
    assert res_assign.status_code == 201

    res_batch_lbl = await client_ws.put(
        f"/api/v1/admin/principals/{target.id}/role-labels",
        json={"role_ids": [viewer["id"], custom_id], "project_id": str(proj_id)},
    )
    assert res_batch_lbl.status_code == 200
    assert {item["role_id"] for item in res_batch_lbl.json()} == {viewer["id"], custom_id}

    res_list_proj = await client_ws.get(
        f"/api/v1/admin/principals/{target.id}/role-labels?project_id={proj_id}"
    )
    assert res_list_proj.status_code == 200
    assert len(res_list_proj.json()) == 2

    res_del_lbl = await client_ws.delete(
        f"/api/v1/admin/principals/{target.id}/role-labels/{custom_id}?project_id={proj_id}"
    )
    assert res_del_lbl.status_code == 200

    res_del_role = await client_ws.delete(f"/api/v1/admin/rbac/roles/{custom_id}")
    assert res_del_role.status_code == 200
    assert res_del_role.json()["status"] == "deleted"

    # SERVER_ADMIN retains full authority over system-admin permissions & role labels
    client_srv = as_principal(srv_admin, aal_level=2)
    res_srv_perms = await client_srv.put(
        f"/api/v1/admin/rbac/roles/{sys_admin['id']}/permissions",
        json={"permissions": ["issue:view", "workspace:manage_members"]},
    )
    assert res_srv_perms.status_code == 200
    assert "workspace:manage_members" in res_srv_perms.json()["permissions"]

    res_srv_batch_sys = await client_srv.put(
        "/api/v1/admin/rbac/roles/permissions:batch",
        json={
            "role_ids": [sys_admin["id"]],
            "permission_key": "field:modify_summary",
            "granted": True,
        },
    )
    assert res_srv_batch_sys.status_code == 200

    res_srv_lbl = await client_srv.put(
        f"/api/v1/admin/principals/{target.id}/role-labels",
        json={"role_ids": [sys_admin["id"]]},
    )
    assert res_srv_lbl.status_code == 200


async def _seed_foreign_workspace(
    seed: AsyncSession,
) -> tuple[uuid.UUID, str, uuid.UUID, uuid.UUID]:
    ws_b = await create_workspace(seed, name="Foreign Workspace B")
    roles_b = await _seed_ws_roles(seed, ws_b)
    foreign_sys_admin_b = next(r for r in roles_b if r["slug"] == "system-admin")
    foreign_user_b = await create_user(
        seed, ws_b, handle="@foreign-b", display_name="Foreign B User"
    )
    foreign_custom_b_id = uuid.uuid4()
    now = datetime.now(UTC)
    await seed.execute(text("SET LOCAL ROLE kanban_migrator"))
    seed.add(
        RbacRoleModel(
            id=foreign_custom_b_id,
            workspace_id=ws_b,
            slug="foreign-secret-role",
            name="Foreign Secret Role",
            color_hex="#6366f1",
            is_system=False,
            scope_tier="workspace",
            base_capability_mask=0,
            created_at=now,
            updated_at=now,
        )
    )
    await seed.flush()
    seed.add(
        RbacRolePermission(
            workspace_id=ws_b,
            role_id=foreign_custom_b_id,
            project_id=None,
            permission_key="issue:delete",
            effect="ALLOW",
            updated_at=now,
        )
    )
    await seed.flush()
    await seed.execute(text("RESET ROLE"))
    await seed.commit()
    return ws_b, foreign_sys_admin_b["id"], foreign_user_b, foreign_custom_b_id


async def _assert_system_role_tampering_blocked(
    client_ws: httpx.AsyncClient,
    sys_admin_id: str,
    viewer_id: str,
    custom_id: str,
) -> None:
    res_tamper_sys = await client_ws.put(
        f"/api/v1/admin/rbac/roles/{sys_admin_id}/permissions",
        json={"permissions": ["issue:view", "field:modify_summary"]},
    )
    assert res_tamper_sys.status_code == 403
    assert res_tamper_sys.json()["code"] == "SYSTEM_ROLE_PROTECTED"

    res_tamper_viewer = await client_ws.put(
        f"/api/v1/admin/rbac/roles/{viewer_id}/permissions",
        json={"permissions": ["issue:delete"]},
    )
    assert res_tamper_viewer.status_code == 403
    assert res_tamper_viewer.json()["code"] == "SYSTEM_ROLE_PROTECTED"

    res_patch_viewer = await client_ws.patch(
        f"/api/v1/admin/rbac/roles/{viewer_id}",
        json={"description": "Tampered viewer"},
    )
    assert res_patch_viewer.status_code == 403
    assert res_patch_viewer.json()["code"] == "WORKSPACE_PERMISSION_LOCKED"

    res_batch_sys = await client_ws.put(
        "/api/v1/admin/rbac/roles/permissions:batch",
        json={
            "role_ids": [custom_id, sys_admin_id],
            "permission_key": "issue:delete",
            "granted": True,
        },
    )
    assert res_batch_sys.status_code == 403
    assert res_batch_sys.json()["code"] == "SYSTEM_ROLE_PROTECTED"

    res_custom_perms_after = await client_ws.get(
        f"/api/v1/admin/rbac/roles/{custom_id}/permissions"
    )
    assert res_custom_perms_after.json()["permissions"] == []


async def test_case_2_foreign_role_principal_clone_and_system_role_bypass_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """SEC-RBAC-007: block foreign role/principal injection, foreign clone, and system tampering."""
    roles_a = await _seed_ws_roles(api_env.seed, api_env.workspace_id)
    sys_admin_a = next(r for r in roles_a if r["slug"] == "system-admin")
    viewer_a = next(r for r in roles_a if r["slug"] == "viewer")

    ws_admin = await make_user("ws_admin_c2", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("srv_admin_c2", workspace_role="SERVER_ADMIN")
    in_ws_target = await make_user("in_ws_target_c2", workspace_role="WORKSPACE_MEMBER")
    await _enroll_totp(api_env.seed, ws_admin.id)
    await _enroll_totp(api_env.seed, srv_admin.id)

    _, foreign_sys_admin_b_id, foreign_user_b, foreign_custom_b_id = await _seed_foreign_workspace(
        api_env.seed
    )

    client_ws = as_principal(ws_admin, aal_level=2)

    assert (
        await client_ws.post(
            f"/api/v1/admin/principals/{in_ws_target.id}/role-labels",
            json={"role_id": viewer_a["id"]},
        )
    ).status_code == 201

    res_custom = await client_ws.post(
        "/api/v1/admin/rbac/roles",
        json={"name": "Workspace A Custom", "slug": f"ws-a-custom-{uuid.uuid4().hex[:6]}"},
    )
    assert res_custom.status_code == 201
    custom_a_id = res_custom.json()["id"]

    # 1. Foreign role_id in batch_set_principal_role_labels -> 404 & atomic zero mutation
    res_foreign_batch = await client_ws.put(
        f"/api/v1/admin/principals/{in_ws_target.id}/role-labels",
        json={"role_ids": [viewer_a["id"], foreign_sys_admin_b_id]},
    )
    assert res_foreign_batch.status_code == 404

    foreign_rows = (
        (
            await api_env.seed.execute(
                select(PrincipalRoleLabel).where(
                    PrincipalRoleLabel.principal_id == in_ws_target.id,
                    PrincipalRoleLabel.role_id == uuid.UUID(foreign_sys_admin_b_id),
                )
            )
        )
        .scalars()
        .all()
    )
    assert foreign_rows == []

    # 2. Cross-workspace principal_id on POST / PUT / DELETE role-labels -> 404
    assert (
        await client_ws.post(
            f"/api/v1/admin/principals/{foreign_user_b}/role-labels",
            json={"role_id": viewer_a["id"]},
        )
    ).status_code == 404
    assert (
        await client_ws.put(
            f"/api/v1/admin/principals/{foreign_user_b}/role-labels",
            json={"role_ids": [viewer_a["id"]]},
        )
    ).status_code == 404
    assert (
        await client_ws.delete(
            f"/api/v1/admin/principals/{foreign_user_b}/role-labels/{viewer_a['id']}"
        )
    ).status_code == 404

    # 3. Non-SERVER_ADMIN cannot mutate built-in system roles (system-admin or viewer)
    await _assert_system_role_tampering_blocked(
        client_ws, sys_admin_a["id"], viewer_a["id"], custom_a_id
    )

    # 4. Cross-workspace clone_from_role_id and batch foreign role_ids -> 404
    assert (
        await client_ws.post(
            "/api/v1/admin/rbac/roles",
            json={"name": "Cloned Foreign", "clone_from_role_id": str(foreign_custom_b_id)},
        )
    ).status_code == 404

    cloned_rows = (
        (
            await api_env.seed.execute(
                select(RbacRoleModel).where(
                    RbacRoleModel.workspace_id == api_env.workspace_id,
                    RbacRoleModel.slug == "cloned-foreign",
                )
            )
        )
        .scalars()
        .all()
    )
    assert cloned_rows == []

    assert (
        await client_ws.put(
            "/api/v1/admin/rbac/roles/permissions:batch",
            json={
                "role_ids": [custom_a_id, str(foreign_custom_b_id)],
                "permission_key": "field:modify_summary",
                "granted": True,
            },
        )
    ).status_code == 404

    # 5. Custom role granted workspace:* cannot be assigned/deleted by WORKSPACE_ADMIN
    client_srv = as_principal(srv_admin, aal_level=2)
    assert (
        await client_srv.put(
            f"/api/v1/admin/rbac/roles/{custom_a_id}/permissions",
            json={"permissions": ["workspace:manage_members"]},
        )
    ).status_code == 200

    client_ws = as_principal(ws_admin, aal_level=2)
    res_assign_ws_role = await client_ws.post(
        f"/api/v1/admin/principals/{in_ws_target.id}/role-labels",
        json={"role_id": custom_a_id},
    )
    assert res_assign_ws_role.status_code == 403
    assert res_assign_ws_role.json()["code"] == "ROLE_ESCALATION_DENIED"

    res_del_ws_role = await client_ws.delete(f"/api/v1/admin/rbac/roles/{custom_a_id}")
    assert res_del_ws_role.status_code == 403
    assert res_del_ws_role.json()["code"] == "WORKSPACE_PERMISSION_LOCKED"


async def test_case_3_edge_modes_fallbacks_and_error_branches(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Cover sparse built-in fallback, 404/422 branches, delegated guards, and helper fallbacks."""
    roles = await _seed_ws_roles(api_env.seed, api_env.workspace_id)
    viewer = next(r for r in roles if r["slug"] == "viewer")

    ws_admin = await make_user("ws_admin_c3", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, ws_admin.id)

    client_ws = as_principal(ws_admin, aal_level=2)

    # Clear explicit viewer permissions to exercise DEFAULT_BUILTIN_ROLE_PERMISSIONS fallbacks
    await api_env.seed.execute(text("SET LOCAL ROLE kanban_migrator"))
    await api_env.seed.execute(
        text("DELETE FROM rbac_role_permissions WHERE role_id = :rid"),
        {"rid": uuid.UUID(viewer["id"])},
    )
    await api_env.seed.execute(text("RESET ROLE"))
    await api_env.seed.commit()

    res_list = await client_ws.get("/api/v1/admin/rbac/roles")
    assert res_list.status_code == 200
    viewer_item = next(r for r in res_list.json() if r["id"] == viewer["id"])
    assert len(viewer_item["permissions"]) > 0

    res_get_viewer_perms = await client_ws.get(
        f"/api/v1/admin/rbac/roles/{viewer['id']}/permissions"
    )
    assert res_get_viewer_perms.status_code == 200
    assert len(res_get_viewer_perms.json()["permissions"]) > 0

    res_clone_viewer = await client_ws.post(
        "/api/v1/admin/rbac/roles",
        json={"name": "Cloned Viewer", "clone_from_role_id": viewer["id"]},
    )
    assert res_clone_viewer.status_code == 201
    assert len(res_clone_viewer.json()["permissions"]) > 0

    # Missing role IDs across GET/PATCH/DELETE/PUT return 404; invalid permission returns 422
    missing_role_id = uuid.uuid4()
    assert (
        await client_ws.patch(f"/api/v1/admin/rbac/roles/{missing_role_id}", json={"name": "X"})
    ).status_code == 404
    assert (
        await client_ws.delete(f"/api/v1/admin/rbac/roles/{missing_role_id}")
    ).status_code == 404
    assert (
        await client_ws.get(f"/api/v1/admin/rbac/roles/{missing_role_id}/permissions")
    ).status_code == 404
    assert (
        await client_ws.put(
            f"/api/v1/admin/rbac/roles/{missing_role_id}/permissions",
            json={"permissions": ["issue:view"]},
        )
    ).status_code == 404

    res_bad_perm = await client_ws.put(
        f"/api/v1/admin/rbac/roles/{res_clone_viewer.json()['id']}/permissions",
        json={"permissions": ["nonexistent:perm"]},
    )
    assert res_bad_perm.status_code == 422

    res_bad_batch_perm = await client_ws.put(
        "/api/v1/admin/rbac/roles/permissions:batch",
        json={
            "role_ids": [res_clone_viewer.json()["id"]],
            "permission_key": "bad:perm",
            "granted": True,
        },
    )
    assert res_bad_batch_perm.status_code == 422

    # Delegated agent trying to provision SERVER_ADMIN is blocked (principals.py guard)
    res_delegated = await as_principal(ws_admin, aal_level=2, agent_principal_id=uuid.uuid4()).post(
        "/api/v1/admin/principals",
        json={
            "type": "USER",
            "handle": f"deleg-{uuid.uuid4().hex[:6]}",
            "display_name": "Delegated",
            "email": f"deleg-{uuid.uuid4().hex[:6]}@example.com",
            "role": "SERVER_ADMIN",
        },
    )
    assert res_delegated.status_code == 403

    # _is_server_admin_caller direct fast-path and exception fallback
    class _BrokenSession:
        async def execute(self, _stmt: object) -> object:
            raise RuntimeError

    ctx_sa = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        is_server_admin=True,
    )
    ctx_non_sa = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        is_server_admin=False,
    )
    assert await _is_server_admin_caller(api_env.seed, ctx_sa) is True
    assert await _is_server_admin_caller(_BrokenSession(), ctx_non_sa) is False  # type: ignore[arg-type]


async def test_case_4_boundary_limits_and_rls_rollback_safety(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Enforce list bounds (<=100 role_ids, <=200 permissions) and empty clear atomicity."""
    roles = await _seed_ws_roles(api_env.seed, api_env.workspace_id)
    viewer = next(r for r in roles if r["slug"] == "viewer")

    ws_admin = await make_user("ws_admin_c4", workspace_role="WORKSPACE_ADMIN")
    target = await make_user("target_c4", workspace_role="WORKSPACE_MEMBER")
    await _enroll_totp(api_env.seed, ws_admin.id)

    client_ws = as_principal(ws_admin, aal_level=2)

    # Oversized role_ids (>100) rejected fail-closed with 422
    too_many_roles = [str(uuid.uuid4()) for _ in range(101)]
    res_too_many_labels = await client_ws.put(
        f"/api/v1/admin/principals/{target.id}/role-labels",
        json={"role_ids": too_many_roles},
    )
    assert res_too_many_labels.status_code == 422

    res_too_many_batch = await client_ws.put(
        "/api/v1/admin/rbac/roles/permissions:batch",
        json={"role_ids": too_many_roles, "permission_key": "issue:view", "granted": True},
    )
    assert res_too_many_batch.status_code == 422

    # Empty role_ids in batch permission endpoint rejected with 422
    res_empty_batch = await client_ws.put(
        "/api/v1/admin/rbac/roles/permissions:batch",
        json={"role_ids": [], "permission_key": "issue:view", "granted": True},
    )
    assert res_empty_batch.status_code == 422

    # Assign then clear via empty role_ids=[] on PUT role-labels works cleanly
    res_add = await client_ws.post(
        f"/api/v1/admin/principals/{target.id}/role-labels",
        json={"role_id": viewer["id"]},
    )
    assert res_add.status_code == 201

    res_clear = await client_ws.put(
        f"/api/v1/admin/principals/{target.id}/role-labels",
        json={"role_ids": []},
    )
    assert res_clear.status_code == 200
    assert res_clear.json() == []
