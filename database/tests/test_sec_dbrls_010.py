# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-790 (SEC-DBRLS-010, CWE-863).

Covers all 4 mandatory test categories at the database, trigger, and RLS layers:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (UPDATE OLD+NEW escalation, kanban_test removal, ERA enum)
3. Environment & Mode Compatibility Parity (AFTER UPDATE sync, credential_projects)
4. Resource, Concurrency & Boundary Limits (NULL/empty, clamp, SET LOCAL ROLE, SAVEPOINT)
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from database.rls.context import RLSContext, bind_rls_context
from database.tests.test_p1_14_rls_policies import (
    _create_project,
    _create_user,
    _create_workspace,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def _seed_rbac_env(session: AsyncSession, tag: str) -> dict[str, Any]:
    """Seed one workspace with SERVER_ADMIN, WORKSPACE_ADMIN, PROJECT_ADMIN, MEMBER, VIEWER."""
    await session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_migrator"))
    ws_id = await _create_workspace(session, f"dbrls010-{tag}-{uuid.uuid4().hex[:6]}")
    await session.execute(text("SELECT seed_workspace_rbac_roles(:ws)"), {"ws": ws_id})

    _, srv_admin = await _create_user(session, ws_id, f"srv-{tag}")
    _, ws_admin = await _create_user(session, ws_id, f"wsa-{tag}")
    _, proj_admin = await _create_user(session, ws_id, f"pad-{tag}")
    _, member = await _create_user(session, ws_id, f"mem-{tag}")
    _, viewer = await _create_user(session, ws_id, f"viw-{tag}")
    _, outsider = await _create_user(session, ws_id, f"out-{tag}")
    _, promotee = await _create_user(session, ws_id, f"prm-{tag}")

    role_rows = (
        await session.execute(
            text("SELECT slug, id FROM rbac_roles WHERE workspace_id = :ws"),
            {"ws": ws_id},
        )
    ).all()
    roles: dict[str, uuid.UUID] = {str(row[0]): row[1] for row in role_rows}

    proj_a_ident = f"A{uuid.uuid4().hex[:4].upper()}"
    proj_a, st_a, prio_a = await _create_project(session, ws_id, proj_admin, proj_a_ident)
    proj_b_ident = f"B{uuid.uuid4().hex[:4].upper()}"
    proj_b, _, _ = await _create_project(session, ws_id, srv_admin, proj_b_ident)

    # Seed initial role_bindings + principal_role_labels under kanban_migrator authority
    for pid, slug, proj in [
        (srv_admin, "system-admin", None),
        (ws_admin, "workspace-admin", None),
        (proj_admin, "project-admin", proj_a),
        (member, "users", proj_a),
        (viewer, "viewer", proj_a),
    ]:
        await session.execute(
            text(
                "INSERT INTO principal_role_labels "
                "(workspace_id, principal_id, role_id, project_id) "
                "VALUES (:ws, :pid, :rid, :proj)"
            ),
            {"ws": ws_id, "pid": pid, "rid": roles[slug], "proj": proj},
        )

    seq = await session.scalar(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_a})
    issue_id = uuid.uuid4()
    await session.execute(
        text(
            "SELECT register_object("
            "  'issue'::object_kind, :ws, :proj, :ckey, 'KAN-790 Test Issue', :uid, :id"
            ")"
        ),
        {
            "ws": ws_id,
            "proj": proj_a,
            "ckey": f"{proj_a_ident}-{seq}",
            "uid": proj_admin,
            "id": issue_id,
        },
    )
    await session.execute(
        text(
            "INSERT INTO issues ("
            "  id, workspace_id, project_id, sequence_id, summary, "
            "  description_markdown, state_id, priority_id, created_by_id, "
            "  original_created_by_id, board_rank"
            ") VALUES ("
            "  :id, :ws, :proj, :seq, 'Test Issue', 'Body', :st, :pr, :uid, :uid, '0|hzzzzz:'"
            ")"
        ),
        {
            "id": issue_id,
            "ws": ws_id,
            "proj": proj_a,
            "seq": seq,
            "st": st_a,
            "pr": prio_a,
            "uid": proj_admin,
        },
    )
    await session.execute(text("SELECT rebuild_effective_access_for_workspace(:ws)"), {"ws": ws_id})
    await session.execute(text("RESET SESSION AUTHORIZATION"))

    return {
        "ws_id": ws_id,
        "srv_admin": srv_admin,
        "ws_admin": ws_admin,
        "proj_admin": proj_admin,
        "member": member,
        "viewer": viewer,
        "outsider": outsider,
        "promotee": promotee,
        "proj_a": proj_a,
        "proj_b": proj_b,
        "issue_id": issue_id,
        "roles": roles,
    }


