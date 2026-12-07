# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and coverage tests for SEC-RBAC-005 (KAN-708).

Verifies caller-tier dominance in reset_password, update_principal, unbind_role,
and add_group_member so WORKSPACE_ADMIN cannot hijack, deactivate, unbind, or
escalate into SERVER_ADMIN or workspace:* privileged accounts/groups.
"""

from __future__ import annotations

import base64
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from database.models.mcp_api_key import McpApiKey
from database.models.principals import RbacRoleModel, RbacRolePermission
from kanban.admin.principal_service import (
    _is_verified_workspace_or_server_admin,
    add_group_member,
    provision_group,
    reset_password,
    unbind_role,
    update_principal,
)
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.auth.local.hashing import get_auth_pepper, hash_password_sync
from kanban.tests.security.helpers import (
    add_group_member as seed_group_member,
)
from kanban.tests.security.helpers import (
    add_role_binding,
    create_group,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def setup_test_key_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set up deterministic test key material for local credential resets."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _as_admin_aal2(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll confirmed TOTP factor and set AAL2 resolver principal."""
    enrolled: set[uuid.UUID] = api_env.seed.info.setdefault("totp_enrolled", set())
    if user.id not in enrolled:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
            {"p_id": user.id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
        )
        pending = await api_env.seed.execute(
            text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
            {"p_id": user.id},
        )
        row = pending.mappings().first()
        if row is not None:
            await api_env.seed.execute(
                text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
                {"p_fid": row["id"]},
            )
        await api_env.seed.commit()
        enrolled.add(user.id)

    now = datetime.now(UTC)
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        aal2_verified_at=now,
        aal2_last_active_at=now,
    )


