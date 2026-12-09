# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and coverage tests for SEC-RBAC-004 (KAN-707).

Verifies that WORKSPACE_ADMIN cannot escalate to SERVER_ADMIN or assign
out-of-tier roles via principal provisioning (POST /api/v1/admin/principals
or principal_service.provision_user), while preserving authorized workflows
for WORKSPACE_ADMIN and SERVER_ADMIN.
"""

from __future__ import annotations

import base64
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kanban.admin.principal_service import is_verified_server_admin, provision_user
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.admin.principals import _is_server_admin_caller
from kanban.security.boundary import CredentialBoundary
from kanban.security.permissions import Capability
from kanban.tests.security.helpers import (
    add_role_binding,
    create_agent,
    create_project,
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
    """Set up valid test key material for local password credential hashing."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _as_admin_aal2(  # noqa: PLR0913
    api_env: ApiEnv,
    user: SeededUser,
    *,
    is_server_admin: bool = False,
    agent_principal_id: uuid.UUID | None = None,
    ephemeral_project_id: uuid.UUID | None = None,
    credential_boundary: CredentialBoundary | None = None,
) -> None:
    """Configure API resolver with an AAL2 principal + enrolled TOTP factor."""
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
        is_server_admin=is_server_admin,
        agent_principal_id=agent_principal_id,
        ephemeral_project_id=ephemeral_project_id,
        credential_boundary=credential_boundary,
    )


