# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and coverage tests for SEC-RBAC-003 (KAN-693).

Verifies that evaluate_granular_permissions() never short-circuits on
SERVER_ADMIN prior to enforcing principal active status, OBO agent
intersection, token_scopes, ephemeral_project_id, and CredentialBoundary.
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
    WORKSPACE_PERMISSIONS,
    GranularPermission,
    _filter_permissions_by_boundary,
    evaluate_granular_permissions,
    require_permissions,
)
from kanban.security.permissions import Capability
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

    from sqlalchemy.engine import Result
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.sql import Executable

    from kanban.tests.api.conftest import ApiEnv, SeededUser


async def _deactivate_principal(session: AsyncSession, principal_id: uuid.UUID) -> None:
    """Mark a principal DISABLED using a SAVEPOINT-safe update."""
    await session.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :pid"),
        {"pid": principal_id},
    )


async def _bind_server_admin(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> None:
    """Assign SERVER_ADMIN role binding for a principal."""
    await add_role_binding(
        session,
        workspace_id,
        principal_id,
        role="SERVER_ADMIN",
        scope_type="server",
    )


async def _enroll_and_confirm_totp(session: AsyncSession, principal_id: uuid.UUID) -> None:
    """Enroll and confirm a TOTP factor so admin AAL2 routes succeed."""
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


def _make_ctx(
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    is_server_admin: bool = True,
    token_scopes: tuple[str, ...] = ("session",),
) -> PrincipalContext:
    """Build a baseline PrincipalContext for SEC-RBAC-003 permission evaluation tests."""
    return PrincipalContext(
        principal_id=principal_id,
        workspace_id=workspace_id,
        token_scopes=token_scopes,
        aal_level=2,
        is_server_admin=is_server_admin,
    )


@pytest.mark.asyncio
async def test_case_1_active_server_admin_happy_path_non_regression(
    db_session: AsyncSession,
) -> None:
    """Case 1: Active SERVER_ADMIN with unrestricted scopes retains ALL_PERMISSIONS."""
    ws_id = await create_workspace(db_session, name="RBAC3-Case1")
    admin_id = await create_user(db_session, ws_id, handle="@sa1", display_name="SA 1")
    await _bind_server_admin(db_session, ws_id, admin_id)
    proj_id = await create_project(db_session, ws_id, identifier="C1", created_by_id=admin_id)
    await rebuild_era(db_session, ws_id)

    for scopes in (("session",), ("admin:destructive",)):
        ctx = _make_ctx(admin_id, ws_id, token_scopes=scopes)
        perms = await evaluate_granular_permissions(db_session, ctx, ws_id, proj_id)
        assert perms == set(ALL_PERMISSIONS)

    empty_scope_ctx = _make_ctx(admin_id, ws_id, token_scopes=())
    assert await evaluate_granular_permissions(db_session, empty_scope_ctx, ws_id, proj_id) == set()

    granted = await require_permissions(
        db_session,
        _make_ctx(admin_id, ws_id),
        ws_id,
        {GranularPermission.WORKSPACE_MANAGE_MCP_KEYS.value, GranularPermission.ISSUE_DELETE.value},
        project_id=proj_id,
    )
    assert granted == set(ALL_PERMISSIONS)


@pytest.mark.asyncio
async def test_case_2_deactivated_admin_and_obo_deactivated_agent_fail_closed(
    db_session: AsyncSession,
) -> None:
    """Case 2a: Deactivated SERVER_ADMIN or deactivated OBO agent gets zero permissions."""
    ws_id = await create_workspace(db_session, name="RBAC3-Case2a")
    admin_id = await create_user(db_session, ws_id, handle="@sa2a", display_name="SA 2a")
    await _bind_server_admin(db_session, ws_id, admin_id)
    agent_id = await create_agent(db_session, ws_id, display_name="OBO 2a")
    await _bind_server_admin(db_session, ws_id, agent_id)
    await rebuild_era(db_session, ws_id)

    # 1. Deactivate delegated OBO agent while human SERVER_ADMIN remains ACTIVE
    await _deactivate_principal(db_session, agent_id)
    obo_deact_ctx = PrincipalContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
        agent_principal_id=agent_id,
    )
    assert await evaluate_granular_permissions(db_session, obo_deact_ctx, ws_id) == set()

    # 2. Deactivate human SERVER_ADMIN (even with is_server_admin=True on context)
    await _deactivate_principal(db_session, admin_id)
    human_deact_ctx = _make_ctx(admin_id, ws_id)
    assert await evaluate_granular_permissions(db_session, human_deact_ctx, ws_id) == set()

    with pytest.raises(ProblemException) as exc_info:
        await require_permissions(
            db_session, human_deact_ctx, ws_id, GranularPermission.ISSUE_VIEW.value
        )
    assert exc_info.value.status == 404
    assert exc_info.value.code == "NOT_FOUND"


