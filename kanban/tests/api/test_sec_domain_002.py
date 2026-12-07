# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and regression tests for SEC-DOMAIN-002 (KAN-731).

Covers:
1. Mandatory AAL2 enforcement on GET and PATCH /workspaces/{workspace_ref}/settings.
2. Uniform 404 WORKSPACE_NOT_FOUND + timing_floor anti-enumeration on cross-tenant /
   missing workspace refs (closing 404 vs 403 cross-tenant oracle).
3. Unconditional AAL2 enforcement in _require_workspace_admin_aal2 for custom-RBAC
   principals holding workspace:edit_settings or workspace:manage_members.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from database.models import RbacRoleModel, RbacRolePermission
from kanban.api.deps import PrincipalContext
from kanban.api.v1.workspaces import _coerce_workspace_features
from kanban.security.boundary import CredentialBoundary
from kanban.security.granular_permissions import GranularPermission
from kanban.tests.security.helpers import add_role_binding, create_workspace, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _enroll_totp(session: AsyncSession, principal_id: uuid.UUID) -> None:
    """Enroll and confirm an active TOTP factor so require_admin_aal2 passes."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": principal_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": principal_id},
    )
    p_row = res.mappings().first()
    if p_row:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await session.commit()


async def _grant_custom_workspace_role(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    permissions: tuple[str, ...],
) -> None:
    """Create a custom (non-builtin) RBAC role with workspace permissions and assign it."""
    await session.execute(text("SET LOCAL ROLE kanban_migrator"))
    role_id = uuid.uuid4()
    role = RbacRoleModel(
        id=role_id,
        workspace_id=workspace_id,
        slug=f"custom_ws_{role_id.hex[:8]}",
        name=f"Custom WS {role_id.hex[:6]}",
        color_hex="#114477",
        is_system=False,
        system_role=None,
    )
    session.add(role)
    await session.flush()
    for perm in permissions:
        session.add(
            RbacRolePermission(
                workspace_id=workspace_id,
                role_id=role_id,
                permission_key=perm,
                effect="ALLOW",
                project_id=None,
            )
        )
    await session.execute(
        text(
            "INSERT INTO principal_role_labels (workspace_id, principal_id, role_id, project_id) "
            "VALUES (:ws, :pid, :rid, NULL)"
        ),
        {"ws": workspace_id, "pid": principal_id, "rid": role_id},
    )
    await session.flush()
    await session.execute(text("RESET ROLE"))
    await session.commit()


async def _get_workspace_slug(session: AsyncSession, workspace_id: uuid.UUID) -> str:
    slug = (
        await session.execute(
            text("SELECT slug FROM workspaces WHERE id = :ws"),
            {"ws": workspace_id},
        )
    ).scalar_one()
    return str(slug)


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_domain_002_positive_settings_and_custom_rbac_with_aal2(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Built-in admins and custom-RBAC admins succeed with valid AAL2 + MFA enrollment."""
    ws_admin = await make_user("dom002_ws_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, ws_admin.id)
    ws_slug = await _get_workspace_slug(api_env.seed, api_env.workspace_id)

    c_admin = as_principal(ws_admin, aal_level=2)
    get_res = await c_admin.get(f"/api/v1/workspaces/{ws_slug}/settings")
    assert get_res.status_code == 200
    assert get_res.json()["workspace_id"] == str(api_env.workspace_id)

    patch_res = await c_admin.patch(
        f"/api/v1/workspaces/{ws_slug}/settings",
        json={
            "session_idle_timeout_min": 45,
            "mcp_key_max_ttl_days": 30,
            "report_export_enabled": False,
            "report_export_allowed_roles": ["workspace_admin"],
        },
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["session_idle_timeout_min"] == 45
    assert patch_res.json()["mcp_key_max_ttl_days"] == 30
    assert patch_res.json()["report_export_enabled"] is False
    assert patch_res.json()["report_export_allowed_roles"] == ["workspace_admin"]

    assert _coerce_workspace_features('{"drafts": false}').drafts is False
    assert _coerce_workspace_features("not-json").issues is True
    assert _coerce_workspace_features(None).issues is True

    res_ws_patch = await c_admin.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}",
        json={"name": "WS Admin Renamed WS"},
    )
    assert res_ws_patch.status_code == 200
    assert res_ws_patch.json()["name"] == "WS Admin Renamed WS"

    # Custom RBAC principal (NO builtin WORKSPACE_ADMIN/SERVER_ADMIN) WITH AAL2 + TOTP
    # passes _require_workspace_admin_aal2 and succeeds on project-scoped role binding.
    proj_resp = await c_admin.post(
        "/api/v1/projects",
        json={"identifier": "DOM", "name": "Domain RBAC Project"},
    )
    assert proj_resp.status_code == 201
    proj_id = uuid.UUID(proj_resp.json()["id"])

    custom_admin = await make_user("dom002_custom_ok")
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        custom_admin.id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await _grant_custom_workspace_role(
        api_env.seed,
        api_env.workspace_id,
        custom_admin.id,
        (
            GranularPermission.WORKSPACE_EDIT_SETTINGS.value,
            GranularPermission.WORKSPACE_MANAGE_MEMBERS.value,
        ),
    )
    await _enroll_totp(api_env.seed, custom_admin.id)
    target_user = await make_user("dom002_target_ok")

    c_custom_aal2 = as_principal(custom_admin, aal_level=2)
    res_bind = await c_custom_aal2.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/role-bindings",
        json={
            "principal_id": str(target_user.id),
            "role": "MEMBER",
            "scope_type": "project",
            "scope_id": str(proj_id),
        },
    )
    assert res_bind.status_code == 200

    res_unbind = await c_custom_aal2.request(
        "DELETE",
        f"/api/v1/workspaces/{api_env.workspace_id}/role-bindings",
        json={
            "principal_id": str(target_user.id),
            "role": "MEMBER",
            "scope_type": "project",
            "scope_id": str(proj_id),
        },
    )
    assert res_unbind.status_code == 200


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-DOMAIN-002 Negative Security Invariants)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_domain_002_aal2_bypass_blocked_on_settings_and_custom_rbac(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """AAL1 admins and AAL1 custom-RBAC users cannot mutate settings, workspaces, or roles."""
    ws_admin = await make_user("dom002_aal1_admin", workspace_role="WORKSPACE_ADMIN")
    ws_slug = await _get_workspace_slug(api_env.seed, api_env.workspace_id)

    # 2a. Unenrolled WORKSPACE_ADMIN blocked on PATCH & GET even if session says aal_level=2
    c_unenrolled = as_principal(ws_admin, aal_level=2)
    res_patch_no_mfa = await c_unenrolled.patch(
        f"/api/v1/workspaces/{ws_slug}/settings",
        json={"air_gap_mode": True, "session_idle_timeout_min": 1440},
    )
    assert res_patch_no_mfa.status_code == 403
    assert res_patch_no_mfa.json()["code"] == "MFA_ENROLLMENT_REQUIRED"

    res_get_no_mfa = await c_unenrolled.get(f"/api/v1/workspaces/{ws_slug}/settings")
    assert res_get_no_mfa.status_code == 403
    assert res_get_no_mfa.json()["code"] == "MFA_ENROLLMENT_REQUIRED"

    # 2b. Enrolled WORKSPACE_ADMIN at AAL1 blocked on PATCH (slug & current) and GET
    await _enroll_totp(api_env.seed, ws_admin.id)
    c_aal1 = as_principal(ws_admin, aal_level=1)
    for target in (ws_slug, "current"):
        r_patch = await c_aal1.patch(
            f"/api/v1/workspaces/{target}/settings",
            json={"session_idle_timeout_min": 999, "mcp_key_max_ttl_days": 365},
        )
        assert r_patch.status_code == 403
        assert r_patch.json()["code"] == "AAL2_REQUIRED"
    r_get_aal1 = await c_aal1.get(f"/api/v1/workspaces/{ws_slug}/settings")
    assert r_get_aal1.status_code == 403
    assert r_get_aal1.json()["code"] == "AAL2_REQUIRED"

    # 2c. Custom-RBAC principal (workspace:edit_settings, workspace:manage_members) blocked at AAL1
    custom_unenrolled = await make_user("dom002_custom_nomfa")
    await _grant_custom_workspace_role(
        api_env.seed,
        api_env.workspace_id,
        custom_unenrolled.id,
        (
            GranularPermission.WORKSPACE_EDIT_SETTINGS.value,
            GranularPermission.WORKSPACE_MANAGE_MEMBERS.value,
        ),
    )
    target_user = await make_user("dom002_victim")

    # Without MFA factor enrolled -> 403 MFA_ENROLLMENT_REQUIRED
    c_custom_nomfa = as_principal(custom_unenrolled, aal_level=1)
    r_ws_nomfa = await c_custom_nomfa.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}",
        json={"name": "Bypassed Custom Name"},
    )
    assert r_ws_nomfa.status_code == 403
    assert r_ws_nomfa.json()["code"] == "MFA_ENROLLMENT_REQUIRED"

    r_bind_nomfa = await c_custom_nomfa.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/role-bindings",
        json={"principal_id": str(target_user.id), "role": "WORKSPACE_ADMIN"},
    )
    assert r_bind_nomfa.status_code == 403
    assert r_bind_nomfa.json()["code"] == "MFA_ENROLLMENT_REQUIRED"

    # With TOTP enrolled but session at AAL1 -> 403 AAL2_REQUIRED
    await _enroll_totp(api_env.seed, custom_unenrolled.id)
    c_custom_aal1 = as_principal(custom_unenrolled, aal_level=1)
    r_ws_aal1 = await c_custom_aal1.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}",
        json={"name": "Bypassed Custom AAL1"},
    )
    assert r_ws_aal1.status_code == 403
    assert r_ws_aal1.json()["code"] == "AAL2_REQUIRED"

    r_del_aal1 = await c_custom_aal1.request(
        "DELETE",
        f"/api/v1/workspaces/{api_env.workspace_id}/role-bindings",
        json={"principal_id": str(target_user.id), "role": "WORKSPACE_MEMBER"},
    )
    assert r_del_aal1.status_code == 403
    assert r_del_aal1.json()["code"] == "AAL2_REQUIRED"

    # Verify DB workspace name untouched
    ws_name = (
        await api_env.seed.execute(
            text("SELECT name FROM workspaces WHERE id = :ws"),
            {"ws": api_env.workspace_id},
        )
    ).scalar_one()
    assert ws_name not in {"Bypassed Custom Name", "Bypassed Custom AAL1"}


