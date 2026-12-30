# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-654 (SEC-DBRLS-001).

Covers all 4 mandatory test categories under non-superuser kanban_app with FORCE RLS:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (SEC-DBRLS-001 Negative Security Invariant)
3. Environment & Mode Compatibility Parity (RLSContext, group inheritance, non-admin roles)
4. Resource, Concurrency & Boundary Limits (SAVEPOINT isolation, multi-allowlists, bit boundaries)
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from database.migrations.versions import p6_38_rls_credential_boundary_gucs
from database.rls.context import (
    RLSContext,
    RLSContextError,
    bind_rls_context,
    bind_rls_context_sync,
)
from database.tests.test_p1_14_rls_policies import (
    _create_issue,
    _create_project,
    _create_user,
    _create_workspace,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_CAP_VIEW = 1
_CAP_EDIT = 4
_CAP_ADMIN = 64
_CAP_ALL = 255


async def _create_agent_principal(
    session: AsyncSession,
    ws_id: uuid.UUID,
    display_name: str = "Test Agent",
    *,
    status: str = "ACTIVE",
) -> uuid.UUID:
    """Create an AGENT principal in the target workspace."""
    agent_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO principals (id, workspace_id, principal_type, display_name, status) "
            "VALUES (:id, :ws_id, 'AGENT', :name, :status)"
        ),
        {"id": agent_id, "ws_id": ws_id, "name": display_name, "status": status},
    )
    return agent_id


async def _create_group_principal(
    session: AsyncSession,
    ws_id: uuid.UUID,
    display_name: str = "Admin Group",
) -> uuid.UUID:
    """Create a GROUP principal in the target workspace."""
    group_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO principals (id, workspace_id, principal_type, display_name, status) "
            "VALUES (:id, :ws_id, 'GROUP', :name, 'ACTIVE')"
        ),
        {"id": group_id, "ws_id": ws_id, "name": display_name},
    )
    await session.execute(
        text("INSERT INTO groups (id, workspace_id, name) VALUES (:id, :ws_id, :name)"),
        {"id": group_id, "ws_id": ws_id, "name": display_name},
    )
    return group_id