@pytest.mark.asyncio
async def test_case_2_server_admin_obo_intersection_narrows_to_agent_role(
    db_session: AsyncSession,
) -> None:
    """Case 2b: Active SERVER_ADMIN acting via OBO VIEWER agent is narrowed to VIEWER perms."""
    ws_id = await create_workspace(db_session, name="RBAC3-Case2b")
    admin_id = await create_user(db_session, ws_id, handle="@sa2b", display_name="SA 2b")
    await _bind_server_admin(db_session, ws_id, admin_id)
    proj_id = await create_project(db_session, ws_id, identifier="OBO", created_by_id=admin_id)
    viewer_agent_id = await create_agent(db_session, ws_id, display_name="Viewer Bot")
    await add_role_binding(
        db_session,
        ws_id,
        viewer_agent_id,
        role="VIEWER",
        scope_type="project",
        project_id=proj_id,
    )
    await rebuild_era(db_session, ws_id)

    obo_ctx = PrincipalContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
        agent_principal_id=viewer_agent_id,
    )
    perms = await evaluate_granular_permissions(db_session, obo_ctx, ws_id, proj_id)
    assert perms == DEFAULT_BUILTIN_ROLE_PERMISSIONS["VIEWER"]
    assert GranularPermission.ISSUE_DELETE.value not in perms
    assert GranularPermission.WORKSPACE_MANAGE_MEMBERS.value not in perms


@pytest.mark.asyncio
async def test_case_2_server_admin_token_scopes_narrow_permissions(
    db_session: AsyncSession,
) -> None:
    """Case 2c: Token scopes narrow SERVER_ADMIN instead of bypassing."""
    ws_id = await create_workspace(db_session, name="RBAC3-Case2c")
    admin_id = await create_user(db_session, ws_id, handle="@sa2c", display_name="SA 2c")
    await _bind_server_admin(db_session, ws_id, admin_id)
    proj_id = await create_project(db_session, ws_id, identifier="SCP", created_by_id=admin_id)

    expectations: list[tuple[tuple[str, ...], set[str]]] = [
        (("read",), {GranularPermission.ISSUE_VIEW.value}),
        (("agent:read",), {GranularPermission.ISSUE_VIEW.value}),
        (("docs:read",), {GranularPermission.ISSUE_VIEW.value}),
        (
            ("comment",),
            {GranularPermission.ISSUE_VIEW.value, GranularPermission.ISSUE_COMMENT.value},
        ),
        (
            ("share",),
            {GranularPermission.ISSUE_VIEW.value, GranularPermission.ISSUE_MANAGE_ACL.value},
        ),
        (
            ("write",),
            set(
                (
                    ISSUE_PERMISSIONS
                    - {
                        GranularPermission.ISSUE_DELETE.value,
                        GranularPermission.ISSUE_ARCHIVE.value,
                        GranularPermission.ISSUE_MANAGE_ACL.value,
                    }
                )
                | FIELD_PERMISSIONS
            ),
        ),
        (
            ("agent:write",),
            set(
                (
                    ISSUE_PERMISSIONS
                    - {
                        GranularPermission.ISSUE_DELETE.value,
                        GranularPermission.ISSUE_ARCHIVE.value,
                        GranularPermission.ISSUE_MANAGE_ACL.value,
                    }
                )
                | FIELD_PERMISSIONS
            ),
        ),
        (
            ("docs:write",),
            set(
                (
                    ISSUE_PERMISSIONS
                    - {
                        GranularPermission.ISSUE_DELETE.value,
                        GranularPermission.ISSUE_ARCHIVE.value,
                        GranularPermission.ISSUE_MANAGE_ACL.value,
                    }
                )
                | FIELD_PERMISSIONS
            ),
        ),
        (("admin:write",), set(ALL_PERMISSIONS) - {GranularPermission.ISSUE_DELETE.value}),
        (("nonexistent:scope",), set()),
    ]
    for scopes, expected in expectations:
        ctx = _make_ctx(admin_id, ws_id, token_scopes=scopes)
        actual = await evaluate_granular_permissions(db_session, ctx, ws_id, proj_id)
        assert actual == expected, f"Scope mismatch for {scopes}"