async def _bind_app(session: AsyncSession, ctx: RLSContext) -> None:
    """Drop to non-superuser kanban_app and bind transaction-local RLS GUCs."""
    await session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await bind_rls_context(session, ctx)


@pytest.mark.asyncio
async def test_cat1_positive_authorized_rbac_era_and_report_lease_flows(
    db_session: AsyncSession,
) -> None:
    """Category 1 (Positive): authorized RBAC edits, ERA helpers, report templates, leases."""
    env = await _seed_rbac_env(db_session, "cat1")
    ws_id = env["ws_id"]
    roles = env["roles"]

    # 1. SERVER_ADMIN can bind and update system-admin labels and workspace:* role perms
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["srv_admin"]))
    await db_session.execute(
        text(
            "INSERT INTO principal_role_labels "
            "(workspace_id, principal_id, role_id, project_id) "
            "VALUES (:ws, :pid, :rid, NULL)"
        ),
        {"ws": ws_id, "pid": env["promotee"], "rid": roles["viewer"]},
    )
    await db_session.execute(
        text(
            "UPDATE principal_role_labels SET role_id = :new_rid "
            "WHERE workspace_id = :ws AND principal_id = :pid"
        ),
        {"new_rid": roles["system-admin"], "ws": ws_id, "pid": env["promotee"]},
    )
    is_srv = await db_session.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM role_bindings "
            "WHERE workspace_id = :ws AND principal_id = :pid AND role = 'SERVER_ADMIN')"
        ),
        {"ws": ws_id, "pid": env["promotee"]},
    )
    assert is_srv is True

    # 2. WORKSPACE_ADMIN (unscoped) can insert/update/delete workspace report_templates
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["ws_admin"]))
    tpl_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO report_templates "
            "(id, workspace_id, project_id, slug, name, template_markdown) "
            "VALUES (:id, :ws, NULL, 'ws-tpl', 'Workspace Report', '# Report')"
        ),
        {"id": tpl_id, "ws": ws_id},
    )
    await db_session.execute(
        text("UPDATE report_templates SET name = 'Updated WS Report' WHERE id = :id"),
        {"id": tpl_id},
    )
    await db_session.execute(text("DELETE FROM report_templates WHERE id = :id"), {"id": tpl_id})

    # 3. MEMBER with VIEW on proj_a can query assignee suggestions & filter RPC
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["member"]))
    sug_rows = (
        await db_session.execute(
            text("SELECT id, handle, type FROM list_project_assignee_suggestions(:proj, NULL, 25)"),
            {"proj": env["proj_a"]},
        )
    ).all()
    sug_ids = {r.id for r in sug_rows}
    assert env["member"] in sug_ids
    assert env["viewer"] in sug_ids
    assert env["outsider"] not in sug_ids

    filtered = set(
        (
            await db_session.scalars(
                text("SELECT * FROM filter_principals_with_object_view(:obj, :pids, FALSE)"),
                {
                    "obj": env["proj_a"],
                    "pids": [env["member"], env["viewer"], env["outsider"]],
                },
            )
        ).all()
    )
    assert filtered == {env["member"], env["viewer"]}

    # Member's direct SELECT on effective_resource_access returns strictly own principal rows
    own_era_principals = set(
        (
            await db_session.scalars(
                text(
                    "SELECT DISTINCT principal_id FROM effective_resource_access "
                    "WHERE workspace_id = :ws"
                ),
                {"ws": ws_id},
            )
        ).all()
    )
    assert own_era_principals == {env["member"]}


