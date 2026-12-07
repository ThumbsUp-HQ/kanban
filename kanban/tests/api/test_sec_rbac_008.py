# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-RBAC-008 (KAN-741)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select, text

from database.models import PrincipalRoleLabel, RbacRoleModel
from kanban.security.granular_permissions import (
    DEFAULT_BUILTIN_ROLE_PERMISSIONS,
    GranularPermission,
    _evaluate_single_principal_permissions,
)
from kanban.tests.security.helpers import create_project

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _seed_ws_roles(seed: AsyncSession, ws_id: uuid.UUID) -> list[RbacRoleModel]:
    count = (
        await seed.execute(
            text("SELECT COUNT(*) FROM rbac_roles WHERE workspace_id = :ws"),
            {"ws": ws_id},
        )
    ).scalar_one()
    if count == 0:
        await seed.execute(text("SELECT seed_workspace_rbac_roles(:ws)"), {"ws": ws_id})
        await seed.commit()
    return list(
        (await seed.execute(select(RbacRoleModel).where(RbacRoleModel.workspace_id == ws_id)))
        .scalars()
        .all()
    )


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


async def test_case_1_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Authorized custom role creation, built-in viewer label assignment, and SERVER_ADMIN flow."""
    roles = await _seed_ws_roles(api_env.seed, api_env.workspace_id)
    viewer = next(r for r in roles if r.slug == "viewer")
    sys_admin = next(r for r in roles if r.slug == "system-admin")

    ws_admin = await make_user("ws_admin_s8_c1", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("srv_admin_s8_c1", workspace_role="SERVER_ADMIN")
    member = await make_user("member_s8_c1", workspace_role="WORKSPACE_MEMBER")
    await _enroll_totp(api_env.seed, ws_admin.id)
    await _enroll_totp(api_env.seed, srv_admin.id)

    proj_id = await create_project(
        api_env.seed, api_env.workspace_id, identifier="S8C1", created_by_id=ws_admin.id
    )
    await api_env.seed.commit()

    client_ws = as_principal(ws_admin, aal_level=2)

    # 1. Legitimate custom slug succeeds
    res_create = await client_ws.post(
        "/api/v1/admin/rbac/roles",
        json={"name": "Triage Lead", "slug": f"triage-lead-{uuid.uuid4().hex[:6]}"},
    )
    assert res_create.status_code == 201
    custom_id = res_create.json()["id"]

    res_perm = await client_ws.put(
        f"/api/v1/admin/rbac/roles/{custom_id}/permissions",
        json={"permissions": ["field:modify_summary"]},
    )
    assert res_perm.status_code == 200

    # 2. WORKSPACE_ADMIN assigns built-in viewer (is_system=True) and custom role
    res_assign_viewer = await client_ws.post(
        f"/api/v1/admin/principals/{member.id}/role-labels",
        json={"role_id": str(viewer.id)},
    )
    assert res_assign_viewer.status_code == 201

    res_assign_custom = await client_ws.post(
        f"/api/v1/admin/principals/{member.id}/role-labels",
        json={"role_id": custom_id, "project_id": str(proj_id)},
    )
    assert res_assign_custom.status_code == 201

    eff = await _evaluate_single_principal_permissions(
        api_env.seed, member.id, api_env.workspace_id, project_id=proj_id
    )
    assert DEFAULT_BUILTIN_ROLE_PERMISSIONS["viewer"].issubset(eff)
    assert GranularPermission.FIELD_MODIFY_SUMMARY.value in eff
    assert GranularPermission.WORKSPACE_CREATE.value not in eff

    # 3. SERVER_ADMIN retains full ability to assign system-admin role label
    client_srv = as_principal(srv_admin, aal_level=2)
    res_srv_assign = await client_srv.post(
        f"/api/v1/admin/principals/{member.id}/role-labels",
        json={"role_id": str(sys_admin.id)},
    )
    assert res_srv_assign.status_code == 201

    eff_after_sa = await _evaluate_single_principal_permissions(
        api_env.seed, member.id, api_env.workspace_id, project_id=proj_id
    )
    assert GranularPermission.WORKSPACE_CREATE.value in eff_after_sa


async def test_case_2_reserved_slug_hijacking_and_non_system_fallback_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """SEC-RBAC-008: reject reserved slugs, non-system fallback, and built-in escalation."""
    roles = await _seed_ws_roles(api_env.seed, api_env.workspace_id)
    ws_admin_builtin = next(r for r in roles if r.slug == "workspace-admin")

    ws_admin = await make_user("ws_admin_s8_c2", workspace_role="WORKSPACE_ADMIN")
    attacker_guest = await make_user("guest_s8_c2", workspace_role="WORKSPACE_GUEST")
    await _enroll_totp(api_env.seed, ws_admin.id)

    client_ws = as_principal(ws_admin, aal_level=2)

    # 1. Case-insensitive reserved slug rejection in create_role_endpoint
    for payload in [
        {"name": "Fake SA", "slug": "SERVER_ADMIN"},
        {"name": "Fake SA Lower", "slug": "server_admin"},
        {"name": "Fake SA Dash", "slug": "Server-Admin"},
        {"name": "Fake SysAdmin", "slug": "SYSTEM-ADMIN"},
        {"name": "Fake WA", "slug": "WORKSPACE_ADMIN"},
        {"name": "Fake Viewer", "slug": "Viewer"},
        {"name": "Fake Padded", "slug": "  SERVER_ADMIN  "},
        {"name": "SERVER_ADMIN"},
    ]:
        res = await client_ws.post("/api/v1/admin/rbac/roles", json=payload)
        assert res.status_code == 422, f"Expected 422 for payload={payload}"
        assert res.json()["code"] == "RESERVED_ROLE_SLUG"

    # Confirm zero custom roles exist with reserved slugs
    custom_reserved = (
        (
            await api_env.seed.execute(
                select(RbacRoleModel).where(
                    RbacRoleModel.workspace_id == api_env.workspace_id,
                    RbacRoleModel.is_system.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    assert custom_reserved == []

    # 2. Defense-in-depth: pre-existing non-system role with slug='SERVER_ADMIN'
    # receives zero DEFAULT_BUILTIN_ROLE_PERMISSIONS and is rejected on label assignment.
    legacy_spoof_id = uuid.uuid4()
    now = datetime.now(UTC)
    await api_env.seed.execute(text("SET LOCAL ROLE kanban_migrator"))
    api_env.seed.add(
        RbacRoleModel(
            id=legacy_spoof_id,
            workspace_id=api_env.workspace_id,
            slug="SERVER_ADMIN",
            name="Legacy Spoof SA",
            color_hex="#111827",
            is_system=False,
            system_role=None,
            scope_tier="workspace",
            base_capability_mask=0,
            created_at=now,
            updated_at=now,
        )
    )
    await api_env.seed.flush()
    await api_env.seed.execute(text("RESET ROLE"))
    await api_env.seed.commit()

    # Label assignment blocked by _check_role_label_escalation
    res_assign_spoof = await client_ws.post(
        f"/api/v1/admin/principals/{attacker_guest.id}/role-labels",
        json={"role_id": str(legacy_spoof_id)},
    )
    assert res_assign_spoof.status_code == 403
    assert res_assign_spoof.json()["code"] == "ROLE_ESCALATION_DENIED"

    # Even if directly attached in DB, _evaluate_single_principal_permissions skips non-system rows
    await api_env.seed.execute(text("SET LOCAL ROLE kanban_migrator"))
    api_env.seed.add(
        PrincipalRoleLabel(
            workspace_id=api_env.workspace_id,
            principal_id=attacker_guest.id,
            role_id=legacy_spoof_id,
            project_id=None,
        )
    )
    await api_env.seed.flush()
    await api_env.seed.execute(text("RESET ROLE"))
    await api_env.seed.commit()

    eff_guest = await _evaluate_single_principal_permissions(
        api_env.seed, attacker_guest.id, api_env.workspace_id
    )
    assert eff_guest == DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_GUEST"]
    assert GranularPermission.WORKSPACE_CREATE.value not in eff_guest

    # 3. Built-in workspace-admin role with sparse DB rows still triggers escalation guard
    await api_env.seed.execute(text("SET LOCAL ROLE kanban_migrator"))
    await api_env.seed.execute(
        text("DELETE FROM rbac_role_permissions WHERE role_id = :rid"),
        {"rid": ws_admin_builtin.id},
    )
    await api_env.seed.execute(text("RESET ROLE"))
    await api_env.seed.commit()

    res_assign_wa_builtin = await client_ws.post(
        f"/api/v1/admin/principals/{attacker_guest.id}/role-labels",
        json={"role_id": str(ws_admin_builtin.id)},
    )
    assert res_assign_wa_builtin.status_code == 403
    assert res_assign_wa_builtin.json()["code"] == "ROLE_ESCALATION_DENIED"


async def test_case_3_mode_parity_list_and_get_permissions_is_system_gate(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Built-in role permission fallbacks apply only when is_system is True."""
    roles = await _seed_ws_roles(api_env.seed, api_env.workspace_id)
    viewer = next(r for r in roles if r.slug == "viewer")

    ws_admin = await make_user("ws_admin_s8_c3", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, ws_admin.id)

    # Clear explicit DB perms on built-in viewer AND insert legacy non-system row with slug='viewer'
    await api_env.seed.execute(text("SET LOCAL ROLE kanban_migrator"))
    await api_env.seed.execute(
        text("DELETE FROM rbac_role_permissions WHERE role_id = :rid"),
        {"rid": viewer.id},
    )
    spoof_viewer_id = uuid.uuid4()
    now = datetime.now(UTC)
    api_env.seed.add(
        RbacRoleModel(
            id=spoof_viewer_id,
            workspace_id=api_env.workspace_id,
            slug="SERVER_ADMIN",
            name="Legacy Spoof List",
            color_hex="#111827",
            is_system=False,
            system_role=None,
            scope_tier="workspace",
            base_capability_mask=0,
            created_at=now,
            updated_at=now,
        )
    )
    await api_env.seed.flush()
    await api_env.seed.execute(text("RESET ROLE"))
    await api_env.seed.commit()

    client_ws = as_principal(ws_admin, aal_level=2)

    res_list = await client_ws.get("/api/v1/admin/rbac/roles")
    assert res_list.status_code == 200
    items = res_list.json()

    builtin_viewer_item = next(i for i in items if i["id"] == str(viewer.id))
    assert set(builtin_viewer_item["permissions"]) == set(
        DEFAULT_BUILTIN_ROLE_PERMISSIONS["viewer"]
    )

    spoof_item = next(i for i in items if i["id"] == str(spoof_viewer_id))
    assert spoof_item["permissions"] == []

    res_spoof_perms = await client_ws.get(f"/api/v1/admin/rbac/roles/{spoof_viewer_id}/permissions")
    assert res_spoof_perms.status_code == 200
    assert res_spoof_perms.json()["permissions"] == []


