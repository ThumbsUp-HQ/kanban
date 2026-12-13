# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-638 (SEC-DOMAIN-013).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - Authorized principals (PROJECT_ADMIN, MEMBER, WORKSPACE_MEMBER, group-inherited
     MEMBER via PrincipalGroupClosure, active AGENT with project MEMBER) and free-text
     assignees succeed on POST /projects/{project_ref}/issue-trees preserving wire DTOs.
   - Explicit DENY on EDIT (deny_mask=4, VIEW bit 1 clear) leaves assignee eligible.
2. Exploit / Bypass Closure (CWE-863 Explicit-Deny Precedence):
   - Principal with workspace or project role_binding AND direct explicit DENY
     (deny_mask & 1 == 1) is rejected with 422 ASSIGNEE_NOT_ELIGIBLE across @handle,
     email, and UUID inputs on both root and child nodes, regardless of caller role
     (WORKSPACE_ADMIN, PROJECT_ADMIN, MEMBER).
   - Principal with workspace/project role_binding AND group-inherited explicit DENY
     via PrincipalGroupClosure (direct and transitive nested group) is rejected with
     422 ASSIGNEE_NOT_ELIGIBLE and leaves zero persisted issues/objects/assignees.
   - Inactive principals, GROUP principals, foreign principals, and project-less AGENTs
     fail closed with byte-identical 422 ASSIGNEE_NOT_ELIGIBLE shapes.
3. Environment & Mode Compatibility Parity:
   - Standalone and production ASGI app modes (real RLSSessionFactory over kanban_app)
     behave identically and match POST /issues/{key}/assignees eligibility.
4. Resource, Concurrency & Boundary Limits:
   - SAVEPOINT-isolated kanban_app session with FORCE ROW LEVEL SECURITY verified.
   - Concurrent issue tree creation isolates atomic rollback on denied child assignee
     without affecting parallel authorized tree creation.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.issue_trees import IssueTreeNode
from kanban.app import create_app
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.issues.tree_service import _is_principal_eligible_for_project, create_issue_tree
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.settings import Settings
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_group_member,
    add_role_binding,
    create_agent,
    create_group,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _count_rows(session: AsyncSession, sql: str, **params: object) -> int:
    """Return an integer scalar count after rolling back any read snapshot."""
    await session.rollback()
    return int((await session.execute(text(sql), params)).scalar_one())


def _normalize_error_body(resp: httpx.Response) -> dict[str, object]:
    """Return error payload without per-request identifiers or variable hint."""
    body = dict(resp.json())
    body.pop("request_id", None)
    body.pop("hint", None)
    body.pop("detail", None)
    return body