@pytest.mark.asyncio
async def test_cat2_exploit_triggers_update_bypass_kanban_test_and_era_enum(
    db_session: AsyncSession,
) -> None:
    """Category 2 (Exploit): block UPDATE OLD+NEW, kanban_test role, and ERA enumeration."""
    env = await _seed_rbac_env(db_session, "cat2")
    ws_id = env["ws_id"]
    roles = env["roles"]

    # Exploit 2a: kanban_test role (not kanban_migrator or postgres) cannot bypass triggers
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    cur_user = await db_session.scalar(text("SELECT current_user"))
    assert cur_user == "kanban_test"
    await bind_rls_context(db_session, RLSContext(workspace_id=ws_id, principal_id=env["member"]))
    checks: list[tuple[str, dict[str, Any], str]] = [
        (
            (
                "INSERT INTO rbac_roles (id, workspace_id, slug, name, color_hex, is_system) "
                "VALUES (:id, :ws, 'hack', 'Hack', '#112233', FALSE)"
            ),
            {"id": uuid.uuid4(), "ws": ws_id},
            "rbac_roles_governance_trg",
        ),
        (
            (
                "INSERT INTO rbac_role_permissions "
                "(workspace_id, role_id, permission_key, effect) "
                "VALUES (:ws, :rid, 'issue:view', 'ALLOW')"
            ),
            {"ws": ws_id, "rid": roles["users"]},
            "rbac_role_permissions_governance_trg",
        ),
        (
            (
                "INSERT INTO principal_role_labels "
                "(workspace_id, principal_id, role_id, project_id) "
                "VALUES (:ws, :pid, :rid, :proj)"
            ),
            {"ws": ws_id, "pid": env["outsider"], "rid": roles["viewer"], "proj": env["proj_a"]},
            "principal_role_labels_governance_trg",
        ),
    ]
    for stmt, params, label in checks:
        await db_session.execute(text("SAVEPOINT sp_kanban_test"))
        with pytest.raises(DBAPIError) as exc_info:
            await db_session.execute(text(stmt), params)
        assert getattr(exc_info.value.orig, "pgcode", None) == "42501", label
        await db_session.execute(text("ROLLBACK TO SAVEPOINT sp_kanban_test"))

    # Exploit 2b: WORKSPACE_ADMIN cannot UPDATE a system-admin principal_role_label row
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["ws_admin"]))
    await db_session.execute(text("SAVEPOINT sp_downgrade_sa"))
    with pytest.raises(DBAPIError) as exc_info:
        await db_session.execute(
            text(
                "UPDATE principal_role_labels SET role_id = :viewer_rid "
                "WHERE workspace_id = :ws AND principal_id = :srv AND role_id = :sa_rid"
            ),
            {
                "viewer_rid": roles["viewer"],
                "ws": ws_id,
                "srv": env["srv_admin"],
                "sa_rid": roles["system-admin"],
            },
        )
    assert getattr(exc_info.value.orig, "pgcode", None) == "42501"
    assert "ROLE_ESCALATION_DENIED" in str(exc_info.value)
    await db_session.execute(text("ROLLBACK TO SAVEPOINT sp_downgrade_sa"))

    # Exploit 2c: WORKSPACE_ADMIN cannot escalate existing project label to system-admin
    await db_session.execute(text("SAVEPOINT sp_escalate_sa"))
    with pytest.raises(DBAPIError) as exc_info:
        await db_session.execute(
            text(
                "UPDATE principal_role_labels SET role_id = :sa_rid, project_id = NULL "
                "WHERE workspace_id = :ws AND principal_id = :pid"
            ),
            {"sa_rid": roles["system-admin"], "ws": ws_id, "pid": env["viewer"]},
        )
    assert getattr(exc_info.value.orig, "pgcode", None) == "42501"
    await db_session.execute(text("ROLLBACK TO SAVEPOINT sp_escalate_sa"))

    # Exploit 2d: PROJECT_ADMIN cannot modify OLD or NEW workspace-wide rbac_role_permissions
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_migrator"))
    ws_perm_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO rbac_role_permissions "
            "(id, workspace_id, role_id, project_id, permission_key, effect) "
            "VALUES (:id, :ws, :rid, NULL, 'issue:link', 'ALLOW')"
        ),
        {"id": ws_perm_id, "ws": ws_id, "rid": roles["viewer"]},
    )
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["proj_admin"]))
    await db_session.execute(text("SAVEPOINT sp_perm_old"))
    with pytest.raises(DBAPIError) as exc_info:
        await db_session.execute(
            text("UPDATE rbac_role_permissions SET project_id = :proj WHERE id = :id"),
            {"proj": env["proj_a"], "id": ws_perm_id},
        )
    assert getattr(exc_info.value.orig, "pgcode", None) == "42501"
    await db_session.execute(text("ROLLBACK TO SAVEPOINT sp_perm_old"))

    # Exploit 2e: WORKSPACE_ADMIN cannot UPDATE rbac_roles to system-admin / SERVER_ADMIN
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["ws_admin"]))
    custom_rid = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO rbac_roles (id, workspace_id, slug, name, color_hex, is_system) "
            "VALUES (:id, :ws, 'custom-ok', 'Custom OK', '#445566', FALSE)"
        ),
        {"id": custom_rid, "ws": ws_id},
    )
    await db_session.execute(text("SAVEPOINT sp_role_upg"))
    with pytest.raises(DBAPIError) as exc_info:
        await db_session.execute(
            text("UPDATE rbac_roles SET system_role = 'SERVER_ADMIN' WHERE id = :id"),
            {"id": custom_rid},
        )
    assert getattr(exc_info.value.orig, "pgcode", None) == "42501"
    await db_session.execute(text("ROLLBACK TO SAVEPOINT sp_role_upg"))

    # Exploit 2f: Non-admin VIEWER without VIEW on proj_b gets empty results from all 3 ERA RPCs
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["viewer"]))
    assert (
        await db_session.scalars(
            text("SELECT * FROM filter_principals_with_object_view(:obj, :pids, FALSE)"),
            {"obj": env["proj_b"], "pids": [env["srv_admin"], env["ws_admin"]]},
        )
    ).all() == []
    assert (
        await db_session.execute(
            text("SELECT id FROM list_project_assignee_suggestions(:proj, NULL, 25)"),
            {"proj": env["proj_b"]},
        )
    ).all() == []
    assert (
        await db_session.scalars(
            text("SELECT * FROM authorize_realtime_event_recipients(:obj, :ws, :pids)"),
            {"obj": env["proj_b"], "ws": ws_id, "pids": [env["srv_admin"], env["ws_admin"]]},
        )
    ).all() == []

    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["outsider"]))
    assert (
        await db_session.scalars(
            text("SELECT * FROM filter_principals_with_object_view(:obj, :pids, TRUE)"),
            {"obj": env["proj_a"], "pids": [env["member"], env["viewer"], env["ws_admin"]]},
        )
    ).all() == []