async def test_case_4_slug_boundary_limits_and_rls_rollback_safety(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify blank, oversized, and custom slug boundaries fail closed cleanly."""
    await _seed_ws_roles(api_env.seed, api_env.workspace_id)
    ws_admin = await make_user("ws_admin_s8_c4", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, ws_admin.id)

    client_ws = as_principal(ws_admin, aal_level=2)

    # Empty / whitespace slug rejected fail-closed with 422
    for blank_slug in ("", "   "):
        res_blank = await client_ws.post(
            "/api/v1/admin/rbac/roles",
            json={"name": "Custom Non Reserved", "slug": blank_slug},
        )
        assert res_blank.status_code == 422
        assert res_blank.json()["code"] == "RESERVED_ROLE_SLUG"

    # Overlength slug (>100) rejected cleanly by schema validation with 422
    res_long = await client_ws.post(
        "/api/v1/admin/rbac/roles",
        json={"name": "Long Role", "slug": "a" * 101},
    )
    assert res_long.status_code == 422

    # Non-reserved 100-char slug accepted cleanly at exact boundary
    max_slug = "r" * 100
    res_exact = await client_ws.post(
        "/api/v1/admin/rbac/roles",
        json={"name": "Max Boundary Role", "slug": max_slug},
    )
    assert res_exact.status_code == 201
    assert res_exact.json()["slug"] == max_slug
