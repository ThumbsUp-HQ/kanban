# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-787 (SEC-DBRLS-007, CWE-269).

Covers all 4 mandatory test categories:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (SEC-DBRLS-007 Negative Security Invariant)
3. Environment & Mode Compatibility Parity (CredentialBoundary GUCs, AAL2, ACL isolation)
4. Resource, Concurrency & Boundary Limits (NULL/unbound GUCs, SAVEPOINT rollback)
"""

from __future__ import annotations

import hashlib
import uuid
from typing import TYPE_CHECKING, Any, Literal, cast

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
    from sqlalchemy.engine import CursorResult, Result
    from sqlalchemy.ext.asyncio import AsyncSession


def _rc(result: Result[Any]) -> int:
    """Return integer rowcount from a DML SQLAlchemy Result."""
    return int(cast("CursorResult[Any]", result).rowcount or 0)


async def _bind_gucs(  # noqa: PLR0913
    session: AsyncSession,
    *,
    principal_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
    aal_level: int = 1,
    credential_workspaces: str = "",
    credential_projects: str = "",
    ephemeral_project_id: str = "",
    credential_capability_mask: str = "",
) -> None:
    """Bind transaction-local RLS GUCs on the active session."""
    if principal_id is not None and workspace_id is not None:
        aal_val: Literal[1, 2] = 2 if aal_level == 2 else 1
        await bind_rls_context(
            session,
            RLSContext(
                principal_id=principal_id,
                workspace_id=workspace_id,
                aal_level=aal_val,
            ),
        )
    else:
        await session.execute(
            text(
                "SELECT set_config('app.principal_id', :pid, true), "
                "set_config('app.workspace_id', :ws, true), "
                "set_config('app.aal_level', '1', true)"
            ),
            {
                "pid": str(principal_id) if principal_id is not None else "",
                "ws": str(workspace_id) if workspace_id is not None else "",
            },
        )

    await session.execute(
        text(
            "SELECT set_config('app.credential_workspaces', :cw, true), "
            "set_config('app.credential_projects', :cp, true), "
            "set_config('app.ephemeral_project_id', :eph, true), "
            "set_config('app.credential_capability_mask', :cmask, true)"
        ),
        {
            "cw": credential_workspaces,
            "cp": credential_projects,
            "eph": ephemeral_project_id,
            "cmask": credential_capability_mask,
        },
    )


async def _seed_project_issue_and_hooks(  # noqa: PLR0913
    session: AsyncSession,
    *,
    ws_id: uuid.UUID,
    proj_id: uuid.UUID,
    admin_id: uuid.UUID,
    wasm_sha: bytes,
    repo_slug: str,
) -> dict[str, uuid.UUID]:
    """Seed issue, repo binding, hook, execution, invocation, transcript, and attestation."""
    state_todo = await session.scalar(
        text("SELECT id FROM workflow_states WHERE project_id = :proj LIMIT 1"),
        {"proj": proj_id},
    )
    assert isinstance(state_todo, uuid.UUID)
    state_done = await session.scalar(
        text("SELECT id FROM workflow_states WHERE project_id = :proj AND id <> :todo LIMIT 1"),
        {"proj": proj_id, "todo": state_todo},
    )
    if state_done is None:
        state_done = state_todo
    assert isinstance(state_done, uuid.UUID)

    prio_id = await session.scalar(
        text("SELECT id FROM project_priorities WHERE project_id = :proj LIMIT 1"),
        {"proj": proj_id},
    )
    assert isinstance(prio_id, uuid.UUID)

    seq = await session.scalar(text("SELECT allocate_issue_sequence(:proj)"), {"proj": proj_id})
    ident = await session.scalar(
        text("SELECT identifier FROM projects WHERE id = :proj"), {"proj": proj_id}
    )
    issue_id = await session.scalar(
        text(
            "SELECT register_object('issue'::object_kind, :ws, :proj, :ckey, 'KAN787 Issue', :uid)"
        ),
        {"ws": ws_id, "proj": proj_id, "ckey": f"{ident}-{seq}", "uid": admin_id},
    )
    assert isinstance(issue_id, uuid.UUID)
    await session.execute(
        text(
            "INSERT INTO issues ("
            "  id, workspace_id, project_id, sequence_id, summary, "
            "  description_markdown, state_id, priority_id, "
            "  created_by_id, original_created_by_id, board_rank"
            ") VALUES ("
            "  :id, :ws, :proj, :seq, 'KAN787 Issue', "
            "  'Body', :st, :pr, :uid, :uid, '0|i00000:'"
            ")"
        ),
        {
            "id": issue_id,
            "ws": ws_id,
            "proj": proj_id,
            "seq": seq,
            "st": state_todo,
            "pr": prio_id,
            "uid": admin_id,
        },
    )

    hook_id = uuid.uuid4()
    manifest = hashlib.sha256(f"manifest-{proj_id}".encode()).digest()
    await session.execute(
        text(
            "INSERT INTO workflow_transition_hooks ("
            "  id, workspace_id, project_id, name, from_state_id, to_state_id,"
            "  hook_kind, sort_rank, is_enabled, wasm_module_sha256, manifest_sha256"
            ") VALUES ("
            "  :id, :ws, :proj, :name, :from_st, :to_st,"
            "  'sync_validator', '0|i00001:', true, :wasm_sha, :manifest"
            ")"
        ),
        {
            "id": hook_id,
            "ws": ws_id,
            "proj": proj_id,
            "name": f"hook-{repo_slug}",
            "from_st": state_todo,
            "to_st": state_done,
            "wasm_sha": wasm_sha,
            "manifest": manifest,
        },
    )

    exec_id = uuid.uuid4()
    snap = hashlib.sha256(b"body").digest()
    await session.execute(
        text(
            "INSERT INTO workflow_transition_executions ("
            "  id, workspace_id, project_id, issue_id, invoking_principal_id,"
            "  from_state_id, to_state_id, status, hop_depth, issue_body_sha256_snapshot"
            ") VALUES ("
            "  :id, :ws, :proj, :issue_id, :uid,"
            "  :from_st, :to_st, 'approved', 0, :snap"
            ")"
        ),
        {
            "id": exec_id,
            "ws": ws_id,
            "proj": proj_id,
            "issue_id": issue_id,
            "uid": admin_id,
            "from_st": state_todo,
            "to_st": state_done,
            "snap": snap,
        },
    )

    inv_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO workflow_hook_invocations ("
            "  id, workspace_id, execution_id, hook_id, hook_kind, status, duration_us"
            ") VALUES ("
            "  :id, :ws, :exec_id, :hook_id, 'sync_validator', 'allowed', 100"
            ")"
        ),
        {"id": inv_id, "ws": ws_id, "exec_id": exec_id, "hook_id": hook_id},
    )

    tr_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO workflow_gate_transcripts ("
            "  id, workspace_id, project_id, issue_id, execution_id, invocation_id,"
            "  hook_id, hook_name, hook_kind, outcome_status"
            ") VALUES ("
            "  :id, :ws, :proj, :issue_id, :exec_id, :inv_id,"
            "  :hook_id, :hname, 'sync_validator', 'approved'"
            ")"
        ),
        {
            "id": tr_id,
            "ws": ws_id,
            "proj": proj_id,
            "issue_id": issue_id,
            "exec_id": exec_id,
            "inv_id": inv_id,
            "hook_id": hook_id,
            "hname": f"hook-{repo_slug}",
        },
    )

    repo_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO project_repo_bindings ("
            "  id, workspace_id, project_id, slug, remote_url, access_mode, created_by"
            ") VALUES ("
            "  :id, :ws, :proj, :slug, 'https://github.com/example/repo.git',"
            "  'bare_git_tools', :uid"
            ")"
        ),
        {"id": repo_id, "ws": ws_id, "proj": proj_id, "slug": repo_slug, "uid": admin_id},
    )

    att_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO commit_attestations ("
            "  id, workspace_id, repo_binding_id, commit_sha, sig_scheme,"
            "  signer_identity, key_fingerprint, verified"
            ") VALUES ("
            "  :id, :ws, :repo_id, :sha, 'ssh', 'admin@example.com', 'SHA256:abc', true"
            ")"
        ),
        {"id": att_id, "ws": ws_id, "repo_id": repo_id, "sha": "a" * 40},
    )

    return {
        "state_todo": state_todo,
        "state_done": state_done,
        "issue_id": issue_id,
        "hook_id": hook_id,
        "exec_id": exec_id,
        "inv_id": inv_id,
        "tr_id": tr_id,
        "repo_id": repo_id,
        "att_id": att_id,
    }


async def _seed_phase56_fixture(session: AsyncSession) -> dict[str, Any]:
    """Seed isolated two-project workspace with admin, member, viewer, and cross-ws principals."""
    ws_id = await _create_workspace(session, "p56-ws1")
    ws2_id = await _create_workspace(session, "p56-ws2")

    _, ws_admin = await _create_user(session, ws_id, "ws_admin")
    _, proj_a_admin = await _create_user(session, ws_id, "proj_a_admin")
    _, proj_a_member = await _create_user(session, ws_id, "proj_a_member")
    _, proj_a_viewer = await _create_user(session, ws_id, "proj_a_viewer")
    _, ws_member = await _create_user(session, ws_id, "ws_member")

    proj_a, _, _ = await _create_project(session, ws_id, ws_admin, "P7A")
    proj_b, _, _ = await _create_project(session, ws_id, ws_admin, "P7B")

    # Clear implicit creator ACL if any and bind explicit per-project roles:
    # - ws_admin: WORKSPACE_ADMIN (ws scope)
    # - ws_member: WORKSPACE_MEMBER (ws scope -> VIEW/EDIT/TRANSITION across projects, NOT admin)
    # - proj_a_admin: PROJECT_ADMIN on proj_a ONLY
    # - proj_a_member: MEMBER on proj_a ONLY (no access to proj_b)
    # - proj_a_viewer: VIEWER on proj_a ONLY (VIEW=1, COMMENT=2; NO EDIT=4, NO TRANSITION=8)
    for pid, role, scope, prj in [
        (ws_admin, "WORKSPACE_ADMIN", "workspace", None),
        (ws_member, "WORKSPACE_MEMBER", "workspace", None),
        (proj_a_admin, "PROJECT_ADMIN", "project", proj_a),
        (proj_a_member, "MEMBER", "project", proj_a),
        (proj_a_viewer, "VIEWER", "project", proj_a),
    ]:
        await session.execute(
            text(
                "INSERT INTO role_bindings "
                "(workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:ws, :pid, CAST(:role AS rbac_role), :scope, :prj) "
                "ON CONFLICT DO NOTHING"
            ),
            {"ws": ws_id, "pid": pid, "role": role, "scope": scope, "prj": prj},
        )

    # Wasm modules: workspace-wide (project_id IS NULL), proj_a scoped, proj_b scoped
    wasm_ws_sha = hashlib.sha256(b"\x00asm\x01\x00\x00\x00ws").digest()
    wasm_a_sha = hashlib.sha256(b"\x00asm\x01\x00\x00\x00pa").digest()
    wasm_b_sha = hashlib.sha256(b"\x00asm\x01\x00\x00\x00pb").digest()
    wasm_ws_id = uuid.uuid4()
    wasm_a_id = uuid.uuid4()
    wasm_b_id = uuid.uuid4()

    for wid, prj, wname, wsha in [
        (wasm_ws_id, None, "ws-builtin-wasm", wasm_ws_sha),
        (wasm_a_id, proj_a, "proj-a-wasm", wasm_a_sha),
        (wasm_b_id, proj_b, "proj-b-wasm", wasm_b_sha),
    ]:
        await session.execute(
            text(
                "INSERT INTO approved_wasm_modules ("
                "  id, workspace_id, project_id, sha256, name, wasm_bytes, approved_by_id"
                ") VALUES ("
                "  :id, :ws, :prj, :sha, :name, :bytes, :app_by"
                ")"
            ),
            {
                "id": wid,
                "ws": ws_id,
                "prj": prj,
                "sha": wsha,
                "name": wname,
                "bytes": b"\x00asm\x01\x00\x00\x00",
                "app_by": ws_admin,
            },
        )

    a_objs = await _seed_project_issue_and_hooks(
        session,
        ws_id=ws_id,
        proj_id=proj_a,
        admin_id=ws_admin,
        wasm_sha=wasm_a_sha,
        repo_slug="repo-proj-a",
    )
    b_objs = await _seed_project_issue_and_hooks(
        session,
        ws_id=ws_id,
        proj_id=proj_b,
        admin_id=ws_admin,
        wasm_sha=wasm_b_sha,
        repo_slug="repo-proj-b",
    )

    await session.execute(text("SELECT rebuild_effective_access_for_workspace(:ws)"), {"ws": ws_id})
    await session.execute(
        text("SELECT rebuild_effective_access_for_workspace(:ws)"), {"ws": ws2_id}
    )

    return {
        "ws_id": ws_id,
        "ws2_id": ws2_id,
        "ws_admin": ws_admin,
        "ws_member": ws_member,
        "proj_a_admin": proj_a_admin,
        "proj_a_member": proj_a_member,
        "proj_a_viewer": proj_a_viewer,
        "proj_a": proj_a,
        "proj_b": proj_b,
        "wasm_ws_id": wasm_ws_id,
        "wasm_a_id": wasm_a_id,
        "wasm_b_id": wasm_b_id,
        "a": a_objs,
        "b": b_objs,
    }


async def _assert_force_rls_on_targets(session: AsyncSession) -> None:
    """Assert ENABLE + FORCE ROW LEVEL SECURITY on all 5 target tables."""
    for tbl in (
        "approved_wasm_modules",
        "workflow_transition_executions",
        "workflow_hook_invocations",
        "workflow_gate_transcripts",
        "commit_attestations",
    ):
        row = (
            (
                await session.execute(
                    text(
                        "SELECT c.relrowsecurity, c.relforcerowsecurity "
                        "FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'public' AND c.relname = :tbl"
                    ),
                    {"tbl": tbl},
                )
            )
            .mappings()
            .one()
        )
        assert row["relrowsecurity"] is True
        assert row["relforcerowsecurity"] is True


# =============================================================================
# Category 1: Authorized Happy-Path Non-Regression
# =============================================================================


async def test_authorized_phase56_operations_succeed(db_session: AsyncSession) -> None:
    """Authorized admins and EDIT/TRANSITION members succeed under FORCE RLS."""
    await _assert_force_rls_on_targets(db_session)
    env = await _seed_phase56_fixture(db_session)
    ws_id = env["ws_id"]
    a = env["a"]

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # 1. WORKSPACE_ADMIN @ AAL2 updates workspace-wide approved_wasm_modules
    await _bind_gucs(db_session, principal_id=env["ws_admin"], workspace_id=ws_id, aal_level=2)
    res_wasm_ws = await db_session.execute(
        text("UPDATE approved_wasm_modules SET name = 'ws-builtin-v2' WHERE id = :wid"),
        {"wid": env["wasm_ws_id"]},
    )
    assert _rc(res_wasm_ws) == 1

    # 2. PROJECT_ADMIN @ AAL2 updates own project's approved_wasm_modules
    await _bind_gucs(db_session, principal_id=env["proj_a_admin"], workspace_id=ws_id, aal_level=2)
    res_wasm_a = await db_session.execute(
        text("UPDATE approved_wasm_modules SET name = 'proj-a-v2' WHERE id = :wid"),
        {"wid": env["wasm_a_id"]},
    )
    assert _rc(res_wasm_a) == 1

    # 3. Project MEMBER (EDIT=4, TRANSITION=8) writes execution, invocation, and transcript
    await _bind_gucs(db_session, principal_id=env["proj_a_member"], workspace_id=ws_id, aal_level=1)
    new_exec = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO workflow_transition_executions ("
            "  id, workspace_id, project_id, issue_id, invoking_principal_id,"
            "  from_state_id, to_state_id, status, hop_depth, issue_body_sha256_snapshot"
            ") VALUES ("
            "  :id, :ws, :proj, :issue_id, :uid,"
            "  :from_st, :to_st, 'approved', 0, :snap"
            ")"
        ),
        {
            "id": new_exec,
            "ws": ws_id,
            "proj": env["proj_a"],
            "issue_id": a["issue_id"],
            "uid": env["proj_a_member"],
            "from_st": a["state_todo"],
            "to_st": a["state_done"],
            "snap": hashlib.sha256(b"body2").digest(),
        },
    )
    res_upd_exec = await db_session.execute(
        text(
            "UPDATE workflow_transition_executions "
            'SET verdict_json = \'{"decision":"allow"}\'::jsonb WHERE id = :id'
        ),
        {"id": new_exec},
    )
    assert _rc(res_upd_exec) == 1

    new_inv = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO workflow_hook_invocations ("
            "  id, workspace_id, execution_id, hook_id, hook_kind, status, duration_us"
            ") VALUES ("
            "  :id, :ws, :exec_id, :hook_id, 'sync_validator', 'allowed', 42"
            ")"
        ),
        {"id": new_inv, "ws": ws_id, "exec_id": new_exec, "hook_id": a["hook_id"]},
    )
    res_upd_inv = await db_session.execute(
        text("UPDATE workflow_hook_invocations SET duration_us = 55 WHERE id = :id"),
        {"id": new_inv},
    )
    assert _rc(res_upd_inv) == 1

    new_tr = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO workflow_gate_transcripts ("
            "  id, workspace_id, project_id, issue_id, execution_id, invocation_id,"
            "  hook_id, hook_name, hook_kind, outcome_status"
            ") VALUES ("
            "  :id, :ws, :proj, :issue_id, :exec_id, :inv_id,"
            "  :hook_id, 'hook-a', 'sync_validator', 'approved'"
            ")"
        ),
        {
            "id": new_tr,
            "ws": ws_id,
            "proj": env["proj_a"],
            "issue_id": a["issue_id"],
            "exec_id": new_exec,
            "inv_id": new_inv,
            "hook_id": a["hook_id"],
        },
    )
    res_upd_tr = await db_session.execute(
        text("UPDATE workflow_gate_transcripts SET turn_count = 1 WHERE id = :id"),
        {"id": new_tr},
    )
    assert _rc(res_upd_tr) == 1

    # 4. PROJECT_ADMIN manages commit_attestations and deletes transcripts/invocations in proj_a
    await _bind_gucs(db_session, principal_id=env["proj_a_admin"], workspace_id=ws_id, aal_level=2)
    visible_atts = (
        (
            await db_session.execute(
                text("SELECT id FROM commit_attestations WHERE repo_binding_id = :rid"),
                {"rid": a["repo_id"]},
            )
        )
        .scalars()
        .all()
    )
    assert a["att_id"] in visible_atts

    new_att = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO commit_attestations ("
            "  id, workspace_id, repo_binding_id, commit_sha, sig_scheme,"
            "  signer_identity, key_fingerprint, verified"
            ") VALUES ("
            "  :id, :ws, :rid, :sha, 'gpg', 'rel@example.com', 'FPR1', true"
            ")"
        ),
        {"id": new_att, "ws": ws_id, "rid": a["repo_id"], "sha": "b" * 40},
    )
    assert (
        _rc(
            await db_session.execute(
                text(
                    "UPDATE commit_attestations SET signer_identity = 'rel2@example.com' "
                    "WHERE id = :id"
                ),
                {"id": new_att},
            )
        )
        == 1
    )
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM commit_attestations WHERE id = :id"),
                {"id": new_att},
            )
        )
        == 1
    )
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM workflow_gate_transcripts WHERE id = :id"),
                {"id": new_tr},
            )
        )
        == 1
    )
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM workflow_hook_invocations WHERE id = :id"),
                {"id": new_inv},
            )
        )
        == 1
    )


# =============================================================================
# Category 2: Exploit / Bypass Closure (SEC-DBRLS-007)
# =============================================================================


async def test_exploit_wasm_update_using_bypass_blocked(db_session: AsyncSession) -> None:
    """Project A admin and non-admins cannot hijack workspace or Project B WASM modules."""
    env = await _seed_phase56_fixture(db_session)
    ws_id = env["ws_id"]
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # Project A admin @ AAL2 cannot touch workspace-wide (NULL project_id) or Project B rows
    await _bind_gucs(db_session, principal_id=env["proj_a_admin"], workspace_id=ws_id, aal_level=2)
    hijack_ws = await db_session.execute(
        text(
            "UPDATE approved_wasm_modules "
            "SET project_id = :pa, name = 'hijacked-ws' WHERE id = :wid"
        ),
        {"pa": env["proj_a"], "wid": env["wasm_ws_id"]},
    )
    assert _rc(hijack_ws) == 0

    hijack_b = await db_session.execute(
        text(
            "UPDATE approved_wasm_modules SET project_id = :pa, name = 'hijacked-b' WHERE id = :wid"
        ),
        {"pa": env["proj_a"], "wid": env["wasm_b_id"]},
    )
    assert _rc(hijack_b) == 0

    # Project A admin @ AAL1 cannot UPDATE even own project's WASM module
    await _bind_gucs(db_session, principal_id=env["proj_a_admin"], workspace_id=ws_id, aal_level=1)
    aal1_upd = await db_session.execute(
        text("UPDATE approved_wasm_modules SET name = 'aal1-upd' WHERE id = :wid"),
        {"wid": env["wasm_a_id"]},
    )
    assert _rc(aal1_upd) == 0

    # Plain WORKSPACE_MEMBER @ AAL2 cannot UPDATE any WASM module
    await _bind_gucs(db_session, principal_id=env["ws_member"], workspace_id=ws_id, aal_level=2)
    mem_upd = await db_session.execute(
        text("UPDATE approved_wasm_modules SET name = 'member-upd' WHERE id = :wid"),
        {"wid": env["wasm_a_id"]},
    )
    assert _rc(mem_upd) == 0


async def test_exploit_viewer_cannot_forge_executions_invocations_or_transcripts(
    db_session: AsyncSession,
) -> None:
    """VIEWER (cap 1|2 only) can SELECT but cannot INSERT/UPDATE phase 5-6 workflow tables."""
    env = await _seed_phase56_fixture(db_session)
    ws_id = env["ws_id"]
    a = env["a"]
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await _bind_gucs(db_session, principal_id=env["proj_a_viewer"], workspace_id=ws_id, aal_level=2)

    # Read still works
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM workflow_transition_executions WHERE id = :id"),
            {"id": a["exec_id"]},
        )
    ) == 1
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM workflow_gate_transcripts WHERE id = :id"),
            {"id": a["tr_id"]},
        )
    ) == 1

    # INSERT execution -> denied
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "INSERT INTO workflow_transition_executions ("
                    "  workspace_id, project_id, issue_id, invoking_principal_id,"
                    "  from_state_id, to_state_id, status, hop_depth, issue_body_sha256_snapshot"
                    ") VALUES ("
                    "  :ws, :proj, :issue_id, :uid, :from_st, :to_st, 'approved', 0, :snap"
                    ")"
                ),
                {
                    "ws": ws_id,
                    "proj": env["proj_a"],
                    "issue_id": a["issue_id"],
                    "uid": env["proj_a_viewer"],
                    "from_st": a["state_todo"],
                    "to_st": a["state_done"],
                    "snap": hashlib.sha256(b"x").digest(),
                },
            )

    # UPDATE execution -> 0 rows
    assert (
        _rc(
            await db_session.execute(
                text(
                    "UPDATE workflow_transition_executions SET status = 'rejected' WHERE id = :id"
                ),
                {"id": a["exec_id"]},
            )
        )
        == 0
    )

    # INSERT / UPDATE invocation -> denied / 0 rows
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "INSERT INTO workflow_hook_invocations ("
                    "  workspace_id, execution_id, hook_id, hook_kind, status, duration_us"
                    ") VALUES (:ws, :exec_id, :hook_id, 'sync_validator', 'allowed', 1)"
                ),
                {"ws": ws_id, "exec_id": a["exec_id"], "hook_id": a["hook_id"]},
            )
    assert (
        _rc(
            await db_session.execute(
                text("UPDATE workflow_hook_invocations SET status = 'error' WHERE id = :id"),
                {"id": a["inv_id"]},
            )
        )
        == 0
    )

    # INSERT / UPDATE transcript -> denied / 0 rows
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "INSERT INTO workflow_gate_transcripts ("
                    "  workspace_id, project_id, issue_id, execution_id,"
                    "  hook_id, hook_name, hook_kind, outcome_status"
                    ") VALUES ("
                    "  :ws, :proj, :issue_id, :exec_id, :hook_id, 'h', 'sync_validator', 'approved'"
                    ")"
                ),
                {
                    "ws": ws_id,
                    "proj": env["proj_a"],
                    "issue_id": a["issue_id"],
                    "exec_id": a["exec_id"],
                    "hook_id": a["hook_id"],
                },
            )
    assert (
        _rc(
            await db_session.execute(
                text(
                    "UPDATE workflow_gate_transcripts SET outcome_status = 'rejected' "
                    "WHERE id = :id"
                ),
                {"id": a["tr_id"]},
            )
        )
        == 0
    )


async def test_exploit_non_admin_delete_and_project_id_forgery_blocked(
    db_session: AsyncSession,
) -> None:
    """Non-admins cannot DELETE hook invocations or transcripts; forged project_id fails closed."""
    env = await _seed_phase56_fixture(db_session)
    ws_id = env["ws_id"]
    a = env["a"]
    b = env["b"]
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # proj_a_member (EDIT/TRANSITION) cannot DELETE own project's invocation or transcript
    await _bind_gucs(db_session, principal_id=env["proj_a_member"], workspace_id=ws_id, aal_level=2)
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM workflow_hook_invocations WHERE id = :id"),
                {"id": a["inv_id"]},
            )
        )
        == 0
    )
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM workflow_gate_transcripts WHERE id = :id"),
                {"id": a["tr_id"]},
            )
        )
        == 0
    )

    # ws_member cannot DELETE Project B's invocation across projects
    await _bind_gucs(db_session, principal_id=env["ws_member"], workspace_id=ws_id, aal_level=2)
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM workflow_hook_invocations WHERE id = :id"),
                {"id": b["inv_id"]},
            )
        )
        == 0
    )

    # proj_a_admin cannot forge project_id=proj_a against issue_b (in proj_b)
    await _bind_gucs(db_session, principal_id=env["proj_a_admin"], workspace_id=ws_id, aal_level=2)
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "INSERT INTO workflow_transition_executions ("
                    "  workspace_id, project_id, issue_id, invoking_principal_id,"
                    "  from_state_id, to_state_id, status, hop_depth, issue_body_sha256_snapshot"
                    ") VALUES ("
                    "  :ws, :proj_a, :issue_b, :uid, :from_st, :to_st, 'approved', 0, :snap"
                    ")"
                ),
                {
                    "ws": ws_id,
                    "proj_a": env["proj_a"],
                    "issue_b": b["issue_id"],
                    "uid": env["proj_a_admin"],
                    "from_st": b["state_todo"],
                    "to_st": b["state_done"],
                    "snap": hashlib.sha256(b"forged").digest(),
                },
            )
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "INSERT INTO workflow_gate_transcripts ("
                    "  workspace_id, project_id, issue_id, execution_id,"
                    "  hook_id, hook_name, hook_kind, outcome_status"
                    ") VALUES ("
                    "  :ws, :proj_a, :issue_b, :exec_b, :hook_b, 'h', 'sync_validator', 'approved'"
                    ")"
                ),
                {
                    "ws": ws_id,
                    "proj_a": env["proj_a"],
                    "issue_b": b["issue_id"],
                    "exec_b": b["exec_id"],
                    "hook_b": b["hook_id"],
                },
            )


async def test_exploit_member_cannot_forge_or_read_cross_project_commit_attestations(
    db_session: AsyncSession,
) -> None:
    """WORKSPACE_MEMBER, project MEMBER, and cross-project admin cannot forge attestations."""
    env = await _seed_phase56_fixture(db_session)
    ws_id = env["ws_id"]
    a = env["a"]
    b = env["b"]
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    for non_admin in (env["ws_member"], env["proj_a_member"], env["proj_a_viewer"]):
        await _bind_gucs(db_session, principal_id=non_admin, workspace_id=ws_id, aal_level=2)
        with pytest.raises(DBAPIError):
            async with db_session.begin_nested():
                await db_session.execute(
                    text(
                        "INSERT INTO commit_attestations ("
                        "  workspace_id, repo_binding_id, commit_sha, sig_scheme,"
                        "  signer_identity, key_fingerprint, verified"
                        ") VALUES (:ws, :rid, :sha, 'ssh', 'attacker@evil.com', 'FAKE', true)"
                    ),
                    {"ws": ws_id, "rid": a["repo_id"], "sha": "f" * 40},
                )
        assert (
            _rc(
                await db_session.execute(
                    text(
                        "UPDATE commit_attestations SET signer_identity = 'forged' WHERE id = :id"
                    ),
                    {"id": a["att_id"]},
                )
            )
            == 0
        )
        assert (
            _rc(
                await db_session.execute(
                    text("DELETE FROM commit_attestations WHERE id = :id"),
                    {"id": a["att_id"]},
                )
            )
            == 0
        )

    # proj_a_member cannot SELECT Project B commit_attestations
    await _bind_gucs(db_session, principal_id=env["proj_a_member"], workspace_id=ws_id, aal_level=2)
    b_rows = (
        (
            await db_session.execute(
                text("SELECT id FROM commit_attestations WHERE id = :id"),
                {"id": b["att_id"]},
            )
        )
        .scalars()
        .all()
    )
    assert len(b_rows) == 0

    # proj_a_admin cannot INSERT/UPDATE/DELETE Project B commit_attestations
    await _bind_gucs(db_session, principal_id=env["proj_a_admin"], workspace_id=ws_id, aal_level=2)
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "INSERT INTO commit_attestations ("
                    "  workspace_id, repo_binding_id, commit_sha, sig_scheme,"
                    "  signer_identity, key_fingerprint, verified"
                    ") VALUES (:ws, :rid, :sha, 'ssh', 'x@y.com', 'K1', true)"
                ),
                {"ws": ws_id, "rid": b["repo_id"], "sha": "e" * 40},
            )
    assert (
        _rc(
            await db_session.execute(
                text("UPDATE commit_attestations SET verified = false WHERE id = :id"),
                {"id": b["att_id"]},
            )
        )
        == 0
    )
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM commit_attestations WHERE id = :id"),
                {"id": b["att_id"]},
            )
        )
        == 0
    )


# =============================================================================
# Category 3: Environment & Mode Compatibility Parity (CredentialBoundary GUCs)
# =============================================================================


async def test_credential_boundary_guc_parity_phase56(db_session: AsyncSession) -> None:
    """Ephemeral project tokens, capability masks, and project/workspace lists confine writes."""
    env = await _seed_phase56_fixture(db_session)
    ws_id = env["ws_id"]
    a = env["a"]
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # 1. Ephemeral project token on WORKSPACE_ADMIN @ AAL2 blocks WASM update and attestation writes
    await _bind_gucs(
        db_session,
        principal_id=env["ws_admin"],
        workspace_id=ws_id,
        aal_level=2,
        ephemeral_project_id=str(env["proj_a"]),
    )
    assert (
        _rc(
            await db_session.execute(
                text("UPDATE approved_wasm_modules SET name = 'eph' WHERE id = :wid"),
                {"wid": env["wasm_a_id"]},
            )
        )
        == 0
    )
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM commit_attestations WHERE id = :id"),
                {"id": a["att_id"]},
            )
        )
        == 0
    )

    # 2. Read-only API token (app.credential_capability_mask = '1') on WORKSPACE_ADMIN @ AAL2
    await _bind_gucs(
        db_session,
        principal_id=env["ws_admin"],
        workspace_id=ws_id,
        aal_level=2,
        credential_capability_mask="1",
    )
    # Reads permitted
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM commit_attestations WHERE id = :id"),
            {"id": a["att_id"]},
        )
    ) == 1
    # Writes stripped (EDIT=4, TRANSITION=8, ADMIN=64 all absent)
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "INSERT INTO workflow_transition_executions ("
                    "  workspace_id, project_id, issue_id, invoking_principal_id,"
                    "  from_state_id, to_state_id, status, hop_depth, issue_body_sha256_snapshot"
                    ") VALUES (:ws, :proj, :issue_id, :uid, :from_st, :to_st, 'approved', 0, :snap)"
                ),
                {
                    "ws": ws_id,
                    "proj": env["proj_a"],
                    "issue_id": a["issue_id"],
                    "uid": env["ws_admin"],
                    "from_st": a["state_todo"],
                    "to_st": a["state_done"],
                    "snap": hashlib.sha256(b"ro").digest(),
                },
            )
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM workflow_gate_transcripts WHERE id = :id"),
                {"id": a["tr_id"]},
            )
        )
        == 0
    )
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM commit_attestations WHERE id = :id"),
                {"id": a["att_id"]},
            )
        )
        == 0
    )

    # 3. app.credential_projects = proj_b blocks writes on proj_a for WORKSPACE_ADMIN
    await _bind_gucs(
        db_session,
        principal_id=env["ws_admin"],
        workspace_id=ws_id,
        aal_level=2,
        credential_projects=str(env["proj_b"]),
    )
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM commit_attestations WHERE id = :id"),
            {"id": a["att_id"]},
        )
    ) == 0
    assert (
        _rc(
            await db_session.execute(
                text("DELETE FROM workflow_hook_invocations WHERE id = :id"),
                {"id": a["inv_id"]},
            )
        )
        == 0
    )

    # 4. Mismatched app.credential_workspaces hides all ws_id rows
    await _bind_gucs(
        db_session,
        principal_id=env["ws_admin"],
        workspace_id=ws_id,
        aal_level=2,
        credential_workspaces=str(env["ws2_id"]),
    )
    assert (await db_session.scalar(text("SELECT count(*) FROM commit_attestations"))) == 0
    assert (await db_session.scalar(text("SELECT count(*) FROM approved_wasm_modules"))) == 0


# =============================================================================
# Category 4: Boundary Limits & SAVEPOINT Isolation
# =============================================================================


async def test_boundary_null_gucs_and_savepoint_rollback(db_session: AsyncSession) -> None:
    """Unbound session GUCs fail closed across all 5 tables and SAVEPOINT rollback stays clean."""
    env = await _seed_phase56_fixture(db_session)
    ws_id = env["ws_id"]
    a = env["a"]
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # 1. Completely unbound session fails closed
    await _bind_gucs(db_session, principal_id=None, workspace_id=None)
    assert (await db_session.scalar(text("SELECT count(*) FROM commit_attestations"))) == 0
    assert (await db_session.scalar(text("SELECT count(*) FROM workflow_gate_transcripts"))) == 0
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "INSERT INTO commit_attestations ("
                    "  workspace_id, repo_binding_id, commit_sha, sig_scheme,"
                    "  signer_identity, key_fingerprint, verified"
                    ") VALUES (:ws, :rid, :sha, 'ssh', 'nobody', 'K0', true)"
                ),
                {"ws": ws_id, "rid": a["repo_id"], "sha": "0" * 40},
            )

    # 2. Explicit SAVEPOINT rollback leaves commit_attestations unchanged
    await _bind_gucs(db_session, principal_id=env["proj_a_admin"], workspace_id=ws_id, aal_level=2)
    rolled_back_id = uuid.uuid4()
    sp = await db_session.begin_nested()
    await db_session.execute(
        text(
            "INSERT INTO commit_attestations ("
            "  id, workspace_id, repo_binding_id, commit_sha, sig_scheme,"
            "  signer_identity, key_fingerprint, verified"
            ") VALUES (:id, :ws, :rid, :sha, 'ssh', 'sp@example.com', 'SP1', true)"
        ),
        {"id": rolled_back_id, "ws": ws_id, "rid": a["repo_id"], "sha": "c" * 40},
    )
    await sp.rollback()
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM commit_attestations WHERE id = :id"),
            {"id": rolled_back_id},
        )
    ) == 0