@pytest.mark.asyncio
async def test_cat3_mode_parity_after_update_sync_cred_projects_and_server_admin(
    db_session: AsyncSession,
) -> None:
    """Category 3 (Mode Parity): AFTER UPDATE sync, credential_projects, SERVER_ADMIN."""
    env = await _seed_rbac_env(db_session, "cat3")
    ws_id = env["ws_id"]
    roles = env["roles"]

    # 1. AFTER UPDATE on principal_role_labels synchronizes role_bindings and ERA immediately
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["srv_admin"]))
    await db_session.execute(
        text(
            "UPDATE principal_role_labels SET role_id = :new_rid, project_id = NULL "
            "WHERE workspace_id = :ws AND principal_id = :pid AND role_id = :old_rid"
        ),
        {
            "new_rid": roles["workspace-admin"],
            "ws": ws_id,
            "pid": env["viewer"],
            "old_rid": roles["viewer"],
        },
    )
    new_rb = (
        await db_session.scalars(
            text(
                "SELECT role::text FROM role_bindings "
                "WHERE workspace_id = :ws AND principal_id = :pid"
            ),
            {"ws": ws_id, "pid": env["viewer"]},
        )
    ).all()
    assert new_rb == ["WORKSPACE_ADMIN"]
    proj_b_mask = await db_session.scalar(
        text(
            "SELECT allow_mask FROM effective_resource_access "
            "WHERE workspace_id = :ws AND principal_id = :pid AND object_id = :obj"
        ),
        {"ws": ws_id, "pid": env["viewer"], "obj": env["proj_b"]},
    )
    assert proj_b_mask is not None
    assert (proj_b_mask & 1) == 1

    # 2. issue_leases_delete_rls: project-scoped cred rejected; unscoped admin deletes
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_migrator"))
    lease_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO issue_leases "
            "(id, workspace_id, issue_id, principal_id, fencing_token, expires_at) "
            "VALUES (:id, :ws, :iss, :pid, 1, clock_timestamp() + interval '5 minutes')"
        ),
        {"id": lease_id, "ws": ws_id, "iss": env["issue_id"], "pid": env["member"]},
    )
    await _bind_app(
        db_session,
        RLSContext(
            workspace_id=ws_id,
            principal_id=env["ws_admin"],
            credential_projects=(env["proj_b"],),
        ),
    )
    blocked_del = await db_session.scalar(
        text("DELETE FROM issue_leases WHERE id = :id RETURNING id"),
        {"id": lease_id},
    )
    assert blocked_del is None
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["ws_admin"]))
    deleted = await db_session.scalar(
        text("DELETE FROM issue_leases WHERE id = :id RETURNING id"),
        {"id": lease_id},
    )
    assert deleted == lease_id

    # 3. SERVER_ADMIN from another workspace can view report_templates under select policy
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_migrator"))
    other_ws = await _create_workspace(db_session, f"dbrls010-other-{uuid.uuid4().hex[:6]}")
    _, other_srv = await _create_user(db_session, other_ws, "other-srv")
    await db_session.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws, :pid, 'SERVER_ADMIN', 'server', NULL)"
        ),
        {"ws": other_ws, "pid": other_srv},
    )
    tpl_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO report_templates "
            "(id, workspace_id, project_id, slug, name, template_markdown) "
            "VALUES (:id, :ws, NULL, 'srv-vis', 'Server Visible', '# Hi')"
        ),
        {"id": tpl_id, "ws": ws_id},
    )
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=other_srv))
    seen_tpl = await db_session.scalar(
        text("SELECT id FROM report_templates WHERE id = :id"),
        {"id": tpl_id},
    )
    assert seen_tpl == tpl_id