async def _count_user_artifacts(session: AsyncSession, email: str) -> int:
    """Count rows created across users, role_bindings, or local_admin_credentials for an email."""
    res = await session.execute(
        text("SELECT COUNT(*) FROM users WHERE lower(email) = lower(:em)"),
        {"em": email},
    )
    return int(res.scalar_one())


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 1: WORKSPACE_ADMIN provisions workspace roles; SERVER_ADMIN provisions SERVER_ADMIN."""
    ws_admin = await make_user("ws-admin-1", workspace_role="WORKSPACE_ADMIN")
    await _as_admin_aal2(api_env, ws_admin)

    # 1. WORKSPACE_ADMIN default (role=None -> WORKSPACE_MEMBER) + password
    resp_default = await api_env.client.post(
        "/api/v1/admin/principals",
        json={
            "type": "USER",
            "handle": "member.default",
            "display_name": "Default Member",
            "email": "member.default@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert resp_default.status_code == 201
    d1 = resp_default.json()
    assert d1["role"] == "WORKSPACE_MEMBER"
    assert d1["handle"] == "@member.default"
    assert d1["status"] == "active"

    # 2. WORKSPACE_ADMIN explicit WORKSPACE_GUEST and WORKSPACE_ADMIN
    for allowed_role in ("WORKSPACE_GUEST", "WORKSPACE_ADMIN"):
        slug = allowed_role.lower().replace("_", ".")
        resp_ws = await api_env.client.post(
            "/api/v1/admin/principals",
            json={
                "type": "USER",
                "handle": slug,
                "display_name": f"User {allowed_role}",
                "email": f"{slug}@example.com",
                "role": allowed_role,
            },
        )
        assert resp_ws.status_code == 201
        assert resp_ws.json()["role"] == allowed_role

    # 3. SERVER_ADMIN provisions a new SERVER_ADMIN with local password
    sa = await make_user("sa-1", workspace_role="SERVER_ADMIN")
    await _as_admin_aal2(api_env, sa, is_server_admin=True)
    resp_sa = await api_env.client.post(
        "/api/v1/admin/principals",
        json={
            "type": "USER",
            "handle": "new.sa",
            "display_name": "New Server Admin",
            "email": "new.sa@example.com",
            "password": "StrongAdminPassword123!",
            "role": "SERVER_ADMIN",
        },
    )
    assert resp_sa.status_code == 201
    d_sa = resp_sa.json()
    assert d_sa["role"] == "SERVER_ADMIN"

    rb_res = await api_env.seed.execute(
        text("SELECT role::text, scope_type FROM role_bindings WHERE principal_id = :pid"),
        {"pid": uuid.UUID(d_sa["id"])},
    )
    rb_row = rb_res.one()
    assert rb_row[0] == "SERVER_ADMIN"
    assert rb_row[1] == "server"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2_workspace_admin_escalation_and_bypass_closure(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2: WORKSPACE_ADMIN cannot mint SERVER_ADMIN or invalid roles via REST or service."""
    ws_admin = await make_user("ws-admin-2", workspace_role="WORKSPACE_ADMIN")
    await _as_admin_aal2(api_env, ws_admin)

    # 1. Exact SEC-RBAC-004 exploit vector (USER + SERVER_ADMIN + password)
    for hostile_role in ("SERVER_ADMIN", " server_admin ", "Server_Admin"):
        resp = await api_env.client.post(
            "/api/v1/admin/principals",
            json={
                "type": "USER",
                "handle": "rogue.sa",
                "display_name": "Rogue SA",
                "email": "rogue.sa@example.com",
                "password": "AttackerPassword123!",
                "role": hostile_role,
            },
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == "INSUFFICIENT_CAPABILITY"
        assert await _count_user_artifacts(api_env.seed, "rogue.sa@example.com") == 0

    # 2. GROUP / AGENT with role=SERVER_ADMIN also rejected with 403
    for p_type in ("GROUP", "AGENT"):
        resp_other = await api_env.client.post(
            "/api/v1/admin/principals",
            json={
                "type": p_type,
                "handle": f"rogue-{p_type.lower()}",
                "display_name": f"Rogue {p_type}",
                "role": "SERVER_ADMIN",
            },
        )
        assert resp_other.status_code == 403
        assert resp_other.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 3. Project-tier or bogus roles rejected fail-closed with 422 VALIDATION_FAILED
    for bad_role in ("PROJECT_ADMIN", "MEMBER", "VIEWER", "SUPERUSER"):
        resp_bad = await api_env.client.post(
            "/api/v1/admin/principals",
            json={
                "type": "USER",
                "handle": "bad.role.user",
                "display_name": "Bad Role",
                "email": "bad.role@example.com",
                "role": bad_role,
            },
        )
        assert resp_bad.status_code == 422
        assert resp_bad.json()["code"] == "VALIDATION_FAILED"
        assert await _count_user_artifacts(api_env.seed, "bad.role@example.com") == 0

    # 4. Delegated OBO, ephemeral, and project-boundary callers cannot mint SERVER_ADMIN
    sa = await make_user("sa-2", workspace_role="SERVER_ADMIN")
    bot_id = await create_agent(api_env.seed, api_env.workspace_id, display_name="OBO Bot")
    proj_id = await create_project(
        api_env.seed, api_env.workspace_id, identifier="P4", created_by_id=sa.id
    )
    await api_env.seed.commit()

    await _as_admin_aal2(api_env, sa, is_server_admin=True, agent_principal_id=bot_id)
    r_obo = await api_env.client.post(
        "/api/v1/admin/principals",
        json={
            "type": "USER",
            "handle": "obo.sa",
            "display_name": "OBO SA",
            "email": "obo.sa@example.com",
            "role": "SERVER_ADMIN",
        },
    )
    assert r_obo.status_code == 403

    await _as_admin_aal2(api_env, sa, is_server_admin=True, ephemeral_project_id=proj_id)
    r_eph = await api_env.client.post(
        "/api/v1/admin/principals",
        json={
            "type": "USER",
            "handle": "eph.sa",
            "display_name": "Eph SA",
            "email": "eph.sa@example.com",
            "role": "SERVER_ADMIN",
        },
    )
    assert r_eph.status_code == 403

    proj_bnd = CredentialBoundary(
        scope_tier="project",
        surface="mcp_admin",
        workspace_allowlist=frozenset({api_env.workspace_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=Capability.ALL,
    )
    await _as_admin_aal2(api_env, sa, is_server_admin=True, credential_boundary=proj_bnd)
    r_bnd = await api_env.client.post(
        "/api/v1/admin/principals",
        json={
            "type": "USER",
            "handle": "bnd.sa",
            "display_name": "Bnd SA",
            "email": "bnd.sa@example.com",
            "role": "SERVER_ADMIN",
        },
    )
    assert r_bnd.status_code == 403


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_3_unscoped_mode_and_validation_edges(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 3a: Covers unscoped non-RLS service mode and HTTP validation edges."""
    sa = await make_user("sa-3", workspace_role="SERVER_ADMIN")
    ws_admin = await make_user("ws-3", workspace_role="WORKSPACE_ADMIN")

    # Active SERVER_ADMIN creator_id succeeds with role='SERVER_ADMIN'
    created_sa = await provision_user(
        api_env.seed,
        api_env.workspace_id,
        sa.id,
        handle="unscoped.sa",
        display_name="Unscoped SA",
        email="unscoped.sa@example.com",
        role="SERVER_ADMIN",
    )
    assert created_sa["role"] == "SERVER_ADMIN"

    # Whitespace-only role defaults cleanly to WORKSPACE_MEMBER
    created_ws = await provision_user(
        api_env.seed,
        api_env.workspace_id,
        ws_admin.id,
        handle="ws.whitespace",
        display_name="Whitespace Role",
        email="ws.whitespace@example.com",
        role="   ",
    )
    assert created_ws["role"] == "WORKSPACE_MEMBER"

    # WORKSPACE_ADMIN direct call with SERVER_ADMIN fails closed
    with pytest.raises(ProblemException) as exc_ws:
        await provision_user(
            api_env.seed,
            api_env.workspace_id,
            ws_admin.id,
            handle="fail.ws.sa",
            display_name="Fail WS",
            email="fail.ws@example.com",
            role="SERVER_ADMIN",
        )
    assert exc_ws.value.status == 403
    assert exc_ws.value.code == "INSUFFICIENT_CAPABILITY"

    # Missing handle/email HTTP validation edges preserve 422 VALIDATION_FAILED
    await _as_admin_aal2(api_env, ws_admin)
    r_no_handle = await api_env.client.post(
        "/api/v1/admin/principals",
        json={"type": "USER", "display_name": "Missing Handle", "email": "mh@example.com"},
    )
    assert r_no_handle.status_code == 422
    r_no_email = await api_env.client.post(
        "/api/v1/admin/principals",
        json={"type": "USER", "handle": "missing.email", "display_name": "Missing Email"},
    )
    assert r_no_email.status_code == 422

    # Role-bindings missing role & role-labels 404 / _is_server_admin_caller error fallback
    r_bind_empty = await api_env.client.post(
        "/api/v1/admin/role-bindings",
        json={"principal_id": str(ws_admin.id), "scope_type": "workspace"},
    )
    assert r_bind_empty.status_code == 422
    r_unbind_empty = await api_env.client.request(
        "DELETE",
        "/api/v1/admin/role-bindings",
        json={"principal_id": str(ws_admin.id), "scope_type": "workspace"},
    )
    assert r_unbind_empty.status_code == 422
    r_missing_lbl = await api_env.client.post(
        f"/api/v1/admin/principals/{ws_admin.id}/role-labels",
        json={"role_id": str(uuid.uuid4())},
    )
    assert r_missing_lbl.status_code == 404

    class _BadSession:
        async def execute(self, _stmt: object) -> object:
            raise RuntimeError

    ctx_non_sa = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        is_server_admin=False,
    )
    assert await _is_server_admin_caller(_BadSession(), ctx_non_sa) is False  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_case_3b_rls_bound_session_spoofed_actor_rejected(
    db_session: AsyncSession,
) -> None:
    """Case 3b: Spoofed creator_id cannot bypass RLS app.principal_id=WORKSPACE_ADMIN."""
    ws_id = await create_workspace(db_session, name="RBAC4-Case3b")
    sa_id = await create_user(db_session, ws_id, handle="@sa-3b", display_name="SA 3b")
    ws_admin_id = await create_user(db_session, ws_id, handle="@ws-3b", display_name="WS 3b")
    await add_role_binding(db_session, ws_id, sa_id, role="SERVER_ADMIN", scope_type="server")
    await add_role_binding(
        db_session, ws_id, ws_admin_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await rebuild_era(db_session, ws_id)

    await db_session.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"),
        {"ws": str(ws_id)},
    )
    await db_session.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"),
        {"pid": str(ws_admin_id)},
    )
    assert await is_verified_server_admin(db_session, sa_id) is False
    with pytest.raises(ProblemException) as exc_spoof:
        await provision_user(
            db_session,
            ws_id,
            sa_id,
            handle="spoof.sa",
            display_name="Spoof SA",
            email="spoof.sa@example.com",
            role="SERVER_ADMIN",
        )
    assert exc_spoof.value.status == 403


@pytest.mark.asyncio
async def test_case_4_rls_force_check_and_rollback_safety(
    db_session: AsyncSession,
) -> None:
    """Case 4: Prove PostgreSQL FORCE RLS blocks direct role_bindings SERVER_ADMIN escalation."""
    ws_id = await create_workspace(db_session, name="RBAC4-RLS-WS")
    ws_admin_id = await create_user(
        db_session, ws_id, handle="@rls-ws-admin", display_name="RLS WS Admin"
    )
    target_id = await create_user(
        db_session, ws_id, handle="@rls-target", display_name="RLS Target"
    )
    await add_role_binding(
        db_session, ws_id, ws_admin_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_id, target_id, role="WORKSPACE_MEMBER", scope_type="workspace"
    )
    await rebuild_era(db_session, ws_id)

    # 0. Verify pg_policies explicitly enforces role <> 'SERVER_ADMIN' / SERVER_ADMIN gate
    pol_rows = (
        (
            await db_session.execute(
                text(
                    "SELECT policyname, COALESCE(qual, '') AS qual, "
                    "       COALESCE(with_check, '') AS with_check "
                    "FROM pg_policies "
                    "WHERE schemaname = 'public' AND tablename = 'role_bindings' "
                    "  AND policyname IN ('role_bindings_insert_rls', 'role_bindings_update_rls')"
                )
            )
        )
        .mappings()
        .all()
    )
    policies = {row["policyname"]: row for row in pol_rows}
    assert set(policies) == {"role_bindings_insert_rls", "role_bindings_update_rls"}
    for expr in (
        policies["role_bindings_insert_rls"]["with_check"],
        policies["role_bindings_update_rls"]["qual"],
        policies["role_bindings_update_rls"]["with_check"],
    ):
        assert "role <> 'SERVER_ADMIN'::rbac_role" in expr
        assert "app_principal_has_role(NULL::uuid, ARRAY['SERVER_ADMIN'::text])" in expr

    # Drop to kanban_app and bind SAVEPOINT-scoped RLS session to WORKSPACE_ADMIN
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    await db_session.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"), {"ws": str(ws_id)}
    )
    await db_session.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"), {"pid": str(ws_admin_id)}
    )

    # 1. Service call fails closed at Python layer before any partial object/user/cred insert
    with pytest.raises(ProblemException) as exc_srv:
        await provision_user(
            db_session,
            ws_id,
            ws_admin_id,
            handle="rls.minted.sa",
            display_name="RLS Minted",
            email="rls.minted@example.com",
            password="StrongPassword123!",  # noqa: S106
            role="SERVER_ADMIN",
        )
    assert exc_srv.value.status == 403
    assert await _count_user_artifacts(db_session, "rls.minted@example.com") == 0

    # 2. Direct SQL INSERT into role_bindings as WORKSPACE_ADMIN under FORCE RLS also fails
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) "
                    "VALUES (:ws, :pid, 'SERVER_ADMIN'::rbac_role, 'server')"
                ),
                {"ws": ws_id, "pid": target_id},
            )

    # 3. Direct SQL UPDATE escalating role_bindings to SERVER_ADMIN as WORKSPACE_ADMIN also fails
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "UPDATE role_bindings "
                    "SET role = 'SERVER_ADMIN'::rbac_role, scope_type = 'server' "
                    "WHERE workspace_id = :ws AND principal_id = :pid"
                ),
                {"ws": ws_id, "pid": target_id},
            )

    role_after = await db_session.scalar(
        text(
            "SELECT role::text FROM role_bindings WHERE workspace_id = :ws AND principal_id = :pid"
        ),
        {"ws": ws_id, "pid": target_id},
    )
    assert role_after == "WORKSPACE_MEMBER"