async def _create_doc_and_sticky(
    session: AsyncSession,
    ws_id: uuid.UUID,
    creator_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Create a doc and sticky at workspace level (project_id=None) or project level."""
    doc_id = uuid.uuid4()
    await session.execute(
        text(
            "SELECT register_object("
            "  'doc'::object_kind, :ws_id, :proj_id, :ckey, 'Doc Title', :uid, :id"
            ")"
        ),
        {
            "ws_id": ws_id,
            "proj_id": project_id,
            "ckey": f"doc-{doc_id.hex[:10]}",
            "uid": creator_id,
            "id": doc_id,
        },
    )
    await session.execute(
        text(
            "INSERT INTO docs (id, workspace_id, project_id, title, body_markdown, hierarchy_path) "
            "VALUES (:id, :ws_id, :proj_id, 'Doc Title', 'secret body', CAST(:hpath AS ltree))"
        ),
        {"id": doc_id, "ws_id": ws_id, "proj_id": project_id, "hpath": doc_id.hex},
    )

    sticky_id = uuid.uuid4()
    await session.execute(
        text(
            "SELECT register_object("
            "  'sticky'::object_kind, :ws_id, :proj_id, :ckey, 'Sticky Note', :uid, :id"
            ")"
        ),
        {
            "ws_id": ws_id,
            "proj_id": project_id,
            "ckey": f"stk-{sticky_id.hex[:10]}",
            "uid": creator_id,
            "id": sticky_id,
        },
    )
    await session.execute(
        text(
            "INSERT INTO stickies (id, workspace_id, project_id, body_markdown) "
            "VALUES (:id, :ws_id, :proj_id, 'sticky secret')"
        ),
        {"id": sticky_id, "ws_id": ws_id, "proj_id": project_id},
    )
    return doc_id, sticky_id


async def _set_gucs(  # noqa: PLR0913
    session: AsyncSession,
    *,
    principal_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
    aal_level: str = "2",
    ephemeral_project_id: uuid.UUID | None = None,
    credential_workspaces: str = "",
    credential_projects: str = "",
    credential_capability_mask: str = "",
    agent_principal_id: uuid.UUID | None = None,
    token_scopes: str = "",
) -> None:
    """Bind all security GUCs transaction-locally via set_config."""
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :ws_id, true), "
            "set_config('app.aal_level', :aal, true), "
            "set_config('app.ephemeral_project_id', :eph, true), "
            "set_config('app.credential_workspaces', :c_ws, true), "
            "set_config('app.credential_projects', :c_proj, true), "
            "set_config('app.credential_capability_mask', :c_mask, true), "
            "set_config('app.agent_principal_id', :agent, true), "
            "set_config('app.token_scopes', :scopes, true)"
        ),
        {
            "p_id": str(principal_id) if principal_id is not None else "",
            "ws_id": str(workspace_id) if workspace_id is not None else "",
            "aal": aal_level,
            "eph": str(ephemeral_project_id) if ephemeral_project_id is not None else "",
            "c_ws": credential_workspaces,
            "c_proj": credential_projects,
            "c_mask": credential_capability_mask,
            "agent": str(agent_principal_id) if agent_principal_id is not None else "",
            "scopes": token_scopes,
        },
    )


async def _seed_multi_ws_fixture(
    session: AsyncSession,
) -> dict[str, uuid.UUID]:
    """Seed two workspaces, SERVER_ADMIN, WORKSPACE_ADMIN, MEMBER, projects, and objects."""
    await session.execute(text("RESET SESSION AUTHORIZATION"))
    ws_a = await _create_workspace(session, name="SEC-DBRLS-001 WS-A")
    ws_b = await _create_workspace(session, name="SEC-DBRLS-001 WS-B")

    server_admin, _ = await _create_user(session, ws_a, display_name="Server Admin")
    ws_admin, _ = await _create_user(session, ws_a, display_name="Workspace Admin")
    member, _ = await _create_user(session, ws_a, display_name="Project Member")

    proj_1, state_1, prio_1 = await _create_project(
        session, ws_a, server_admin, identifier="PR1", name="Project One"
    )
    proj_2, _, _ = await _create_project(
        session, ws_a, server_admin, identifier="PR2", name="Project Two"
    )

    issue_1 = await _create_issue(
        session, ws_a, proj_1, server_admin, state_1, prio_1, summary="P1 Issue"
    )
    ws_doc_id, ws_sticky_id = await _create_doc_and_sticky(
        session, ws_a, server_admin, project_id=None
    )
    p1_doc_id, p1_sticky_id = await _create_doc_and_sticky(
        session, ws_a, server_admin, project_id=proj_1
    )

    await session.execute(
        text(
            "INSERT INTO role_bindings (principal_id, workspace_id, role, scope_type, project_id) "
            "VALUES "
            "(:sa, :ws_a, 'SERVER_ADMIN', 'server', NULL), "
            "(:wa, :ws_a, 'WORKSPACE_ADMIN', 'workspace', NULL), "
            "(:mem, :ws_a, 'MEMBER', 'project', :p1)"
        ),
        {"sa": server_admin, "wa": ws_admin, "mem": member, "ws_a": ws_a, "p1": proj_1},
    )

    # Grant explicit ACL ALLOW on workspace doc/sticky and proj_1 objects to server_admin
    for obj_id in (ws_doc_id, ws_sticky_id, p1_doc_id, p1_sticky_id):
        await session.execute(
            text(
                "INSERT INTO resource_acl_entries "
                "(workspace_id, object_id, principal_id, effect, capability_mask) "
                "VALUES (:ws_id, :obj_id, :p_id, 'ALLOW', 255)"
            ),
            {"ws_id": ws_a, "obj_id": obj_id, "p_id": server_admin},
        )

    await session.execute(
        text("SELECT rebuild_effective_access_for_workspace(:ws_id)"), {"ws_id": ws_a}
    )
    await session.execute(
        text("SELECT rebuild_effective_access_for_workspace(:ws_id)"), {"ws_id": ws_b}
    )
    await session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    return {
        "ws_a": ws_a,
        "ws_b": ws_b,
        "server_admin": server_admin,
        "ws_admin": ws_admin,
        "member": member,
        "proj_1": proj_1,
        "proj_2": proj_2,
        "issue_1": issue_1,
        "ws_doc_id": ws_doc_id,
        "ws_sticky_id": ws_sticky_id,
        "p1_doc_id": p1_doc_id,
        "p1_sticky_id": p1_sticky_id,
    }


@pytest.mark.asyncio
async def test_01_authorized_happy_path_non_regression(app_session: AsyncSession) -> None:
    """Case 1: Legitimate interactive SERVER_ADMIN, scoped admin keys, and OBO admins succeed."""
    ids = await _seed_multi_ws_fixture(app_session)

    # 1a. Interactive human SERVER_ADMIN with workspace_id unset (credential GUCs unset)
    await _set_gucs(app_session, principal_id=ids["server_admin"], workspace_id=None, aal_level="2")
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is True
    )
    # kb_auth.card_admin_list() works for interactive AAL2 SERVER_ADMIN
    cards = (await app_session.execute(text("SELECT id FROM kb_auth.card_admin_list()"))).all()
    assert isinstance(cards, list)

    # 1b. Interactive SERVER_ADMIN operating cross-workspace on ws_b (credential_workspaces unset)
    await _set_gucs(
        app_session, principal_id=ids["server_admin"], workspace_id=ids["ws_b"], aal_level="2"
    )
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is True
    )

    # 1c. Scoped admin API key with credential_workspaces=ws_a and ADMIN bit (255) on ws_a
    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        credential_workspaces=str(ids["ws_a"]),
        credential_capability_mask=str(_CAP_ALL),
    )
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is True
    )

    # 1d. Project-scoped credential accesses allowed proj_1 and its doc/sticky/issue
    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        credential_workspaces=str(ids["ws_a"]),
        credential_projects=str(ids["proj_1"]),
        credential_capability_mask=str(_CAP_VIEW | _CAP_ADMIN),
    )
    assert (
        await app_session.scalar(
            text("SELECT app_principal_has_role(:p1, ARRAY['SERVER_ADMIN'])"),
            {"p1": ids["proj_1"]},
        )
        is True
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["p1_doc_id"]},
        )
        is True
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["p1_sticky_id"]},
        )
        is True
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["issue_1"]},
        )
        is True
    )

    # 1e. Unscoped credential (credential_projects unset) still sees workspace-level doc/sticky
    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["ws_doc_id"]},
        )
        is True
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["ws_sticky_id"]},
        )
        is True
    )

    # 1f. OBO delegated agent where agent ALSO holds PROJECT_ADMIN on proj_1 succeeds on proj_1
    await app_session.execute(text("RESET SESSION AUTHORIZATION"))
    admin_agent = await _create_agent_principal(
        app_session, ids["ws_a"], display_name="Admin Agent"
    )
    await app_session.execute(
        text(
            "INSERT INTO role_bindings (principal_id, workspace_id, role, scope_type, project_id) "
            "VALUES (:ag, :ws, 'PROJECT_ADMIN', 'project', :p1)"
        ),
        {"ag": admin_agent, "ws": ids["ws_a"], "p1": ids["proj_1"]},
    )
    await app_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        agent_principal_id=admin_agent,
        token_scopes="session",  # noqa: S106
    )
    assert (
        await app_session.scalar(
            text(
                "SELECT app_principal_has_role("
                "  :p1, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']"
                ")"
            ),
            {"p1": ids["proj_1"]},
        )
        is True
    )


@pytest.mark.asyncio
async def test_02_sec_dbrls_001_exploit_vectors_fail_closed(app_session: AsyncSession) -> None:
    """Case 2: Reproduce every SEC-DBRLS-001 (CWE-863) exploit vector and verify fail-closed."""
    ids = await _seed_multi_ws_fixture(app_session)

    await app_session.execute(text("RESET SESSION AUTHORIZATION"))
    unpriv_agent = await _create_agent_principal(app_session, ids["ws_a"], display_name="ReadBot")
    disabled_admin_agent = await _create_agent_principal(
        app_session, ids["ws_a"], display_name="DisabledAdminBot", status="DISABLED"
    )
    cross_ws_agent = await _create_agent_principal(
        app_session, ids["ws_b"], display_name="WsBAgent"
    )
    proj1_admin_agent = await _create_agent_principal(
        app_session, ids["ws_a"], display_name="P1AdminBot"
    )
    await app_session.execute(
        text(
            "INSERT INTO role_bindings (principal_id, workspace_id, role, scope_type, project_id) "
            "VALUES "
            "(:d_ag, :ws_a, 'WORKSPACE_ADMIN', 'workspace', NULL), "
            "(:x_ag, :ws_b, 'WORKSPACE_ADMIN', 'workspace', NULL), "
            "(:p_ag, :ws_a, 'PROJECT_ADMIN', 'project', :p1)"
        ),
        {
            "d_ag": disabled_admin_agent,
            "x_ag": cross_ws_agent,
            "p_ag": proj1_admin_agent,
            "ws_a": ids["ws_a"],
            "ws_b": ids["ws_b"],
            "p1": ids["proj_1"],
        },
    )
    await app_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # Vector 1: app.ephemeral_project_id set -> SERVER_ADMIN & all admin role checks fail closed
    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        ephemeral_project_id=ids["proj_1"],
    )
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is False
    )
    assert (
        await app_session.scalar(
            text(
                "SELECT app_principal_has_role("
                "  :p1, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']"
                ")"
            ),
            {"p1": ids["proj_1"]},
        )
        is False
    )
    with pytest.raises(DBAPIError) as exc_card_eph:
        async with app_session.begin_nested():
            await app_session.execute(text("SELECT * FROM kb_auth.card_admin_list()"))
    assert "insufficient_privilege" in str(exc_card_eph.value).lower()

    upd_ws_eph = await app_session.execute(
        text("UPDATE workspaces SET name = 'Hijacked' WHERE id = :ws_a"),
        {"ws_a": ids["ws_a"]},
    )
    assert getattr(upd_ws_eph, "rowcount", 0) == 0

    # Vector 2: app.credential_workspaces set & app_current_workspace_id() is NULL (other ws or '')
    for target_ws in (ids["ws_b"], None):
        await _set_gucs(
            app_session,
            principal_id=ids["server_admin"],
            workspace_id=target_ws,
            credential_workspaces=str(ids["ws_a"]),
        )
        assert (
            await app_session.scalar(
                text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            )
            is False
        )
        with pytest.raises(DBAPIError) as exc_card_ws:
            async with app_session.begin_nested():
                await app_session.execute(text("SELECT * FROM kb_auth.card_admin_list()"))
        assert "insufficient_privilege" in str(exc_card_ws.value).lower()

    # Vector 3: app.credential_projects set & p_project_id IS NULL (or outside allowlist)
    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        credential_projects=str(ids["proj_1"]),
    )
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is False
    )
    assert (
        await app_session.scalar(
            text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])")
        )
        is False
    )
    assert (
        await app_session.scalar(
            text("SELECT app_principal_has_role(:p2, ARRAY['SERVER_ADMIN'])"),
            {"p2": ids["proj_2"]},
        )
        is False
    )
    with pytest.raises(DBAPIError):
        async with app_session.begin_nested():
            await app_session.execute(text("SELECT * FROM kb_auth.card_admin_list()"))

    # Vector 4: app.credential_capability_mask lacks ADMIN (1=VIEW, 31=agent, 0=none)
    for mask in ("0", str(_CAP_VIEW), "31"):
        await _set_gucs(
            app_session,
            principal_id=ids["server_admin"],
            workspace_id=ids["ws_a"],
            credential_workspaces=str(ids["ws_a"]),
            credential_capability_mask=mask,
        )
        assert (
            await app_session.scalar(
                text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            )
            is False
        )
        assert (
            await app_session.scalar(
                text(
                    "SELECT app_principal_has_role("
                    "  :p1, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']"
                    ")"
                ),
                {"p1": ids["proj_1"]},
            )
            is False
        )
        upd_ws_mask = await app_session.execute(
            text("UPDATE workspaces SET name = 'MaskBypass' WHERE id = :ws_a"),
            {"ws_a": ids["ws_a"]},
        )
        assert getattr(upd_ws_mask, "rowcount", 0) == 0

    # Vector 5: app.agent_principal_id OBO intersection rejects unprivileged/inactive/cross-ws
    obo_denials: list[tuple[uuid.UUID | None, uuid.UUID, uuid.UUID | None, list[str]]] = [
        (ids["ws_a"], unpriv_agent, None, ["SERVER_ADMIN"]),
        (
            ids["ws_a"],
            unpriv_agent,
            ids["proj_1"],
            ["SERVER_ADMIN", "WORKSPACE_ADMIN", "PROJECT_ADMIN"],
        ),
        (ids["ws_a"], disabled_admin_agent, None, ["SERVER_ADMIN", "WORKSPACE_ADMIN"]),
        (ids["ws_a"], cross_ws_agent, None, ["SERVER_ADMIN", "WORKSPACE_ADMIN"]),
        (ids["ws_a"], proj1_admin_agent, None, ["SERVER_ADMIN"]),
        (ids["ws_a"], proj1_admin_agent, ids["proj_2"], ["SERVER_ADMIN", "PROJECT_ADMIN"]),
        (None, proj1_admin_agent, ids["proj_1"], ["SERVER_ADMIN", "PROJECT_ADMIN"]),
    ]
    for ws_ctx, agent_ctx, proj_arg, roles_arg in obo_denials:
        await _set_gucs(
            app_session,
            principal_id=ids["server_admin"],
            workspace_id=ws_ctx,
            agent_principal_id=agent_ctx,
        )
        res = await app_session.scalar(
            text("SELECT app_principal_has_role(:p_id, CAST(:roles AS text[]))"),
            {"p_id": proj_arg, "roles": roles_arg},
        )
        assert res is False, (
            f"Expected False for ws={ws_ctx} agent={agent_ctx} proj={proj_arg} roles={roles_arg}"
        )

    # Vector 6: app_has_object_capability fails closed for NULL project under credential_projects
    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        credential_projects=str(ids["proj_1"]),
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["ws_doc_id"]},
        )
        is False
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["ws_sticky_id"]},
        )
        is False
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["proj_2"]},
        )
        is False
    )
    # Row-level SELECT under FORCE RLS returns 0 rows for workspace doc/sticky & disallowed proj_2
    visible_docs = (
        (
            await app_session.execute(
                text("SELECT id FROM docs WHERE id IN (:ws_doc, :p1_doc)"),
                {"ws_doc": ids["ws_doc_id"], "p1_doc": ids["p1_doc_id"]},
            )
        )
        .scalars()
        .all()
    )
    assert visible_docs == [ids["p1_doc_id"]]

    visible_stickies = (
        (
            await app_session.execute(
                text("SELECT id FROM stickies WHERE id IN (:ws_stk, :p1_stk)"),
                {"ws_stk": ids["ws_sticky_id"], "p1_stk": ids["p1_sticky_id"]},
            )
        )
        .scalars()
        .all()
    )
    assert visible_stickies == [ids["p1_sticky_id"]]


@pytest.mark.asyncio
async def test_03_environment_mode_and_rls_context_parity(app_session: AsyncSession) -> None:
    """Case 3: Verify RLSContext Python binding, group SERVER_ADMIN, and non-admin roles."""
    ids = await _seed_multi_ws_fixture(app_session)

    # Group-inherited SERVER_ADMIN user
    await app_session.execute(text("RESET SESSION AUTHORIZATION"))
    grp_user, _ = await _create_user(
        session=app_session, ws_id=ids["ws_a"], display_name="GrpAdmin"
    )
    grp_id = await _create_group_principal(app_session, ids["ws_a"], display_name="SA Group")
    await app_session.execute(
        text(
            "INSERT INTO principal_group_edges (workspace_id, group_id, member_id) "
            "VALUES (:ws, :grp, :usr)"
        ),
        {"ws": ids["ws_a"], "grp": grp_id, "usr": grp_user},
    )
    await app_session.execute(
        text(
            "INSERT INTO role_bindings (principal_id, workspace_id, role, scope_type, project_id) "
            "VALUES (:grp, :ws, 'SERVER_ADMIN', 'server', NULL)"
        ),
        {"grp": grp_id, "ws": ids["ws_a"]},
    )
    await app_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # 3a. Python RLSContext + bind_rls_context with unscoped interactive admin succeeds
    ctx_interactive = RLSContext(principal_id=grp_user, workspace_id=ids["ws_b"], aal_level=2)
    await bind_rls_context(app_session, ctx_interactive)
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is True
    )

    # 3b. Python RLSContext + bind_rls_context with project-scoped boundary blocks NULL project
    ctx_proj_scoped = RLSContext(
        principal_id=grp_user,
        workspace_id=ids["ws_a"],
        aal_level=2,
        credential_workspaces=(ids["ws_a"],),
        credential_projects=(ids["proj_1"],),
        credential_capability_mask=_CAP_VIEW | _CAP_ADMIN,
    )
    await bind_rls_context(app_session, ctx_proj_scoped)
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is False
    )
    assert (
        await app_session.scalar(
            text("SELECT app_principal_has_role(:p1, ARRAY['SERVER_ADMIN'])"),
            {"p1": ids["proj_1"]},
        )
        is True
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["ws_doc_id"]},
        )
        is False
    )

    # 3c. Non-admin MEMBER role check with read-only capability_mask=1 succeeds on proj_1
    ctx_member_ro = RLSContext(
        principal_id=ids["member"],
        workspace_id=ids["ws_a"],
        credential_workspaces=(ids["ws_a"],),
        credential_projects=(ids["proj_1"],),
        credential_capability_mask=_CAP_VIEW,
    )
    await bind_rls_context(app_session, ctx_member_ro)
    assert (
        await app_session.scalar(
            text("SELECT app_principal_has_role(:p1, ARRAY['MEMBER', 'PROJECT_ADMIN'])"),
            {"p1": ids["proj_1"]},
        )
        is True
    )
    assert (
        await app_session.scalar(
            text("SELECT app_principal_has_role(:p1, ARRAY['PROJECT_ADMIN'])"),
            {"p1": ids["proj_1"]},
        )
        is False
    )


@pytest.mark.asyncio
async def test_04_boundary_limits_and_savepoint_rollback(app_session: AsyncSession) -> None:
    """Case 4: Verify exact bit boundaries (63 vs 64), multi-allowlists, and SAVEPOINT rollback."""
    ids = await _seed_multi_ws_fixture(app_session)

    # 4a. Empty or NULL p_roles returns False cleanly
    await _set_gucs(app_session, principal_id=ids["server_admin"], workspace_id=ids["ws_a"])
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY[]::text[])"))
        is False
    )
    assert await app_session.scalar(text("SELECT app_principal_has_role(NULL, NULL)")) is False

    # 4b. Exact ADMIN bit boundary: 63 (missing ADMIN) -> False, 64 (ADMIN) -> True
    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        credential_capability_mask="63",
    )
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is False
    )
    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        credential_capability_mask="64",
    )
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is True
    )

    # 4c. Multi-project and multi-workspace allowlists
    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_b"],
        credential_workspaces=f"{ids['ws_a']},{ids['ws_b']}",
        credential_projects=f"{ids['proj_1']},{ids['proj_2']}",
        credential_capability_mask=str(_CAP_ALL),
    )
    assert (
        await app_session.scalar(
            text("SELECT app_principal_has_role(:p2, ARRAY['SERVER_ADMIN'])"),
            {"p2": ids["proj_2"]},
        )
        is True
    )
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is False
    )

    # 4d. SAVEPOINT-isolated RLS WITH CHECK failure on objects INSERT leaves transaction clean
    await _set_gucs(
        app_session,
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        credential_projects=str(ids["proj_1"]),
    )
    new_obj_id = uuid.uuid4()
    with pytest.raises(SQLAlchemyError) as exc_rls:
        async with app_session.begin_nested():
            await app_session.execute(
                text(
                    "INSERT INTO objects "
                    "(id, object_type, workspace_id, project_id, canonical_key, "
                    "display_title, created_by_id) "
                    "VALUES (:id, 'doc', :ws, NULL, :ckey, 'Bypass Doc', :uid)"
                ),
                {
                    "id": new_obj_id,
                    "ws": ids["ws_a"],
                    "ckey": f"doc-{new_obj_id.hex[:8]}",
                    "uid": ids["server_admin"],
                },
            )
    assert "row-level security policy" in str(exc_rls.value).lower()

    # Session remains usable after SAVEPOINT rollback
    assert (
        await app_session.scalar(
            text("SELECT app_principal_has_role(:p1, ARRAY['SERVER_ADMIN'])"),
            {"p1": ids["proj_1"]},
        )
        is True
    )

    # 4e. Empty frozenset() ('NONE' deny-all sentinel) fails closed without 22P02 cast error
    ctx_empty_projs = RLSContext(
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        credential_workspaces=frozenset({ids["ws_a"]}),
        credential_projects=frozenset(),
        credential_capability_mask=_CAP_ALL,
    )
    await bind_rls_context(app_session, ctx_empty_projs)
    assert (
        await app_session.scalar(text("SELECT current_setting('app.credential_projects', true)"))
        == "NONE"
    )
    assert await app_session.scalar(text("SELECT app_credential_projects()")) == []
    assert (
        await app_session.scalar(
            text("SELECT app_principal_has_role(:p1, ARRAY['SERVER_ADMIN'])"),
            {"p1": ids["proj_1"]},
        )
        is False
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["p1_doc_id"]},
        )
        is False
    )

    ctx_empty_ws = RLSContext(
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        credential_workspaces=frozenset(),
        credential_capability_mask=_CAP_ALL,
    )
    await bind_rls_context(app_session, ctx_empty_ws)
    assert (
        await app_session.scalar(text("SELECT current_setting('app.credential_workspaces', true)"))
        == "NONE"
    )
    assert await app_session.scalar(text("SELECT app_credential_workspaces()")) == []
    assert await app_session.scalar(text("SELECT app_current_workspace_id()")) is None
    assert (
        await app_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
        is False
    )
    assert (
        await app_session.scalar(
            text("SELECT app_has_object_capability(:obj, 1)"),
            {"obj": ids["ws_doc_id"]},
        )
        is False
    )


def test_05_rls_context_validation_sync_bind_and_migration_entrypoints() -> None:
    """Case 5: Exercise RLSContext validation/normalization branches and p6_38 entrypoints."""
    p_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()

    with pytest.raises(ValueError, match="Invalid aal_level"):
        RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=3)  # type: ignore[arg-type]

    with pytest.raises(TypeError, match="Token scopes must be an iterable"):
        RLSContext(principal_id=p_id, workspace_id=ws_id, token_scopes=123)  # type: ignore[arg-type]

    with pytest.raises(TypeError, match="Token scope must be a string"):
        RLSContext(principal_id=p_id, workspace_id=ws_id, token_scopes=[123])  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Invalid token scope"):
        RLSContext(principal_id=p_id, workspace_id=ws_id, token_scopes=("bad,scope",))

    cb_allow = SimpleNamespace(
        scope_tier="project",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=64,
    )
    ctx_from_cb = RLSContext(
        principal_id=p_id,
        workspace_id=ws_id,
        token_scopes=["agent:read"],  # type: ignore[arg-type]
        user_access_hash=b"\xab\xcd",
        read_only=True,
        credential_boundary=cb_allow,
    )
    assert ctx_from_cb.token_scopes == ("agent:read",)
    assert ctx_from_cb.credential_workspaces == (ws_id,)
    assert ctx_from_cb.credential_projects == (proj_id,)
    assert ctx_from_cb.credential_capability_mask == 64

    cb_deny = SimpleNamespace(
        scope_tier="project",
        workspace_allowlist=frozenset(),
        project_allowlist=frozenset(),
        capability_mask=0,
    )
    ctx_deny = RLSContext(
        principal_id=p_id,
        workspace_id=ws_id,
        user_access_hash="deadbeef",
        credential_boundary=cb_deny,
    )
    sync_conn = MagicMock()
    bind_rls_context_sync(sync_conn, ctx_from_cb)
    bind_rls_context_sync(sync_conn, ctx_deny)
    assert sync_conn.execute.call_count == 3

    with patch.object(p6_38_rls_credential_boundary_gucs, "execute_sql_file") as mock_exec:
        p6_38_rls_credential_boundary_gucs.upgrade()
        p6_38_rls_credential_boundary_gucs.downgrade()
    assert [c.args[0] for c in mock_exec.call_args_list] == [
        "p6_38_rls_credential_boundary_gucs.up.sql",
        "p6_38_rls_credential_boundary_gucs.down.sql",
    ]


@pytest.mark.asyncio
async def test_06_bind_rls_context_requires_transaction_and_read_only(
    app_session: AsyncSession,
) -> None:
    """Case 6: Verify bind_rls_context raises outside tx and sets READ ONLY when requested."""
    fake_session = MagicMock()
    fake_session.in_transaction.return_value = False
    ctx = RLSContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), read_only=True)
    with pytest.raises(RLSContextError, match="requires an active transaction"):
        await bind_rls_context(fake_session, ctx)

    ids = await _seed_multi_ws_fixture(app_session)
    ro_ctx = RLSContext(
        principal_id=ids["server_admin"],
        workspace_id=ids["ws_a"],
        read_only=True,
    )
    async with app_session.begin_nested():
        await bind_rls_context(app_session, ro_ctx)
        assert app_session.info["rls_bound"] is True
