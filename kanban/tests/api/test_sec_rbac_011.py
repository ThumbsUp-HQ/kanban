# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression tests for SEC-RBAC-011 (KAN-779).

Covers the five fail-closed and explicit-DENY fixes in kanban.security.granular_permissions:
1. Subtracting explicit ResourceAclEntry DENY and RbacRolePermission DENY after ALLOW union.
2. Preventing project-scoped RoleBinding rows from leaking when project_id is None.
3. Failing closed on empty token_scopes and excluding destructive/ACL permissions from write scopes.
4. Enforcing workspace/project boundary allowlists and rejecting unknown permission keys.
5. Returning 404 anti-enumeration whenever GranularPermission.ISSUE_VIEW is missing.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from database.models import RbacRoleModel, RbacRolePermission
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.security.boundary import CredentialBoundary
from kanban.security.granular_permissions import (
    ALL_PERMISSIONS,
    DEFAULT_BUILTIN_ROLE_PERMISSIONS,
    FIELD_PERMISSIONS,
    ISSUE_PERMISSIONS,
    GranularPermission,
    _filter_permissions_by_boundary,
    _filter_permissions_by_token_scope,
    evaluate_granular_permissions,
    require_permissions,
)
from kanban.security.permissions import Capability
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

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _make_ctx(
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    is_server_admin: bool = False,
    token_scopes: tuple[str, ...] = ("session",),
    credential_boundary: CredentialBoundary | None = None,
) -> PrincipalContext:
    """Build a PrincipalContext for SEC-RBAC-011 unit and HTTP tests."""
    return PrincipalContext(
        principal_id=principal_id,
        workspace_id=workspace_id,
        token_scopes=token_scopes,
        aal_level=2,
        is_server_admin=is_server_admin,
        credential_boundary=credential_boundary,
    )


async def _enroll_and_confirm_totp(session: AsyncSession, principal_id: uuid.UUID) -> None:
    """Enroll and confirm a TOTP factor for AAL2 HTTP tests."""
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
    if p_row is not None:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )


@pytest.mark.asyncio
async def test_case_1_authorized_happy_paths_with_scopes_and_boundaries(
    db_session: AsyncSession,
) -> None:
    """Case 1: Authorized principals retain expected grants under valid scopes and boundaries."""
    ws_id = await create_workspace(db_session, name="RBAC11-Case1")
    owner_id = await create_user(db_session, ws_id, handle="@owner11", display_name="Owner 11")
    proj_admin_id = await create_user(db_session, ws_id, handle="@pa11", display_name="PA 11")
    proj_id = await create_project(db_session, ws_id, identifier="R11A", created_by_id=owner_id)
    issue_id = await create_registered_object(
        db_session, ws_id, kind="issue", key="R11A-1", project_id=proj_id, created_by_id=owner_id
    )

    await add_role_binding(
        db_session, ws_id, owner_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await add_role_binding(
        db_session,
        ws_id,
        proj_admin_id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await add_acl_entry(
        db_session,
        ws_id,
        issue_id,
        proj_admin_id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW | Capability.EDIT),
    )
    await rebuild_era(db_session, ws_id)

    allow_boundary = CredentialBoundary(
        scope_tier="project",
        surface="mcp_agent",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=Capability.VIEW | Capability.EDIT | Capability.TRANSITION,
    )
    pa_ctx = _make_ctx(
        proj_admin_id,
        ws_id,
        token_scopes=("write",),
        credential_boundary=allow_boundary,
    )
    granted = await require_permissions(
        db_session,
        pa_ctx,
        ws_id,
        {
            GranularPermission.ISSUE_VIEW.value,
            GranularPermission.ISSUE_CREATE.value,
            GranularPermission.FIELD_MODIFY_SUMMARY.value,
        },
        project_id=proj_id,
        object_id=issue_id,
    )
    assert GranularPermission.ISSUE_CREATE.value in granted
    assert GranularPermission.ISSUE_TRANSITION.value in granted
    assert GranularPermission.ISSUE_DELETE.value not in granted

    ws_admin_ctx = _make_ctx(owner_id, ws_id, token_scopes=("admin:destructive",))
    ws_perms = await evaluate_granular_permissions(db_session, ws_admin_ctx, ws_id, proj_id)
    assert ws_perms == DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_ADMIN"]


@pytest.mark.asyncio
async def test_case_2a_explicit_deny_overrides_role_and_acl_allows(
    db_session: AsyncSession,
) -> None:
    """Case 2a: Explicit ResourceAclEntry DENY and RbacRolePermission DENY override ALLOW."""
    ws_id = await create_workspace(db_session, name="RBAC11-Case2a")
    admin_id = await create_user(db_session, ws_id, handle="@admin11", display_name="Admin 11")
    user_id = await create_user(db_session, ws_id, handle="@user11", display_name="User 11")
    grp_id = await create_group(db_session, ws_id, name="Team11")
    await add_group_member(db_session, ws_id, grp_id, user_id)

    proj_id = await create_project(db_session, ws_id, identifier="R11D", created_by_id=admin_id)
    issue_id = await create_registered_object(
        db_session, ws_id, kind="issue", key="R11D-1", project_id=proj_id, created_by_id=admin_id
    )

    # Grant broad role bindings that explicit DENY entries must subtract from
    await add_role_binding(db_session, ws_id, admin_id, role="SERVER_ADMIN", scope_type="server")
    await add_role_binding(
        db_session,
        ws_id,
        user_id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )

    # Explicit RbacRolePermission DENY on custom role attached via group (seeded as kanban_migrator)
    await db_session.execute(text("SET LOCAL ROLE kanban_migrator"))
    deny_role = RbacRoleModel(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        slug="deny_override_role",
        name="Deny Override",
        color_hex="#cc3333",
        is_system=False,
        system_role=None,
    )
    db_session.add(deny_role)
    await db_session.flush()
    db_session.add_all(
        [
            RbacRolePermission(
                workspace_id=ws_id,
                role_id=deny_role.id,
                permission_key=GranularPermission.ISSUE_COPY.value,
                effect="ALLOW",
                project_id=proj_id,
            ),
            RbacRolePermission(
                workspace_id=ws_id,
                role_id=deny_role.id,
                permission_key=GranularPermission.ISSUE_DELETE.value,
                effect="DENY",
                project_id=proj_id,
            ),
            RbacRolePermission(
                workspace_id=ws_id,
                role_id=deny_role.id,
                permission_key=GranularPermission.ISSUE_LINK.value,
                effect="DENY",
                project_id=None,
            ),
        ]
    )
    await db_session.execute(
        text(
            "INSERT INTO principal_role_labels (workspace_id, principal_id, role_id, project_id) "
            "VALUES (:ws, :pid, :rid, :proj)"
        ),
        {"ws": ws_id, "pid": grp_id, "rid": deny_role.id, "proj": proj_id},
    )
    await db_session.flush()
    await db_session.execute(text("RESET ROLE"))

    # Explicit ResourceAclEntry DENY on SHARE & TRANSITION (even though PROJECT_ADMIN grants them)
    await add_acl_entry(
        db_session,
        ws_id,
        issue_id,
        user_id,
        effect="DENY",
        capability_mask=int(Capability.SHARE | Capability.TRANSITION),
    )
    await add_acl_entry(
        db_session,
        ws_id,
        issue_id,
        admin_id,
        effect="DENY",
        capability_mask=int(Capability.DELETE),
    )
    await rebuild_era(db_session, ws_id)

    user_perms = await evaluate_granular_permissions(
        db_session,
        _make_ctx(user_id, ws_id),
        ws_id,
        project_id=proj_id,
        object_id=issue_id,
    )
    # Role grants remain except explicitly denied ones
    assert GranularPermission.ISSUE_VIEW.value in user_perms
    assert GranularPermission.ISSUE_COPY.value in user_perms
    assert GranularPermission.ISSUE_DELETE.value not in user_perms
    assert GranularPermission.ISSUE_LINK.value not in user_perms
    assert GranularPermission.ISSUE_MANAGE_ACL.value not in user_perms
    assert GranularPermission.ISSUE_TRANSITION.value not in user_perms
    assert GranularPermission.FIELD_MODIFY_STATE.value not in user_perms

    # Even DB SERVER_ADMIN loses explicitly ACL-denied DELETE/ARCHIVE permissions on that object
    admin_perms = await evaluate_granular_permissions(
        db_session,
        _make_ctx(admin_id, ws_id, is_server_admin=False),
        ws_id,
        project_id=proj_id,
        object_id=issue_id,
    )
    assert GranularPermission.ISSUE_DELETE.value not in admin_perms
    assert GranularPermission.ISSUE_ARCHIVE.value not in admin_perms
    assert GranularPermission.ISSUE_CREATE.value in admin_perms

    # Explicit project-level VIEW DENY triggers 404 even when object_readable=True
    await add_acl_entry(
        db_session,
        ws_id,
        proj_id,
        user_id,
        effect="DENY",
        capability_mask=int(Capability.VIEW),
    )
    with pytest.raises(ProblemException) as exc_404:
        await require_permissions(
            db_session,
            _make_ctx(user_id, ws_id),
            ws_id,
            {GranularPermission.ISSUE_VIEW.value, GranularPermission.ISSUE_CREATE.value},
            project_id=proj_id,
            object_id=issue_id,
            object_readable=True,
        )
    assert exc_404.value.status == 404
    assert exc_404.value.code == "NOT_FOUND"


@pytest.mark.asyncio
async def test_case_2b_project_role_no_leak_and_fail_closed_scopes_boundaries(
    db_session: AsyncSession,
) -> None:
    """Case 2b: Project roles never leak to workspace scope; empty scopes/boundaries fail closed."""
    ws_id = await create_workspace(db_session, name="RBAC11-Case2b")
    other_ws_id = await create_workspace(db_session, name="RBAC11-OtherWS")
    owner_id = await create_user(db_session, ws_id, handle="@owner2b", display_name="Owner 2b")
    pa_only = await create_user(db_session, ws_id, handle="@paonly", display_name="PA Only")
    member_only = await create_user(db_session, ws_id, handle="@memonly", display_name="Mem Only")
    viewer_only = await create_user(db_session, ws_id, handle="@viewonly", display_name="View Only")

    proj_a = await create_project(db_session, ws_id, identifier="P11A", created_by_id=owner_id)
    proj_b = await create_project(db_session, ws_id, identifier="P11B", created_by_id=owner_id)

    await add_role_binding(
        db_session, ws_id, pa_only, role="PROJECT_ADMIN", scope_type="project", project_id=proj_a
    )
    await add_role_binding(
        db_session,
        ws_id,
        member_only,
        role="MEMBER",
        scope_type="project",
        project_id=proj_a,
    )
    await add_role_binding(
        db_session, ws_id, viewer_only, role="VIEWER", scope_type="project", project_id=proj_a
    )
    await rebuild_era(db_session, ws_id)

    # Project-scoped bindings MUST NOT leak when project_id=None or when evaluating proj_b
    for pid in (pa_only, member_only, viewer_only):
        ctx = _make_ctx(pid, ws_id)
        assert await evaluate_granular_permissions(db_session, ctx, ws_id, project_id=None) == set()
        assert (
            await evaluate_granular_permissions(db_session, ctx, ws_id, project_id=proj_b) == set()
        )
        proj_a_perms = await evaluate_granular_permissions(
            db_session, ctx, ws_id, project_id=proj_a
        )
        assert len(proj_a_perms) > 0

    # Empty token_scopes fails closed unconditionally
    assert _filter_permissions_by_token_scope(set(ALL_PERMISSIONS), ()) == set()
    assert (
        await evaluate_granular_permissions(
            db_session,
            _make_ctx(pa_only, ws_id, token_scopes=()),
            ws_id,
            project_id=proj_a,
        )
        == set()
    )

    # write / agent:write / docs:write exclude delete, archive, and manage_acl
    for write_scope in ("write", "agent:write", "docs:write"):
        narrowed = _filter_permissions_by_token_scope(set(ALL_PERMISSIONS), (write_scope,))
        assert narrowed == (
            (
                ISSUE_PERMISSIONS
                - {
                    GranularPermission.ISSUE_DELETE.value,
                    GranularPermission.ISSUE_ARCHIVE.value,
                    GranularPermission.ISSUE_MANAGE_ACL.value,
                }
            )
            | FIELD_PERMISSIONS
        )

    # Boundary fails closed on unknown keys and mismatched workspace/project allowlists
    ws_proj_boundary = CredentialBoundary(
        scope_tier="project",
        surface="mcp_agent",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_a}),
        capability_mask=Capability.ALL,
    )
    assert _filter_permissions_by_boundary(
        {"issue:view", "unknown:evil_perm"},
        ws_proj_boundary,
        workspace_id=ws_id,
        project_id=proj_a,
    ) == {"issue:view"}
    assert (
        _filter_permissions_by_boundary(
            {"issue:view"},
            ws_proj_boundary,
            workspace_id=other_ws_id,
            project_id=proj_a,
        )
        == set()
    )
    assert (
        _filter_permissions_by_boundary(
            {"issue:view"},
            ws_proj_boundary,
            workspace_id=ws_id,
            project_id=proj_b,
        )
        == set()
    )

    class _AllowlistOnlyBoundary:
        capability_mask = None

        @staticmethod
        def allows_workspace(target_ws: uuid.UUID) -> bool:
            return target_ws == ws_id

        @staticmethod
        def allows_project(target_proj: uuid.UUID) -> bool:
            return target_proj == proj_a

    assert _filter_permissions_by_boundary(
        {"issue:view", "custom:unregistered"},
        _AllowlistOnlyBoundary(),
        workspace_id=ws_id,
        project_id=proj_a,
    ) == {"issue:view"}


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_3_http_and_evaluator_mode_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 3: HTTP routes and direct evaluators enforce identical deny/scope/boundary rules."""
    ws_id = api_env.workspace_id
    admin = await make_user("rbac11-admin", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("rbac11-pa", workspace_role="WORKSPACE_GUEST")
    await _enroll_and_confirm_totp(api_env.seed, admin.id)

    proj_id = await create_project(
        api_env.seed, ws_id, identifier="R11HTTP", created_by_id=admin.id
    )
    await add_role_binding(
        api_env.seed,
        ws_id,
        proj_admin.id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await rebuild_era(api_env.seed, ws_id)
    await api_env.seed.commit()

    # 1. Safe issue creation succeeds under write scope for PROJECT_ADMIN
    api_env.resolver.principal = _make_ctx(
        proj_admin.id,
        ws_id,
        token_scopes=("write",),
    )
    create_resp = await api_env.client.post(
        f"/api/v1/projects/{proj_id}/issues",
        json={"summary": "RBAC11 HTTP Issue"},
    )
    assert create_resp.status_code == 201
    issue_key = create_resp.json()["key"]

    # 2. write scope MUST NOT permit archive (ISSUE_ARCHIVE excluded)
    archive_write_resp = await api_env.client.post(f"/api/v1/issues/{issue_key}/archive")
    assert archive_write_resp.status_code == 403

    # 3. Empty token_scopes fails closed (403 on workspace settings patch)
    api_env.resolver.principal = _make_ctx(admin.id, ws_id, token_scopes=())
    empty_ws_resp = await api_env.client.patch(
        f"/api/v1/workspaces/{ws_id}",
        json={"name": "Blocked Empty Scopes"},
    )
    assert empty_ws_resp.status_code == 403

    # 4. Project-scoped PROJECT_ADMIN cannot leak workspace:edit_settings onto PATCH /workspaces
    api_env.resolver.principal = _make_ctx(proj_admin.id, ws_id, token_scopes=("session",))
    leak_ws_resp = await api_env.client.patch(
        f"/api/v1/workspaces/{ws_id}",
        json={"name": "Blocked Project Role Leak"},
    )
    assert leak_ws_resp.status_code == 403

    # 5. Active WORKSPACE_ADMIN with session scope succeeds on PATCH /workspaces
    api_env.resolver.principal = _make_ctx(admin.id, ws_id, token_scopes=("session",))
    ok_ws_resp = await api_env.client.patch(
        f"/api/v1/workspaces/{ws_id}",
        json={"name": "RBAC11 Verified WS"},
    )
    assert ok_ws_resp.status_code == 200

    # 6. Project-allowlist boundary mismatch returns anti-enumeration 404 on HTTP POST issues
    blocked_proj_boundary = CredentialBoundary(
        scope_tier="project",
        surface="mcp_agent",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset(),
        capability_mask=Capability.ALL,
    )
    api_env.resolver.principal = _make_ctx(
        proj_admin.id,
        ws_id,
        token_scopes=("write",),
        credential_boundary=blocked_proj_boundary,
    )
    blocked_create_resp = await api_env.client.post(
        f"/api/v1/projects/{proj_id}/issues",
        json={"summary": "Blocked By Project Allowlist"},
    )
    assert blocked_create_resp.status_code == 404


@pytest.mark.asyncio
async def test_case_4_clean_db_rls_and_tenant_isolation(
    db_session: AsyncSession,
) -> None:
    """Case 4: Runs under kanban_app FORCE RLS with strict cross-tenant isolation."""
    ws_a = await create_workspace(db_session, name="RBAC11-TenantA")
    ws_b = await create_workspace(db_session, name="RBAC11-TenantB")
    user_a = await create_user(db_session, ws_a, handle="@ta", display_name="Tenant A User")
    proj_a = await create_project(db_session, ws_a, identifier="T11A", created_by_id=user_a)
    proj_b = await create_project(db_session, ws_b, identifier="T11B", created_by_id=user_a)

    await add_role_binding(
        db_session, ws_a, user_a, role="PROJECT_ADMIN", scope_type="project", project_id=proj_a
    )
    await rebuild_era(db_session, ws_a)

    # Drop bootstrap privilege to kanban_app with FORCE ROW LEVEL SECURITY active before assertions
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    await db_session.execute(
        text(
            "SELECT "
            "set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"p_id": str(user_a), "w_id": str(ws_a)},
    )
    role_row = (await db_session.execute(text("SELECT current_user"))).scalar_one()
    assert role_row == "kanban_app"

    # Cross-tenant evaluation returns empty set and require_permissions returns anti-enumeration 404
    cross_ctx = _make_ctx(user_a, ws_a, token_scopes=("session",))
    assert (
        await evaluate_granular_permissions(db_session, cross_ctx, ws_b, project_id=proj_b) == set()
    )
    with pytest.raises(ProblemException) as exc_cross:
        await require_permissions(
            db_session,
            cross_ctx,
            ws_b,
            GranularPermission.ISSUE_VIEW.value,
            project_id=proj_b,
        )
    assert exc_cross.value.status == 404