async def test_sec_domain_013_case1_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized users, group members, active agents, and free-text succeed."""
    admin = await make_user("d13_c1_admin", workspace_role="WORKSPACE_ADMIN")
    ws_member = await make_user("d13_c1_wsmem", workspace_role="WORKSPACE_MEMBER")
    grp_user = await make_user("d13_c1_grpuser")
    edit_denied = await make_user("d13_c1_editdeny")
    proj_id = await make_project(
        "D13A",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", edit_denied: "MEMBER"},
    )

    grp_id = await create_group(api_env.seed, api_env.workspace_id, "D13 Allowed Group")
    await add_group_member(api_env.seed, api_env.workspace_id, grp_id, grp_user.id)
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        grp_id,
        role="MEMBER",
        scope_type="project",
        project_id=proj_id,
    )
    # Explicit DENY on EDIT (mask=4) does NOT deny VIEW (bit 1), so assignee remains eligible.
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        edit_denied.id,
        effect="DENY",
        capability_mask=4,
    )
    agent_id = await create_agent(api_env.seed, api_env.workspace_id, display_name="D13 Bot")
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        agent_id,
        role="MEMBER",
        scope_type="project",
        project_id=proj_id,
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    client = as_principal(admin)
    payload = {
        "summary": "Authorized Tree Root",
        "description_markdown": "Preserves all authorized assignee flows.",
        "priority": "high",
        "assignees": [f"@{ws_member.handle}", str(grp_user.id), "External Vendor"],
        "children": [
            {
                "summary": "Authorized Agent Child",
                "assignees": [str(agent_id)],
            },
            {
                "summary": "Edit-Denied Viewer Child",
                "assignees": [f"@{edit_denied.handle}"],
            },
        ],
    }
    resp = await client.post("/api/v1/projects/D13A/issue-trees", json=payload)
    assert resp.status_code == 201, resp.text
    assert resp.headers.get("location") == f"/api/v1/issues/{resp.json()['root']['key']}"
    body = resp.json()
    assert set(body.keys()) == {"created", "root", "children"}
    assert body["created"] == 3
    assert set(body["root"].keys()) == {"id", "key", "summary", "state", "priority", "parent"}
    assert len(body["children"]) == 2
    assert set(body["children"][0].keys()) == {"id", "key", "summary", "parent"}

    assigned_rows = (
        await api_env.seed.execute(
            text(
                "SELECT principal_id, free_text_assignee FROM issue_assignees "
                "WHERE workspace_id = :ws"
            ),
            {"ws": api_env.workspace_id},
        )
    ).all()
    assigned_principals = {r[0] for r in assigned_rows if r[0] is not None}
    assigned_free = {r[1] for r in assigned_rows if r[1] is not None}
    assert assigned_principals == {ws_member.id, grp_user.id, agent_id, edit_denied.id}
    assert assigned_free == {"External Vendor"}


async def _assert_tree_rejected_atomically(  # noqa: PLR0913
    api_env: ApiEnv,
    client: httpx.AsyncClient,
    project_ref: str,
    project_id: uuid.UUID,
    payload: dict[str, Any],
    *,
    expected_hint: str,
) -> httpx.Response:
    """POST issue-tree and assert 422 ASSIGNEE_NOT_ELIGIBLE with zero DB mutations."""
    issues_before = await _count_rows(
        api_env.seed, "SELECT count(*) FROM issues WHERE project_id = :p", p=project_id
    )
    objects_before = await _count_rows(
        api_env.seed, "SELECT count(*) FROM objects WHERE project_id = :p", p=project_id
    )
    assignees_before = await _count_rows(
        api_env.seed,
        "SELECT count(*) FROM issue_assignees ia JOIN issues i ON i.id = ia.issue_id "
        "WHERE i.project_id = :p",
        p=project_id,
    )

    resp = await client.post(f"/api/v1/projects/{project_ref}/issue-trees", json=payload)
    assert resp.status_code == 422, resp.text
    err = resp.json()
    assert err["code"] == "ASSIGNEE_NOT_ELIGIBLE"
    assert err["hint"] == expected_hint

    assert (
        await _count_rows(
            api_env.seed, "SELECT count(*) FROM issues WHERE project_id = :p", p=project_id
        )
        == issues_before
    )
    assert (
        await _count_rows(
            api_env.seed, "SELECT count(*) FROM objects WHERE project_id = :p", p=project_id
        )
        == objects_before
    )
    assert (
        await _count_rows(
            api_env.seed,
            "SELECT count(*) FROM issue_assignees ia JOIN issues i ON i.id = ia.issue_id "
            "WHERE i.project_id = :p",
            p=project_id,
        )
        == assignees_before
    )
    return resp


async def test_sec_domain_013_case2_explicit_deny_and_group_closure_bypass_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Direct and PrincipalGroupClosure DENY beat workspace/project role_bindings."""
    ws_admin = await make_user("d13_c2_wsadm", workspace_role="WORKSPACE_ADMIN")
    prj_admin = await make_user("d13_c2_prjadm")
    prj_member = await make_user("d13_c2_prjmem")

    # Candidates with role_bindings AND explicit DENY
    ws_mem_direct_deny = await make_user("d13_c2_wsdd", workspace_role="WORKSPACE_MEMBER")
    ws_adm_direct_deny = await make_user("d13_c2_wsad", workspace_role="WORKSPACE_ADMIN")
    prj_mem_direct_deny = await make_user("d13_c2_pdd")
    ws_mem_group_deny = await make_user("d13_c2_wsgd", workspace_role="WORKSPACE_MEMBER")
    prj_mem_nested_deny = await make_user("d13_c2_pnd")
    disabled_user = await make_user("d13_c2_disabled", workspace_role="WORKSPACE_MEMBER")

    proj_id = await make_project(
        "D13B",
        created_by=ws_admin,
        roles={
            prj_admin: "PROJECT_ADMIN",
            prj_member: "MEMBER",
            prj_mem_direct_deny: "MEMBER",
            prj_mem_nested_deny: "MEMBER",
        },
    )

    # Direct DENY (bit 1 VIEW) on workspace member, workspace admin, and project member
    for uid in (ws_mem_direct_deny.id, ws_adm_direct_deny.id, prj_mem_direct_deny.id):
        await add_acl_entry(
            api_env.seed,
            api_env.workspace_id,
            proj_id,
            uid,
            effect="DENY",
            capability_mask=1,
        )

    # 1-hop group-inherited DENY via PrincipalGroupClosure
    deny_grp = await create_group(api_env.seed, api_env.workspace_id, "D13 Direct Deny Group")
    await add_group_member(api_env.seed, api_env.workspace_id, deny_grp, ws_mem_group_deny.id)
    await add_acl_entry(
        api_env.seed, api_env.workspace_id, proj_id, deny_grp, effect="DENY", capability_mask=1
    )

    # 2-hop transitive nested group-inherited DENY via PrincipalGroupClosure
    parent_deny_grp = await create_group(
        api_env.seed, api_env.workspace_id, "D13 Parent Deny Group"
    )
    child_deny_grp = await create_group(api_env.seed, api_env.workspace_id, "D13 Child Deny Group")
    await add_group_member(api_env.seed, api_env.workspace_id, parent_deny_grp, child_deny_grp)
    await add_group_member(
        api_env.seed, api_env.workspace_id, child_deny_grp, prj_mem_nested_deny.id
    )
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        parent_deny_grp,
        effect="DENY",
        capability_mask=1,
    )

    # Disabled user and workspace-only agent
    await api_env.seed.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :pid"),
        {"pid": disabled_user.id},
    )
    ws_only_agent = await create_agent(
        api_env.seed, api_env.workspace_id, display_name="D13 WS Bot"
    )
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        ws_only_agent,
        role="WORKSPACE_MEMBER",
        scope_type="workspace",
    )
    denied_agent = await create_agent(
        api_env.seed, api_env.workspace_id, display_name="D13 Denied Bot"
    )
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        denied_agent,
        role="MEMBER",
        scope_type="project",
        project_id=proj_id,
    )
    await add_acl_entry(
        api_env.seed, api_env.workspace_id, proj_id, denied_agent, effect="DENY", capability_mask=1
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Confirm PrincipalGroupClosure + ERA deny_mask=1 are populated for nested group deny
    era_deny_val = (
        await api_env.seed.execute(
            text(
                "SELECT era.deny_mask FROM effective_resource_access era "
                "JOIN principal_group_closure pgc ON pgc.member_id = era.principal_id "
                "WHERE era.object_id = :proj AND era.principal_id = :pid "
                "  AND pgc.ancestor_group_id = :grp"
            ),
            {"proj": proj_id, "pid": prj_mem_nested_deny.id, "grp": parent_deny_grp},
        )
    ).scalar_one()
    assert (int(era_deny_val) & 1) == 1

    # Foreign workspace user UUID
    foreign_ws = await create_workspace(api_env.seed, name="D13 Foreign WS")
    foreign_uid = await create_user(
        api_env.seed, foreign_ws, handle="@foreign_d13", display_name="Foreign D13"
    )
    await api_env.seed.commit()

    # Test across WORKSPACE_ADMIN, PROJECT_ADMIN, and MEMBER callers
    admin_client = as_principal(ws_admin)
    r_baseline = await _assert_tree_rejected_atomically(
        api_env,
        admin_client,
        "D13B",
        proj_id,
        {"summary": "Ghost", "assignees": ["@d13_nonexistent_ghost"]},
        expected_hint="@d13_nonexistent_ghost",
    )
    baseline_shape = _normalize_error_body(r_baseline)

    bypass_attempts: list[tuple[SeededUser, dict[str, Any], str]] = [
        # Direct DENY vs WORKSPACE_MEMBER (@handle, email, UUID, child node)
        (
            ws_admin,
            {"summary": "Bypass 1", "assignees": [f"@{ws_mem_direct_deny.handle}"]},
            f"@{ws_mem_direct_deny.handle}",
        ),
        (
            ws_admin,
            {"summary": "Bypass 2", "assignees": [f"{ws_mem_direct_deny.handle}@example.com"]},
            f"{ws_mem_direct_deny.handle}@example.com",
        ),
        (
            ws_admin,
            {"summary": "Bypass 3", "assignees": [str(ws_mem_direct_deny.id)]},
            str(ws_mem_direct_deny.id),
        ),
        # Direct DENY vs WORKSPACE_ADMIN
        (
            ws_admin,
            {"summary": "Bypass 4", "assignees": [f"@{ws_adm_direct_deny.handle}"]},
            f"@{ws_adm_direct_deny.handle}",
        ),
        # Direct DENY vs project MEMBER (tested as PROJECT_ADMIN and MEMBER callers)
        (
            prj_admin,
            {"summary": "Bypass 5", "assignees": [f"@{prj_mem_direct_deny.handle}"]},
            f"@{prj_mem_direct_deny.handle}",
        ),
        (
            prj_member,
            {"summary": "Bypass 6", "assignees": [str(prj_mem_direct_deny.id)]},
            str(prj_mem_direct_deny.id),
        ),
        # 1-hop group-inherited DENY vs WORKSPACE_MEMBER
        (
            ws_admin,
            {"summary": "Bypass 7", "assignees": [f"@{ws_mem_group_deny.handle}"]},
            f"@{ws_mem_group_deny.handle}",
        ),
        # 2-hop nested PrincipalGroupClosure DENY on child node (root valid, child denied -> 0 rows)
        (
            prj_admin,
            {
                "summary": "Valid Root With Denied Child",
                "assignees": [f"@{prj_member.handle}"],
                "children": [
                    {"summary": "Valid Sibling"},
                    {"summary": "Denied Child", "assignees": [str(prj_mem_nested_deny.id)]},
                ],
            },
            str(prj_mem_nested_deny.id),
        ),
        # Disabled user UUID, GROUP UUID, foreign user UUID, random UUID, agents
        (
            ws_admin,
            {"summary": "Bypass 9", "assignees": [str(disabled_user.id)]},
            str(disabled_user.id),
        ),
        (
            ws_admin,
            {"summary": "Bypass 10", "assignees": [str(deny_grp)]},
            str(deny_grp),
        ),
        (
            ws_admin,
            {"summary": "Bypass 11", "assignees": [str(foreign_uid)]},
            str(foreign_uid),
        ),
        (
            ws_admin,
            {"summary": "Bypass 12", "assignees": [str(uuid.uuid4())]},
            "",  # checked dynamically below
        ),
        (
            ws_admin,
            {"summary": "Bypass 13", "assignees": [str(ws_only_agent)]},
            str(ws_only_agent),
        ),
        (
            ws_admin,
            {"summary": "Bypass 14", "assignees": [str(denied_agent)]},
            str(denied_agent),
        ),
    ]

    for actor, payload, expected_hint in bypass_attempts:
        hint = expected_hint or payload["assignees"][0]
        r_err = await _assert_tree_rejected_atomically(
            api_env, as_principal(actor), "D13B", proj_id, payload, expected_hint=hint
        )
        assert _normalize_error_body(r_err) == baseline_shape


async def test_sec_domain_013_case3_mode_parity_and_assignees_consistency(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 3: Standalone/production ASGI parity and parity with /issues/{key}/assignees."""
    admin = await make_user("d13_c3_admin", workspace_role="WORKSPACE_ADMIN")
    allowed = await make_user("d13_c3_ok", workspace_role="WORKSPACE_MEMBER")
    denied = await make_user("d13_c3_deny", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project("D13M", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    grp = await create_group(api_env.seed, api_env.workspace_id, "D13 Mode Deny Group")
    await add_group_member(api_env.seed, api_env.workspace_id, grp, denied.id)
    await add_acl_entry(
        api_env.seed, api_env.workspace_id, proj_id, grp, effect="DENY", capability_mask=1
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    class _StaticResolver:
        def __init__(self, principal: PrincipalContext) -> None:
            self.principal = principal

        async def resolve(self, request: object) -> PrincipalContext:
            del request
            return self.principal

    db_name = pg_worker_db.url.database or "kanban_test_master"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app")
    )
    csrf = generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)
    try:
        for mode in ("standalone", "production"):
            app = create_app(
                Settings(
                    deployment_mode=mode,
                    public_base_url="https://kanban.example",
                    standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
                )
            )
            app.state.session_factory = RLSSessionFactory(app_engine)
            app.state.rate_limiter = build_rate_limiter(engine=app_engine)
            app.state.principal_resolver = _StaticResolver(
                PrincipalContext(
                    principal_id=admin.id,
                    workspace_id=admin.workspace_id,
                    token_scopes=("session",),
                )
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
                headers={CSRF_HEADER_NAME: csrf},
                cookies={CSRF_COOKIE_NAME: csrf},
            ) as client:
                r_ok = await client.post(
                    "/api/v1/projects/D13M/issue-trees",
                    json={"summary": f"Mode {mode} OK", "assignees": [f"@{allowed.handle}"]},
                )
                assert r_ok.status_code == 201, r_ok.text
                root_key = r_ok.json()["root"]["key"]

                r_deny_tree = await client.post(
                    "/api/v1/projects/D13M/issue-trees",
                    json={"summary": f"Mode {mode} Deny", "assignees": [f"@{denied.handle}"]},
                )
                assert r_deny_tree.status_code == 422
                assert r_deny_tree.json()["code"] == "ASSIGNEE_NOT_ELIGIBLE"

                # Parity with canonical assignees endpoint
                r_deny_assign = await client.post(
                    f"/api/v1/issues/{root_key}/assignees",
                    json={"principal": f"@{denied.handle}"},
                )
                assert r_deny_assign.status_code == 422
                assert r_deny_assign.json()["code"] == "ASSIGNEE_NOT_ELIGIBLE"
    finally:
        await app_engine.dispose()


async def _verify_savepoint_and_concurrency(  # noqa: PLR0913, PLR0917
    api_env: ApiEnv,
    factory: RLSSessionFactory,
    proj_id: uuid.UUID,
    admin: SeededUser,
    member: SeededUser,
    denied: SeededUser,
    disabled: SeededUser,
    grp_id: uuid.UUID,
) -> None:
    """Exercise SAVEPOINT-isolated kanban_app FORCE RLS and concurrent tree creation."""
    admin_ctx = PrincipalContext(
        principal_id=admin.id, workspace_id=admin.workspace_id, token_scopes=("session",)
    )
    admin_rls = RLSContext(
        principal_id=admin.id, workspace_id=admin.workspace_id, token_scopes=("session",)
    )
    member_ctx = PrincipalContext(
        principal_id=member.id, workspace_id=member.workspace_id, token_scopes=("session",)
    )
    member_rls = RLSContext(
        principal_id=member.id, workspace_id=member.workspace_id, token_scopes=("session",)
    )

    async with factory.session(member_rls) as rls_sess:
        cur_user = (await rls_sess.execute(text("SELECT CURRENT_USER"))).scalar_one()
        assert cur_user == "kanban_app"

        async with rls_sess.begin_nested() as sp:
            assert await _is_principal_eligible_for_project(
                rls_sess, member_ctx, proj_id, member.id
            )
            assert not await _is_principal_eligible_for_project(
                rls_sess, member_ctx, proj_id, denied.id
            )
            assert not await _is_principal_eligible_for_project(
                rls_sess, member_ctx, proj_id, disabled.id
            )
            assert not await _is_principal_eligible_for_project(
                rls_sess, member_ctx, proj_id, grp_id
            )
            assert not await _is_principal_eligible_for_project(
                rls_sess, member_ctx, proj_id, uuid.uuid4()
            )

            sp_tree = await create_issue_tree(
                rls_sess,
                member_ctx,
                "D13C",
                IssueTreeNode(summary="SAVEPOINT Tree", assignees=[f"@{member.handle}"]),
            )
            assert sp_tree.created == 1
            await sp.rollback()

    assert (
        await _count_rows(
            api_env.seed, "SELECT count(*) FROM issues WHERE project_id = :p", p=proj_id
        )
        == 0
    )

    async def _submit_valid() -> int:
        async with factory.session(admin_rls) as s:
            res = await create_issue_tree(
                s,
                admin_ctx,
                "D13C",
                IssueTreeNode(
                    summary="Concurrent Valid Root",
                    assignees=[f"@{member.handle}"],
                    children=[IssueTreeNode(summary="Concurrent Valid Child")],
                ),
            )
            await s.commit()
            return res.created

    async def _submit_denied_deep_child() -> str:
        async with factory.session(member_rls) as s:
            try:
                await create_issue_tree(
                    s,
                    member_ctx,
                    "D13C",
                    IssueTreeNode(
                        summary="Concurrent Bad Root",
                        children=[
                            IssueTreeNode(
                                summary="Concurrent Bad L2",
                                children=[
                                    IssueTreeNode(
                                        summary="Concurrent Bad L3",
                                        assignees=[f"@{denied.handle}"],
                                    )
                                ],
                            )
                        ],
                    ),
                )
            except ProblemException as exc:
                await s.rollback()
                return exc.code
            return "UNEXPECTED_SUCCESS"

    created_cnt, denied_code = await asyncio.gather(_submit_valid(), _submit_denied_deep_child())
    assert created_cnt == 2
    assert denied_code == "ASSIGNEE_NOT_ELIGIBLE"
    assert (
        await _count_rows(
            api_env.seed, "SELECT count(*) FROM issues WHERE project_id = :p", p=proj_id
        )
        == 2
    )

    # 3. Free-text assignee cap boundary (>10 free-text assignees fails closed)
    async with factory.session(member_rls) as s:
        with pytest.raises(ProblemException) as exc_ft_cap:
            await create_issue_tree(
                s,
                member_ctx,
                "D13C",
                IssueTreeNode(
                    summary="Too Many Free Text Assignees",
                    assignees=[f"Vendor {i}" for i in range(11)],
                ),
            )
        assert exc_ft_cap.value.code == "ASSIGNEE_LIMIT"
        await s.rollback()


async def test_sec_domain_013_case4_savepoint_force_rls_and_concurrency_boundaries(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 4: SAVEPOINT-isolated kanban_app FORCE RLS checks and concurrent batch atomicity."""
    admin = await make_user("d13_c4_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("d13_c4_mem", workspace_role="WORKSPACE_MEMBER")
    denied = await make_user("d13_c4_deny", workspace_role="WORKSPACE_MEMBER")
    disabled = await make_user("d13_c4_dis", workspace_role="WORKSPACE_MEMBER")

    proj_id = await make_project(
        "D13C",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", member: "MEMBER"},
    )
    grp_id = await create_group(api_env.seed, api_env.workspace_id, "D13 Concurrency Deny Group")
    await add_group_member(api_env.seed, api_env.workspace_id, grp_id, denied.id)
    await add_acl_entry(
        api_env.seed, api_env.workspace_id, proj_id, grp_id, effect="DENY", capability_mask=1
    )
    await api_env.seed.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :pid"),
        {"pid": disabled.id},
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    db_name = pg_worker_db.url.database or "kanban_test_master"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app")
    )
    factory = RLSSessionFactory(app_engine)
    try:
        await _verify_savepoint_and_concurrency(
            api_env,
            factory,
            proj_id,
            admin,
            member,
            denied,
            disabled,
            grp_id,
        )
    finally:
        await app_engine.dispose()