async def _seed_local_cred(session: AsyncSession, principal_id: uuid.UUID, username: str) -> str:
    """Create a local credential for a user and return its original password hash."""
    pw_hash = hash_password_sync("InitialSecret1234!", get_auth_pepper())
    await session.execute(text("SET LOCAL app.is_setup_claim = 'true'"))
    await session.execute(
        text("SELECT kb_auth.local_admin_create(:pid, :uname, :h, 'pepper-v1')"),
        {"pid": principal_id, "uname": username, "h": pw_hash},
    )
    return pw_hash


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_1_authorized_dominance_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 1: WORKSPACE_ADMIN manages members/groups; SERVER_ADMIN manages peer SERVER_ADMINs."""
    sa1 = await make_user("sa-dom-1", workspace_role="SERVER_ADMIN")
    sa2 = await make_user("sa-dom-2", workspace_role="SERVER_ADMIN")
    ws_admin = await make_user("ws-dom-1", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("mem-dom-1", workspace_role="WORKSPACE_MEMBER")

    grp_plain = await provision_group(
        api_env.seed, api_env.workspace_id, ws_admin.id, name="plain-team"
    )
    grp_sa = await provision_group(api_env.seed, api_env.workspace_id, sa1.id, name="sa-team")
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        uuid.UUID(grp_sa["id"]),
        role="SERVER_ADMIN",
        scope_type="server",
    )
    await api_env.seed.commit()

    # 1. WORKSPACE_ADMIN manages subordinate WORKSPACE_MEMBER and plain group
    await _as_admin_aal2(api_env, ws_admin)
    r_pw = await api_env.client.post(
        f"/api/v1/admin/principals/{member.id}/password",
        json={"password": "NewMemberPassword123!"},
    )
    assert r_pw.status_code == 200

    r_patch = await api_env.client.patch(
        f"/api/v1/admin/principals/{member.id}",
        json={"display_name": "Updated Member", "status": "deactivated"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["status"] == "deactivated"

    r_reactivate = await api_env.client.patch(
        f"/api/v1/admin/principals/{member.id}",
        json={"status": "active"},
    )
    assert r_reactivate.status_code == 200

    r_grp = await api_env.client.post(f"/api/v1/admin/groups/{grp_plain['id']}/members/{member.id}")
    assert r_grp.status_code == 200

    # 2. SERVER_ADMIN manages peer SERVER_ADMIN and SERVER_ADMIN-bound group
    await _as_admin_aal2(api_env, sa1)
    r_sa_grp = await api_env.client.post(f"/api/v1/admin/groups/{grp_sa['id']}/members/{member.id}")
    assert r_sa_grp.status_code == 200

    r_sa_pw = await api_env.client.post(
        f"/api/v1/admin/principals/{sa2.id}/password",
        json={"password": "NewPeerAdminPassword123!"},
    )
    assert r_sa_pw.status_code == 200

    r_sa_deact = await api_env.client.patch(
        f"/api/v1/admin/principals/{sa2.id}",
        json={"status": "deactivated"},
    )
    assert r_sa_deact.status_code == 200

    r_sa_unbind = await api_env.client.request(
        "DELETE",
        "/api/v1/admin/role-bindings",
        json={"principal_id": str(sa2.id), "role": "SERVER_ADMIN", "scope_type": "server"},
    )
    assert r_sa_unbind.status_code == 200


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2_workspace_admin_takeover_dos_and_group_escalation_blocked(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2: WORKSPACE_ADMIN fails 403 against SERVER_ADMINs and privileged groups."""
    sa1 = await make_user("sa-2a", workspace_role="SERVER_ADMIN")
    sa2 = await make_user("sa-2b", workspace_role="SERVER_ADMIN")
    ws_admin = await make_user("ws-2", workspace_role="WORKSPACE_ADMIN")
    indirect_user = await make_user("indirect-sa", workspace_role="WORKSPACE_MEMBER")
    label_sa_user = await make_user("label-sa", workspace_role="WORKSPACE_MEMBER")

    # Seed existing local cred on sa1 (sa2 remains SSO-only to cover credential mint vector)
    sa1_orig_hash = await _seed_local_cred(api_env.seed, sa1.id, "sa2a")
    # Seed active MCP API key on sa2 to assert no DoS revocation occurs
    sa2_key_id = uuid.uuid4()
    sa2_key = McpApiKey(
        id=sa2_key_id,
        workspace_id=api_env.workspace_id,
        principal_id=sa2.id,
        surface="agent",
        key_prefix="kb_agt_",
        key_sha256=b"\xab" * 32,
        display_hint="sa02",
        label="SA2 Key",
        scopes=["agent:read"],
        scope_tier="workspace",
        owner_kind="personal_user",
        created_by_id=sa2.id,
    )
    api_env.seed.add(sa2_key)

    # Ancestor group bound to SERVER_ADMIN -> child subgroup inherits SERVER_ADMIN via closure
    grp_sa_parent = await create_group(api_env.seed, api_env.workspace_id, name="sa-parent")
    grp_sa_child = await create_group(api_env.seed, api_env.workspace_id, name="sa-child")
    await seed_group_member(api_env.seed, api_env.workspace_id, grp_sa_parent, grp_sa_child)
    await seed_group_member(api_env.seed, api_env.workspace_id, grp_sa_child, indirect_user.id)
    await add_role_binding(
        api_env.seed, api_env.workspace_id, grp_sa_parent, role="SERVER_ADMIN", scope_type="server"
    )

    # Group with custom workspace:* role label (seeded under kanban_migrator)
    grp_ws_perm = await create_group(api_env.seed, api_env.workspace_id, name="ws-perm-grp")
    await api_env.seed.execute(text("SET LOCAL ROLE kanban_migrator"))
    ws_perm_role = RbacRoleModel(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        slug="custom-ws-priv",
        name="Custom WS Priv",
        color_hex="#112233",
        is_system=False,
    )
    sys_admin_role = RbacRoleModel(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        slug="system-admin",
        name="System Admin",
        color_hex="#445566",
        is_system=True,
        system_role="SERVER_ADMIN",
    )
    api_env.seed.add_all([ws_perm_role, sys_admin_role])
    await api_env.seed.flush()
    api_env.seed.add(
        RbacRolePermission(
            workspace_id=api_env.workspace_id,
            role_id=ws_perm_role.id,
            permission_key="workspace:manage_members",
            effect="ALLOW",
        )
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO principal_role_labels (workspace_id, principal_id, role_id) "
            "VALUES (:ws, :pid, :rid)"
        ),
        {"ws": api_env.workspace_id, "pid": grp_ws_perm, "rid": ws_perm_role.id},
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO principal_role_labels (workspace_id, principal_id, role_id) "
            "VALUES (:ws, :pid, :rid)"
        ),
        {"ws": api_env.workspace_id, "pid": label_sa_user.id, "rid": sys_admin_role.id},
    )
    await api_env.seed.flush()
    await api_env.seed.execute(text("RESET ROLE"))
    await api_env.seed.commit()

    await _as_admin_aal2(api_env, ws_admin)

    # 1. Password reset/mint blocked for direct, SSO, closure-inherited, & label SERVER_ADMIN
    for target_id in (sa1.id, sa2.id, indirect_user.id, label_sa_user.id):
        r_pw = await api_env.client.post(
            f"/api/v1/admin/principals/{target_id}/password",
            json={"password": "AttackerPassword123!"},
        )
        assert r_pw.status_code == 403
        assert r_pw.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Verify sa1 hash unchanged and sa2 has no minted credential
    api_env.seed.expire_all()
    sa1_hash = (
        await api_env.seed.execute(
            text("SELECT password_hash FROM local_admin_credentials WHERE principal_id = :pid"),
            {"pid": sa1.id},
        )
    ).scalar_one()
    assert sa1_hash == sa1_orig_hash
    assert (
        await api_env.seed.execute(
            text("SELECT 1 FROM local_admin_credentials WHERE principal_id = :pid"),
            {"pid": sa2.id},
        )
    ).scalar_one_or_none() is None

    # 2. Deactivate and display_name edit blocked against direct + indirect SERVER_ADMIN
    for target_id in (sa2.id, indirect_user.id):
        r_deact = await api_env.client.patch(
            f"/api/v1/admin/principals/{target_id}",
            json={"status": "deactivated", "display_name": "Hijacked"},
        )
        assert r_deact.status_code == 403
        assert r_deact.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Verify sa2 remains ACTIVE and MCP key unrevoked
    api_env.seed.expire_all()
    sa2_status = (
        await api_env.seed.execute(
            text("SELECT status FROM principals WHERE id = :pid"), {"pid": sa2.id}
        )
    ).scalar_one()
    assert sa2_status == "ACTIVE"
    sa2_revoked = (
        await api_env.seed.execute(
            text("SELECT revoked_at FROM mcp_api_keys WHERE id = :kid"), {"kid": sa2_key_id}
        )
    ).scalar_one()
    assert sa2_revoked is None

    # 3. Unbind SERVER_ADMIN role (even with >=2 active SERVER_ADMINs) blocked for WORKSPACE_ADMIN
    r_unbind = await api_env.client.request(
        "DELETE",
        "/api/v1/admin/role-bindings",
        json={"principal_id": str(sa2.id), "role": "SERVER_ADMIN", "scope_type": "server"},
    )
    assert r_unbind.status_code == 403
    assert r_unbind.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 4. Group injection into direct SA group, child-of-SA group, & workspace:* label group blocked
    for priv_gid in (grp_sa_parent, grp_sa_child, grp_ws_perm):
        r_inj = await api_env.client.post(f"/api/v1/admin/groups/{priv_gid}/members/{ws_admin.id}")
        assert r_inj.status_code == 403
        assert r_inj.json()["code"] == "INSUFFICIENT_CAPABILITY"