@pytest.mark.asyncio
async def test_sec_domain_002_cross_tenant_enumeration_oracle_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Foreign workspace refs and nonexistent slugs return uniform 404 WORKSPACE_NOT_FOUND."""
    ws_a_admin = await make_user("dom002_a_admin", workspace_role="WORKSPACE_ADMIN")
    ws_a_member = await make_user("dom002_a_member", workspace_role="WORKSPACE_MEMBER")
    await _enroll_totp(api_env.seed, ws_a_admin.id)

    # Seed foreign Workspace B
    ws_b_id = await create_workspace(api_env.seed, name="Secret Tenant B")
    await api_env.seed.commit()
    ws_b_slug = await _get_workspace_slug(api_env.seed, ws_b_id)
    ws_a_slug = await _get_workspace_slug(api_env.seed, api_env.workspace_id)
    missing_slug = f"missing-ws-{uuid.uuid4().hex[:8]}"

    # 1. Cross-tenant Workspace A Admin (even at AAL2) probing B vs nonexistent gets uniform 404
    c_a_admin = as_principal(ws_a_admin, aal_level=2)
    for ref in (ws_b_slug, str(ws_b_id), missing_slug, str(uuid.uuid4())):
        r_get = await c_a_admin.get(f"/api/v1/workspaces/{ref}/settings")
        assert r_get.status_code == 404
        assert r_get.json()["code"] == "WORKSPACE_NOT_FOUND"

        r_patch = await c_a_admin.patch(
            f"/api/v1/workspaces/{ref}/settings",
            json={"session_idle_timeout_min": 60},
        )
        assert r_patch.status_code == 404
        assert r_patch.json()["code"] == "WORKSPACE_NOT_FOUND"

    # 2. Same-workspace WORKSPACE_MEMBER still gets 403 on own ws_a_slug, but uniform 404 on ws_b!
    c_a_mem = as_principal(ws_a_member, aal_level=1)
    r_own_get = await c_a_mem.get(f"/api/v1/workspaces/{ws_a_slug}/settings")
    assert r_own_get.status_code == 403
    assert r_own_get.json()["code"] == "INSUFFICIENT_CAPABILITY"

    r_foreign_get = await c_a_mem.get(f"/api/v1/workspaces/{ws_b_slug}/settings")
    assert r_foreign_get.status_code == 404
    assert r_foreign_get.json()["code"] == "WORKSPACE_NOT_FOUND"

    r_missing_get = await c_a_mem.get(f"/api/v1/workspaces/{missing_slug}/settings")
    assert r_missing_get.status_code == 404
    assert r_missing_get.json()["code"] == "WORKSPACE_NOT_FOUND"


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_domain_002_credential_boundary_and_project_admin_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """CredentialBoundary provenance, SERVER_ADMIN bypass parity, and PROJECT_ADMIN 403."""
    custom_user = await make_user("dom002_cred_custom")
    await _grant_custom_workspace_role(
        api_env.seed,
        api_env.workspace_id,
        custom_user.id,
        (GranularPermission.WORKSPACE_EDIT_SETTINGS.value,),
    )
    ws_slug = await _get_workspace_slug(api_env.seed, api_env.workspace_id)

    # 3a. Headless agent CredentialBoundary without admin provenance -> 403 AAL2_REQUIRED
    api_env.resolver.principal = PrincipalContext(
        principal_id=custom_user.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("admin:write",),
        aal_level=1,
        is_mcp_credential=True,
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="agent",
            workspace_allowlist=[api_env.workspace_id],
            capability_mask=255,
            has_aal2_provenance=False,
        ),
    )
    r_bad_cred = await api_env.client.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}",
        json={"name": "Blocked Agent Key"},
    )
    assert r_bad_cred.status_code == 403
    assert r_bad_cred.json()["code"] == "AAL2_REQUIRED"

    # 3b. Headless admin CredentialBoundary with verified AAL2 provenance -> 200 OK
    ws_admin_cred = await make_user("dom002_cred_ws_admin", workspace_role="WORKSPACE_ADMIN")
    now = datetime.now(UTC)
    api_env.resolver.principal = PrincipalContext(
        principal_id=ws_admin_cred.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("admin:write",),
        aal_level=2,
        is_mcp_credential=True,
        aal2_verified_at=now,
        aal2_last_active_at=now,
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="admin",
            workspace_allowlist=[api_env.workspace_id],
            capability_mask=255,
            has_aal2_provenance=True,
        ),
    )
    r_ok_cred = await api_env.client.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}",
        json={"name": "Admin Cred Verified"},
    )
    assert r_ok_cred.status_code == 200
    assert r_ok_cred.json()["name"] == "Admin Cred Verified"

    # Invalid slug validation branch (422)
    r_bad_slug = await api_env.client.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}",
        json={"slug": "Invalid Slug!"},
    )
    assert r_bad_slug.status_code == 422

    # 3c. PROJECT_ADMIN passes require_admin_aal2 role filter, yet still hits 403 on settings
    proj_id = await make_project("DOMP", created_by=ws_admin_cred)
    proj_admin = await make_user("dom002_proj_admin")
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        proj_admin.id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await _enroll_totp(api_env.seed, proj_admin.id)
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()
    api_env.resolver.principal = PrincipalContext(
        principal_id=proj_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        aal2_verified_at=now,
        aal2_last_active_at=now,
    )
    r_proj_admin = await api_env.client.patch(
        f"/api/v1/workspaces/{ws_slug}/settings",
        json={"air_gap_mode": True},
    )
    assert r_proj_admin.status_code == 403
    assert r_proj_admin.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 3d. SERVER_ADMIN at AAL2 can resolve own workspace by UUID or slug cleanly
    srv_admin = await make_user("dom002_srv_admin", workspace_role="SERVER_ADMIN")
    await _enroll_totp(api_env.seed, srv_admin.id)
    api_env.resolver.principal = PrincipalContext(
        principal_id=srv_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        aal2_verified_at=now,
        aal2_last_active_at=now,
    )
    r_srv_get = await api_env.client.get(f"/api/v1/workspaces/{api_env.workspace_id}/settings")
    assert r_srv_get.status_code == 200

    # Missing workspace_id on PATCH /workspaces/{missing_id} as SERVER_ADMIN -> 404
    r_srv_missing = await api_env.client.patch(
        f"/api/v1/workspaces/{uuid.uuid4()}",
        json={"name": "Missing"},
    )
    assert r_srv_missing.status_code == 404


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_domain_002_timing_floor_and_concurrent_cross_tenant_probe_bounds(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """timing_floor holds on probes, concurrent foreign PATCHes fail closed without mutation."""
    ws_a_admin = await make_user("dom002_bounds_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, ws_a_admin.id)

    ws_b_id = await create_workspace(api_env.seed, name="Tenant B Intact")
    await api_env.seed.commit()
    ws_b_slug = await _get_workspace_slug(api_env.seed, ws_b_id)

    c_admin = as_principal(ws_a_admin, aal_level=2)

    t0 = time.monotonic()
    r_missing = await c_admin.get(f"/api/v1/workspaces/nonexistent-{uuid.uuid4().hex[:6]}/settings")
    elapsed_missing = time.monotonic() - t0
    assert r_missing.status_code == 404
    assert elapsed_missing >= 0.020

    # Concurrent cross-tenant PATCH probes all fail closed with uniform 404
    responses = await asyncio.gather(
        *[
            c_admin.patch(
                f"/api/v1/workspaces/{ws_b_slug}/settings",
                json={"air_gap_mode": True, "session_idle_timeout_min": 120},
            )
            for _ in range(5)
        ]
    )
    assert all(
        r.status_code == 404 and r.json()["code"] == "WORKSPACE_NOT_FOUND" for r in responses
    )

    # Confirm Tenant B has no settings mutated
    settings_row = (
        await api_env.seed.execute(
            text("SELECT air_gap_mode FROM workspace_settings WHERE workspace_id = :ws"),
            {"ws": ws_b_id},
        )
    ).first()
    if settings_row is not None:
        assert settings_row[0] is False