@pytest.mark.asyncio
async def test_case_2_server_admin_ephemeral_and_boundary_confinement(
    db_session: AsyncSession,
) -> None:
    """Case 2d: Ephemeral project_id and CredentialBoundary confine SERVER_ADMIN."""
    ws_id = await create_workspace(db_session, name="RBAC3-Case2d")
    other_ws_id = uuid.uuid4()
    admin_id = await create_user(db_session, ws_id, handle="@sa2d", display_name="SA 2d")
    await _bind_server_admin(db_session, ws_id, admin_id)
    proj_a = await create_project(db_session, ws_id, identifier="PRJA", created_by_id=admin_id)
    proj_b = await create_project(db_session, ws_id, identifier="PRJB", created_by_id=admin_id)
    issue_a = await create_registered_object(
        db_session, ws_id, kind="issue", key="PRJA-1", project_id=proj_a, created_by_id=admin_id
    )
    issue_b = await create_registered_object(
        db_session, ws_id, kind="issue", key="PRJB-1", project_id=proj_b, created_by_id=admin_id
    )
    ws_doc = await create_registered_object(
        db_session, ws_id, kind="doc", key="DOC-1", project_id=None, created_by_id=admin_id
    )

    # Ephemeral project confinement
    eph_ctx = PrincipalContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
        ephemeral_project_id=proj_a,
    )
    assert await evaluate_granular_permissions(db_session, eph_ctx, ws_id, project_id=proj_a) == (
        set(ALL_PERMISSIONS) - WORKSPACE_PERMISSIONS
    )
    assert (
        await evaluate_granular_permissions(db_session, eph_ctx, ws_id, object_id=issue_a)
        == set(ALL_PERMISSIONS) - WORKSPACE_PERMISSIONS
    )
    assert await evaluate_granular_permissions(db_session, eph_ctx, ws_id, project_id=proj_b) == (
        set()
    )
    assert await evaluate_granular_permissions(db_session, eph_ctx, ws_id, object_id=issue_b) == (
        set()
    )
    assert await evaluate_granular_permissions(db_session, eph_ctx, ws_id) == set()

    # CredentialBoundary: project-scoped with capability mask
    boundary = CredentialBoundary(
        scope_tier="project",
        surface="mcp_agent",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_a}),
        capability_mask=(
            Capability.VIEW
            | Capability.COMMENT
            | Capability.EDIT
            | Capability.TRANSITION
            | Capability.LINK
            | Capability.SHARE
            | Capability.DELETE
        ),
    )
    bnd_ctx = PrincipalContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
        credential_boundary=boundary,
    )
    # Disallowed workspace
    assert await evaluate_granular_permissions(db_session, bnd_ctx, other_ws_id, proj_a) == set()
    # Disallowed project
    assert await evaluate_granular_permissions(db_session, bnd_ctx, ws_id, proj_b) == set()
    # Disallowed object in project B
    assert (
        await evaluate_granular_permissions(db_session, bnd_ctx, ws_id, object_id=issue_b) == set()
    )
    # Workspace-level doc rejected under project boundary
    assert (
        await evaluate_granular_permissions(db_session, bnd_ctx, ws_id, object_id=ws_doc) == set()
    )
    # Allowed project strips WORKSPACE_PERMISSIONS even when boundary doesn't grant ADMIN
    allowed_perms = await evaluate_granular_permissions(
        db_session, bnd_ctx, ws_id, project_id=proj_a, object_id=issue_a
    )
    assert not (allowed_perms & WORKSPACE_PERMISSIONS)
    assert GranularPermission.ISSUE_VIEW.value in allowed_perms
    assert GranularPermission.ISSUE_MANAGE_ACL.value in allowed_perms
    assert GranularPermission.ISSUE_DELETE.value in allowed_perms

    # Workspace scope call with project boundary still strips WORKSPACE_PERMISSIONS
    ws_level_perms = await evaluate_granular_permissions(db_session, bnd_ctx, ws_id)
    assert not (ws_level_perms & WORKSPACE_PERMISSIONS)

    # Boundary with ADMIN capability_mask + scope_tier='project' strips WORKSPACE_PERMISSIONS
    admin_mask_proj_boundary = CredentialBoundary(
        scope_tier="project",
        surface="mcp_admin",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_a}),
        capability_mask=Capability.ALL,
    )
    bnd_admin_mask_ctx = PrincipalContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
        credential_boundary=admin_mask_proj_boundary,
    )
    masked_perms = await evaluate_granular_permissions(
        db_session, bnd_admin_mask_ctx, ws_id, project_id=proj_a
    )
    assert masked_perms == set(ALL_PERMISSIONS) - WORKSPACE_PERMISSIONS

    # Workspace-tier boundary with ADMIN mask retains WORKSPACE_PERMISSIONS
    ws_boundary = CredentialBoundary(
        scope_tier="workspace",
        surface="mcp_admin",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset(),
        capability_mask=Capability.ADMIN | Capability.VIEW,
    )
    ws_bnd_ctx = PrincipalContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
        credential_boundary=ws_boundary,
    )
    ws_bnd_perms = await evaluate_granular_permissions(
        db_session, ws_bnd_ctx, ws_id, project_id=proj_a
    )
    assert ws_bnd_perms == set(WORKSPACE_PERMISSIONS) | {GranularPermission.ISSUE_VIEW.value}

    # Boundary helper edge cases (capability_mask=None and unknown permission passthrough)
    class _MasklessBoundary:
        capability_mask = None

    assert _filter_permissions_by_boundary(
        {"issue:view", "custom:special"}, _MasklessBoundary()
    ) == {"issue:view"}
    assert (
        _filter_permissions_by_boundary(
            {"issue:view", "custom:special"},
            CredentialBoundary(
                scope_tier="workspace",
                surface="mcp_agent",
                capability_mask=Capability.NONE,
            ),
        )
        == set()
    )