@pytest.mark.asyncio
async def test_case_3_dominance_rls_vs_unbound_mode_parity(
    db_session: AsyncSession,
) -> None:
    """Case 3: Covers RLS-bound vs unbound helper parity and WORKSPACE_ADMIN group dominance."""
    ws_id = await create_workspace(db_session, name="RBAC5-Case3")
    sa_id = await create_user(db_session, ws_id, handle="@sa3", display_name="SA 3")
    ws_admin_id = await create_user(db_session, ws_id, handle="@wa3", display_name="WA 3")
    member_id = await create_user(db_session, ws_id, handle="@m3", display_name="Member 3")
    plain_member_id = await create_user(
        db_session, ws_id, handle="@pm3", display_name="Plain Member 3"
    )
    grp_wa = await create_group(db_session, ws_id, name="wa-grp")

    await add_role_binding(db_session, ws_id, sa_id, role="SERVER_ADMIN", scope_type="server")
    await add_role_binding(
        db_session, ws_id, ws_admin_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_id, member_id, role="WORKSPACE_MEMBER", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_id, plain_member_id, role="WORKSPACE_MEMBER", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_id, grp_wa, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await rebuild_era(db_session, ws_id)

    # 1. Unbound non-RLS mode: WORKSPACE_ADMIN dominates grp_wa, WORKSPACE_MEMBER does not
    assert await _is_verified_workspace_or_server_admin(db_session, ws_id, ws_admin_id) is True
    assert await _is_verified_workspace_or_server_admin(db_session, ws_id, sa_id) is True
    assert await _is_verified_workspace_or_server_admin(db_session, ws_id, member_id) is False

    with pytest.raises(ProblemException) as exc_mem:
        await add_group_member(db_session, ws_id, member_id, grp_wa, member_id)
    assert exc_mem.value.status == 403

    # WORKSPACE_ADMIN can add member to WORKSPACE_ADMIN-bound group
    res_add = await add_group_member(db_session, ws_id, ws_admin_id, grp_wa, member_id)
    assert res_add["status"] == "member_added"

    # 2. RLS-bound mode: spoofed actor_id=ws_admin_id rejected when app.principal_id=plain_member
    await db_session.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"), {"ws": str(ws_id)}
    )
    await db_session.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"), {"pid": str(plain_member_id)}
    )
    assert await _is_verified_workspace_or_server_admin(db_session, ws_id, ws_admin_id) is False