@pytest.mark.asyncio
async def test_cat4_boundaries_nulls_clamping_agent_and_savepoint_isolation(
    db_session: AsyncSession,
) -> None:
    """Category 4 (Boundary): NULL/empty inputs, clamp, SET LOCAL ROLE, SAVEPOINT."""
    env = await _seed_rbac_env(db_session, "cat4")
    ws_id = env["ws_id"]
    roles = env["roles"]

    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["member"]))
    assert (
        await db_session.scalars(
            text("SELECT * FROM filter_principals_with_object_view(:obj, ARRAY[]::uuid[], FALSE)"),
            {"obj": env["proj_a"]},
        )
    ).all() == []
    assert (
        await db_session.scalars(
            text("SELECT * FROM authorize_realtime_event_recipients(:obj, :ws, NULL)"),
            {"obj": env["proj_a"], "ws": ws_id},
        )
    ).all() == []

    rows_min = (
        await db_session.execute(
            text("SELECT id FROM list_project_assignee_suggestions(:proj, 'nonexistent_xyz', 0)"),
            {"proj": env["proj_a"]},
        )
    ).all()
    assert rows_min == []
    rows_max = (
        await db_session.execute(
            text("SELECT id FROM list_project_assignee_suggestions(:proj, NULL, 99999)"),
            {"proj": env["proj_a"]},
        )
    ).all()
    assert 1 <= len(rows_max) <= 50

    # Even under SET LOCAL ROLE kanban_app (session_user remains kanban_test), viewer stays blocked
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    await bind_rls_context(db_session, RLSContext(workspace_id=ws_id, principal_id=env["viewer"]))
    assert (
        await db_session.scalars(
            text("SELECT * FROM filter_principals_with_object_view(:obj, :pids, FALSE)"),
            {"obj": env["proj_b"], "pids": [env["srv_admin"]]},
        )
    ).all() == []
    await db_session.execute(text("RESET ROLE"))

    # authorize_realtime_event_recipients fails closed if credential_capability_mask lacks VIEW
    await _bind_app(
        db_session,
        RLSContext(workspace_id=ws_id, principal_id=env["srv_admin"], credential_capability_mask=0),
    )
    assert (
        await db_session.scalars(
            text("SELECT * FROM authorize_realtime_event_recipients(:obj, :ws, :pids)"),
            {"obj": env["proj_a"], "ws": ws_id, "pids": [env["member"]]},
        )
    ).all() == []

    # Fails closed if agent_principal_id lacks VIEW on target object
    await _bind_app(
        db_session,
        RLSContext(
            workspace_id=ws_id, principal_id=uuid.UUID(int=0), agent_principal_id=env["outsider"]
        ),
    )
    assert (
        await db_session.scalars(
            text("SELECT * FROM authorize_realtime_event_recipients(:obj, :ws, :pids)"),
            {"obj": env["proj_a"], "ws": ws_id, "pids": [env["member"]]},
        )
    ).all() == []

    # Hub (uuid(0)) succeeds when no blocking agent/cred mask restricts VIEW
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=uuid.UUID(int=0)))
    hub_ok = set(
        (
            await db_session.scalars(
                text("SELECT * FROM authorize_realtime_event_recipients(:obj, :ws, :pids)"),
                {"obj": env["proj_a"], "ws": ws_id, "pids": [env["member"], env["outsider"]]},
            )
        ).all()
    )
    assert hub_ok == {env["member"]}

    # SAVEPOINT rollback leaves prior label, role_bindings, and ERA untouched
    await _bind_app(db_session, RLSContext(workspace_id=ws_id, principal_id=env["srv_admin"]))
    await db_session.execute(text("SAVEPOINT sp_update_rollback"))
    await db_session.execute(
        text(
            "UPDATE principal_role_labels SET role_id = :new_rid, project_id = NULL "
            "WHERE workspace_id = :ws AND principal_id = :pid AND role_id = :old_rid"
        ),
        {
            "new_rid": roles["workspace-admin"],
            "ws": ws_id,
            "pid": env["member"],
            "old_rid": roles["users"],
        },
    )
    await db_session.execute(text("ROLLBACK TO SAVEPOINT sp_update_rollback"))
    rb_after = (
        await db_session.scalars(
            text(
                "SELECT role::text FROM role_bindings "
                "WHERE workspace_id = :ws AND principal_id = :pid"
            ),
            {"ws": ws_id, "pid": env["member"]},
        )
    ).all()
    assert rb_after == ["MEMBER"]