@pytest.mark.asyncio
async def test_case_3_db_role_check_fallback_and_non_admin_union(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 3: Covers DB app_principal_has_role, exception fallback, custom roles, and ACLs."""
    ws_id = await create_workspace(db_session, name="RBAC3-Case3")
    owner_id = await create_user(db_session, ws_id, handle="@owner3", display_name="Owner 3")
    user_id = await create_user(db_session, ws_id, handle="@user3", display_name="User 3")
    grp_id = await create_group(db_session, ws_id, name="Team3")
    await add_group_member(db_session, ws_id, grp_id, user_id)

    proj_a = await create_project(db_session, ws_id, identifier="PA3", created_by_id=owner_id)
    proj_b = await create_project(db_session, ws_id, identifier="PB3", created_by_id=owner_id)
    issue_a = await create_registered_object(
        db_session, ws_id, kind="issue", key="PA3-1", project_id=proj_a, created_by_id=owner_id
    )

    # Built-in role bindings across scopes (mismatch + match) + group role binding + custom label
    await add_role_binding(
        db_session, ws_id, user_id, role="WORKSPACE_GUEST", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_id, user_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_b
    )
    await add_role_binding(
        db_session, ws_id, user_id, role="MEMBER", scope_type="project", project_id=proj_b
    )
    await add_role_binding(
        db_session, ws_id, grp_id, role="VIEWER", scope_type="project", project_id=proj_b
    )
    await add_role_binding(
        db_session, ws_id, grp_id, role="VIEWER", scope_type="project", project_id=proj_a
    )

    # Custom role + custom permission + builtin slug role label (seeded under migrator authority)
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_migrator"))
    custom_role = RbacRoleModel(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        slug="custom_qa_role",
        name="Custom QA",
        color_hex="#336699",
        is_system=False,
        system_role=None,
    )
    builtin_label_role = RbacRoleModel(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        slug="PROJECT_ADMIN",
        name="Project Admin Label",
        color_hex="#993366",
        is_system=True,
        system_role="PROJECT_ADMIN",
    )
    db_session.add_all([custom_role, builtin_label_role])
    await db_session.flush()
    db_session.add(
        RbacRolePermission(
            workspace_id=ws_id,
            role_id=custom_role.id,
            permission_key=GranularPermission.ISSUE_LINK.value,
            effect="ALLOW",
            project_id=proj_a,
        )
    )
    await db_session.execute(
        text(
            "INSERT INTO principal_role_labels (workspace_id, principal_id, role_id, project_id) "
            "VALUES (:ws, :pid, :rid, :proj)"
        ),
        {"ws": ws_id, "pid": user_id, "rid": custom_role.id, "proj": proj_a},
    )
    await db_session.execute(
        text(
            "INSERT INTO principal_role_labels (workspace_id, principal_id, role_id, project_id) "
            "VALUES (:ws, :pid, :rid, :proj)"
        ),
        {"ws": ws_id, "pid": grp_id, "rid": builtin_label_role.id, "proj": proj_b},
    )
    await db_session.flush()
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))

    # Direct resource ACL entries on issue_a covering all Capability branches + DENY
    await add_acl_entry(
        db_session,
        ws_id,
        issue_a,
        user_id,
        capability_mask=int(
            Capability.VIEW
            | Capability.COMMENT
            | Capability.EDIT
            | Capability.TRANSITION
            | Capability.LINK
            | Capability.SHARE
            | Capability.DELETE
        ),
        effect="ALLOW",
    )
    await add_acl_entry(
        db_session,
        ws_id,
        issue_a,
        grp_id,
        capability_mask=int(Capability.DELETE),
        effect="DENY",
    )
    await rebuild_era(db_session, ws_id)

    # Non-admin context exercises DB app_principal_has_role (False) + role/label/ACL aggregation
    user_ctx = _make_ctx(user_id, ws_id, is_server_admin=False)
    perms_a = await evaluate_granular_permissions(
        db_session, user_ctx, ws_id, project_id=proj_a, object_id=issue_a
    )
    assert GranularPermission.ISSUE_LINK.value in perms_a
    assert GranularPermission.ISSUE_MANAGE_ACL.value in perms_a
    assert GranularPermission.ISSUE_DELETE.value not in perms_a

    # Also evaluate proj_b to cover PROJECT_ADMIN/MEMBER/VIEWER/label matches + WORKSPACE_ADMIN
    await add_role_binding(
        db_session, ws_id, owner_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    owner_ctx = _make_ctx(owner_id, ws_id, is_server_admin=False)
    owner_perms = await evaluate_granular_permissions(
        db_session, owner_ctx, ws_id, project_id=proj_b
    )
    assert owner_perms == DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_ADMIN"]
    assert GranularPermission.FIELD_MODIFY_SUMMARY.value in await evaluate_granular_permissions(
        db_session, user_ctx, ws_id, project_id=proj_b
    )

    # DB RoleBinding SERVER_ADMIN with is_server_admin=False on PrincipalContext
    await _bind_server_admin(db_session, ws_id, owner_id)
    sa_via_db = await evaluate_granular_permissions(
        db_session,
        _make_ctx(owner_id, ws_id, is_server_admin=False, token_scopes=("read",)),
        ws_id,
        project_id=proj_a,
    )
    assert sa_via_db == {GranularPermission.ISSUE_VIEW.value}

    # Exception fallback in app_principal_has_role check falls back cleanly to single principal eval
    class _SimulatedRoleCheckError(RuntimeError):
        """Synthetic failure for app_principal_has_role fallback branch test."""

    orig_execute = db_session.execute

    async def _failing_role_check(statement: Executable) -> Result[tuple[bool]]:
        if "app_principal_has_role" in str(statement):
            raise _SimulatedRoleCheckError
        return await orig_execute(statement)

    monkeypatch.setattr(db_session, "execute", _failing_role_check)
    fallback_perms = await evaluate_granular_permissions(
        db_session,
        _make_ctx(owner_id, ws_id, is_server_admin=False, token_scopes=("comment",)),
        ws_id,
        project_id=proj_a,
    )
    assert fallback_perms == {
        GranularPermission.ISSUE_VIEW.value,
        GranularPermission.ISSUE_COMMENT.value,
    }


@pytest.mark.asyncio
async def test_case_4_require_permissions_404_and_error_codes(
    db_session: AsyncSession,
) -> None:
    """Case 4: Enforce anti-enumeration 404 and explicit 403 error_code titles."""
    ws_id = await create_workspace(db_session, name="RBAC3-Case4")
    user_id = await create_user(db_session, ws_id, handle="@user4", display_name="User 4")
    proj_id = await create_project(db_session, ws_id, identifier="C4", created_by_id=user_id)
    await add_role_binding(
        db_session, ws_id, user_id, role="VIEWER", scope_type="project", project_id=proj_id
    )
    ctx = _make_ctx(user_id, ws_id, is_server_admin=False)

    with pytest.raises(ProblemException) as exc_404:
        await require_permissions(
            db_session,
            ctx,
            ws_id,
            GranularPermission.ISSUE_VIEW.value,
            project_id=proj_id,
            object_readable=False,
        )
    assert exc_404.value.status == 404

    with pytest.raises(ProblemException) as exc_cap:
        await require_permissions(
            db_session,
            ctx,
            ws_id,
            GranularPermission.WORKSPACE_EDIT_SETTINGS.value,
            project_id=proj_id,
            error_code="INSUFFICIENT_CAPABILITY",
        )
    assert exc_cap.value.status == 403
    assert exc_cap.value.code == "INSUFFICIENT_CAPABILITY"
    assert exc_cap.value.title == "Insufficient Capability"
    assert exc_cap.value.extra == {
        "missing_permissions": [GranularPermission.WORKSPACE_EDIT_SETTINGS.value]
    }


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_http_api_server_admin_narrowing_enforcement(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """HTTP API regression + exploit closure on PATCH /api/v1/workspaces/{id}."""
    admin = await make_user("sa-http", workspace_role="SERVER_ADMIN")
    await _enroll_and_confirm_totp(api_env.seed, admin.id)
    member_bot = await create_agent(api_env.seed, api_env.workspace_id, display_name="HTTP Member")
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        member_bot,
        role="WORKSPACE_MEMBER",
        scope_type="workspace",
    )
    await api_env.seed.commit()

    url = f"/api/v1/workspaces/{api_env.workspace_id}"

    # 1. Active SERVER_ADMIN with session scope succeeds (Case 1 happy path)
    api_env.resolver.principal = _make_ctx(
        admin.id, api_env.workspace_id, token_scopes=("session",)
    )
    ok_resp = await api_env.client.patch(url, json={"name": "RBAC3 Updated"})
    assert ok_resp.status_code == 200

    # 2. SERVER_ADMIN narrowed by read scope cannot edit workspace settings (Case 2)
    api_env.resolver.principal = _make_ctx(admin.id, api_env.workspace_id, token_scopes=("read",))
    read_resp = await api_env.client.patch(url, json={"name": "Blocked Read"})
    assert read_resp.status_code == 403

    # 3. SERVER_ADMIN acting via OBO WORKSPACE_MEMBER agent cannot edit workspace settings (Case 2)
    api_env.resolver.principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
        agent_principal_id=member_bot,
    )
    obo_resp = await api_env.client.patch(url, json={"name": "Blocked OBO"})
    assert obo_resp.status_code == 403

    # 4. SERVER_ADMIN confined by project-tier CredentialBoundary cannot edit workspace settings
    proj_boundary = CredentialBoundary(
        scope_tier="project",
        surface="mcp_admin",
        workspace_allowlist=frozenset({api_env.workspace_id}),
        project_allowlist=frozenset(),
        capability_mask=Capability.ALL,
    )
    api_env.resolver.principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
        credential_boundary=proj_boundary,
    )
    bnd_resp = await api_env.client.patch(url, json={"name": "Blocked Boundary"})
    assert bnd_resp.status_code == 403