@pytest.mark.asyncio
async def test_case_4_force_rls_anti_lockout_and_rollback_safety(
    db_session: AsyncSession,
) -> None:
    """Case 4: Preserves solo SERVER_ADMIN anti-lockout (409) and fail-closed dominance."""
    ws_id = await create_workspace(db_session, name="RBAC5-Case4")
    solo_sa_id = await create_user(db_session, ws_id, handle="@solosa", display_name="Solo SA")
    ws_admin_id = await create_user(db_session, ws_id, handle="@wa4", display_name="WA 4")
    await add_role_binding(db_session, ws_id, solo_sa_id, role="SERVER_ADMIN", scope_type="server")
    await add_role_binding(
        db_session, ws_id, ws_admin_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await rebuild_era(db_session, ws_id)

    # Drop to kanban_app under WORKSPACE_ADMIN RLS
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    await db_session.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"), {"ws": str(ws_id)}
    )
    await db_session.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"), {"pid": str(ws_admin_id)}
    )

    with pytest.raises(ProblemException) as exc_reset:
        await reset_password(db_session, ws_id, ws_admin_id, solo_sa_id, "HijackPassword123!")
    assert exc_reset.value.status == 403

    with pytest.raises(ProblemException) as exc_upd:
        await update_principal(db_session, ws_id, ws_admin_id, solo_sa_id, status="deactivated")
    assert exc_upd.value.status == 403

    # Switch RLS context to solo SERVER_ADMIN -> anti-lockout 409 LOCKOUT_PREVENTED preserved
    await db_session.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"), {"pid": str(solo_sa_id)}
    )
    with pytest.raises(ProblemException) as exc_lock:
        await unbind_role(db_session, ws_id, solo_sa_id, solo_sa_id, "SERVER_ADMIN", "server")
    assert exc_lock.value.status == 409
    assert exc_lock.value.code == "LOCKOUT_PREVENTED"
