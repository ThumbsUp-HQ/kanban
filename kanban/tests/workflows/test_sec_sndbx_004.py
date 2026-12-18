# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0915
"""Security regression and boundary tests for SEC-SNDBX-004 / KAN-755.

Verifies closure of permanent project-wide MEMBER role_bindings and permanent
per-issue mask-15 resource_acl_entries grants via _ensure_agent_acl_and_role:
  1. Authorized Happy-Path Non-Regression (Positive):
     Approve, reject, fail_closed, sequential chain, and cancel gate transitions
     persist valid agent-authored comments while leaving zero role_bindings or
     permanent resource_acl_entries grants.
  2. Exploit / Bypass Closure (SEC-SNDBX-004 Negative Security Invariant):
     Under FORCE ROW LEVEL SECURITY (kanban_app), gate agent principal never
     acquires project-wide MEMBER role or unauthorized READ/WRITE access to any
     issue in the project during pending_async, after completion, after timeout/
     cancellation, or after hook deletion; pre-existing explicit READ ACL is
     preserved intact (never escalated or wiped).
  3. Environment & Mode Compatibility Parity:
     Non-admin MEMBER dispatch, sequential agent chaining, harness labels, and
     fail_open_warn policies execute with identical zero-grant invariants.
  4. Resource, Concurrency & Boundary Limits:
     Savepoint rollback on comment flush failure leaves zero orphan ACL rows and
     restores app.principal_id; GateCoordinator helper and edge paths covered cleanly.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from database.models.issues import Issue, IssueComment
from database.models.projects import ProjectLabel
from database.models.workflow import WorkflowHookInvocation, WorkflowTransitionExecution
from database.session import RLSContext
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.tests.workflows.test_async_gate import (
    _get_states,
    create_agent_definition,
    create_agent_hook,
)
from kanban.workflows.async_gate import (
    GateCoordinator,
    _bound_detail,
    _gate_result_from_row,
    _post_agent_gate_comment,
    _resolve_transcript_activity_stats,
    _split_failure_code,
    compute_harness_label,
    format_veto_comment,
)
from kanban.workflows.gate_types import GateDecision, LinkSpec

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from database.session import RLSSessionFactory
    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _count_agent_grants(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    agent_principal_id: uuid.UUID,
) -> tuple[int, int, int]:
    """Return (role_bindings_count, resource_acl_count, effective_access_count) for agent."""
    rb_count = (
        await session.execute(
            text(
                "SELECT count(*) FROM role_bindings "
                "WHERE workspace_id = :ws AND principal_id = :pid"
            ),
            {"ws": workspace_id, "pid": agent_principal_id},
        )
    ).scalar_one()
    acl_count = (
        await session.execute(
            text(
                "SELECT count(*) FROM resource_acl_entries "
                "WHERE workspace_id = :ws AND principal_id = :pid"
            ),
            {"ws": workspace_id, "pid": agent_principal_id},
        )
    ).scalar_one()
    era_count = (
        await session.execute(
            text(
                "SELECT count(*) FROM effective_resource_access "
                "WHERE workspace_id = :ws AND principal_id = :pid"
            ),
            {"ws": workspace_id, "pid": agent_principal_id},
        )
    ).scalar_one()
    return int(rb_count), int(acl_count), int(era_count)


async def _find_active_execution(
    session: AsyncSession, issue_id: uuid.UUID
) -> tuple[WorkflowTransitionExecution, WorkflowHookInvocation]:
    """Fetch latest execution and running invocation for issue_id."""
    ex = (
        await session.execute(
            select(WorkflowTransitionExecution)
            .where(WorkflowTransitionExecution.issue_id == issue_id)
            .order_by(WorkflowTransitionExecution.created_at.desc())
            .limit(1)
        )
    ).scalar_one()
    inv = (
        await session.execute(
            select(WorkflowHookInvocation)
            .where(WorkflowHookInvocation.execution_id == ex.id)
            .order_by(WorkflowHookInvocation.started_at.desc())
            .limit(1)
        )
    ).scalar_one()
    return ex, inv


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_case_1_positive_gate_comments_and_zero_persistent_grants(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Agent gate approve/reject/failure post authored comments with zero permanent grants."""
    admin = await make_user("sndbx4_pos_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SB4P", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    c_admin = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)
    in_prog_id = states["In Progress"]
    todo_id = states["Todo"]
    done_id = states["Done"]

    agent_def, agent_p = await create_agent_definition(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        slug="sb4-pos-bot",
        display_name="SB4 Positive Bot",
    )
    hook_todo = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        to_state_id=todo_id,
        from_state_id=None,
        name="sb4_todo_gate",
        allowed_mutable_fields=["priority"],
    )
    await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        to_state_id=done_id,
        from_state_id=None,
        name="sb4_done_gate",
    )

    # Seed label and two issues (iss_a and sibling iss_b)
    lbl = ProjectLabel(
        id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        name="verified-gate",
        color_hex="#10b981",
    )
    api_env.seed.add(lbl)
    await api_env.seed.commit()

    r_iss_a = await c_admin.post(
        "/api/v1/projects/SB4P/issues",
        json={"summary": "Target gated issue", "state_id": str(in_prog_id)},
    )
    assert r_iss_a.status_code == 201, r_iss_a.text
    iss_a_key = r_iss_a.json()["key"]
    iss_a_id = uuid.UUID(r_iss_a.json()["id"])

    r_iss_b = await c_admin.post(
        "/api/v1/projects/SB4P/issues",
        json={"summary": "Sibling peer issue", "state_id": str(in_prog_id)},
    )
    assert r_iss_b.status_code == 201, r_iss_b.text
    iss_b_key = r_iss_b.json()["key"]
    await api_env.seed.rollback()

    # 1a. Dispatch transition to Todo -> 202 pending_agent_gate
    r_disp = await c_admin.post(
        f"/api/v1/issues/{iss_a_key}/transitions",
        json={"to_state": "Todo"},
    )
    assert r_disp.status_code == 202, r_disp.text
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent_p.id) == (0, 0, 0)

    ex1, _inv1 = await _find_active_execution(api_env.seed, iss_a_id)

    # Record transcript so _resolve_transcript_activity_stats exercises non-empty branch
    await GateCoordinator.record_transcript(
        api_env.seed,
        ex1.id,
        hook_todo.id,
        {"tool_call_count": 4, "provider_kind": "openai", "outcome_status": "rejected"},
    )

    # 1b. Reject with grade -> veto comment authored by agent_p, zero grants remain
    ex_rej = await GateCoordinator.record_decision(
        api_env.seed,
        ex1.id,
        hook_todo.id,
        GateDecision(
            decision="reject",
            reason_markdown="Checks incomplete",
            grade="C",
            verdict_sha256=b"rej-1",
            latency_ms=42,
        ),
    )
    assert ex_rej.status == "rejected"
    await api_env.seed.commit()
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent_p.id) == (0, 0, 0)

    # 1c. Re-dispatch transition to Done and Approve -> approved comment authored by agent_p
    r_disp2 = await c_admin.post(
        f"/api/v1/issues/{iss_a_key}/transitions",
        json={"to_state": "Done"},
    )
    assert r_disp2.status_code == 202, r_disp2.text
    ex2, inv2 = await _find_active_execution(api_env.seed, iss_a_id)

    ex_app = await GateCoordinator.record_decision(
        api_env.seed,
        ex2.id,
        inv2.hook_id,
        GateDecision(
            decision="approve",
            reason_markdown="All checks green",
            grade="A",
            add_labels=("verified-gate",),
            add_links=(
                LinkSpec(link_type="RELATES_TO", target=iss_b_key),
                LinkSpec(link_type="RELATES_TO", target="INVALID"),
                LinkSpec(link_type="RELATES_TO", target="SB4P-notanint"),
            ),
            verdict_sha256=b"app-2",
            latency_ms=85,
        ),
    )
    assert ex_app.status == "approved"
    await api_env.seed.commit()
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent_p.id) == (0, 0, 0)

    # Idempotent replay vs mismatched out-of-order decision + missing transcript noop
    ex_dup = await GateCoordinator.record_decision(
        api_env.seed,
        ex2.id,
        inv2.hook_id,
        GateDecision(decision="approve", reason_markdown="dup", verdict_sha256=b"app-2"),
    )
    assert ex_dup.status == "approved"
    with pytest.raises(ProblemException) as exc_ooo:
        await GateCoordinator.record_decision(
            api_env.seed,
            ex2.id,
            inv2.hook_id,
            GateDecision(decision="approve", reason_markdown="ooo", verdict_sha256=b"wrong"),
        )
    assert exc_ooo.value.code == "GATE_DECISION_OUT_OF_ORDER"
    await GateCoordinator.record_transcript(api_env.seed, uuid.uuid4(), None, {})

    comments = (
        (
            await api_env.seed.execute(
                select(IssueComment)
                .where(IssueComment.issue_id == iss_a_id)
                .order_by(IssueComment.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    assert len(comments) == 2
    assert all(c.author_id == agent_p.id for c in comments)
    assert "Grade: C" in comments[0].body_markdown
    assert "## ✅🤖 Workflow Transition Gate Approved" in comments[1].body_markdown


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-SNDBX-004 Negative Invariant)
# ---------------------------------------------------------------------------


async def test_case_2_negative_zero_unrevoked_grants_and_real_rls_isolation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Gate agents never receive project MEMBER role_bindings or unrevoked issue ACLs."""
    admin = await make_user("sndbx4_neg_admin", workspace_role="WORKSPACE_ADMIN")
    proj_a = await make_project("SB4A", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    proj_b = await make_project("SB4B", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    c_admin = as_principal(admin)

    states_a = await _get_states(api_env.seed, proj_a)
    states_b = await _get_states(api_env.seed, proj_b)
    agent_def, agent_p = await create_agent_definition(
        api_env.seed,
        api_env.workspace_id,
        proj_a,
        slug="sb4-neg-bot",
        display_name="SB4 Negative Bot",
    )
    hook_a = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_a,
        agent_def.id,
        to_state_id=states_a["Done"],
        name="sb4_neg_gate",
    )

    r_target = await c_admin.post(
        "/api/v1/projects/SB4A/issues",
        json={"summary": "Gated target", "state_id": str(states_a["In Progress"])},
    )
    r_sibling = await c_admin.post(
        "/api/v1/projects/SB4A/issues",
        json={"summary": "Same-project secret sibling", "state_id": str(states_a["In Progress"])},
    )
    r_other_proj = await c_admin.post(
        "/api/v1/projects/SB4B/issues",
        json={"summary": "Cross-project issue", "state_id": str(states_b["In Progress"])},
    )
    assert r_target.status_code == 201
    assert r_sibling.status_code == 201
    assert r_other_proj.status_code == 201
    target_key = r_target.json()["key"]
    target_id = uuid.UUID(r_target.json()["id"])

    # 2a. Dispatch transition and verify zero grants during pending_async under REAL RLS
    r_disp = await c_admin.post(
        f"/api/v1/issues/{target_key}/transitions",
        json={"to_state": "Done"},
    )
    assert r_disp.status_code == 202
    await api_env.seed.commit()
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent_p.id) == (0, 0, 0)

    session_factory = cast(
        "RLSSessionFactory",
        cast("Any", api_env.client._transport).app.state.session_factory,  # noqa: SLF001
    )
    async with session_factory.session(
        RLSContext(
            principal_id=agent_p.id,
            workspace_id=api_env.workspace_id,
            token_scopes=("session",),
        )
    ) as agent_rls:
        visible_issues = (await agent_rls.execute(select(Issue.id))).scalars().all()
        has_member = (
            await agent_rls.execute(
                text("SELECT app_principal_has_role(:proj, ARRAY['MEMBER'])"),
                {"proj": proj_a},
            )
        ).scalar_one()
        assert visible_issues == []
        assert has_member is False

    # 2b. Verify real-RLS _post_agent_gate_comment under admin_ctx grants ONLY transient bit-3 and revokes atomically
    admin_rls_ctx = RLSContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    async with session_factory.session(admin_rls_ctx) as rls_sess:
        posted = await _post_agent_gate_comment(
            rls_sess,
            workspace_id=api_env.workspace_id,
            issue_id=target_id,
            author_id=agent_p.id,
            body_markdown="Real RLS ephemeral gate check",
            use_ephemeral_acl=True,
        )
        assert posted.author_id == agent_p.id
        # Immediately after helper returns (even pre-commit), zero ACL/ERA rows remain
        assert await _count_agent_grants(rls_sess, api_env.workspace_id, agent_p.id) == (0, 0, 0)
        # app.principal_id restored to admin.id
        cur_p = (
            await rls_sess.execute(text("SELECT current_setting('app.principal_id', true)"))
        ).scalar_one()
        assert cur_p == str(admin.id)
        await rls_sess.commit()

    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent_p.id) == (0, 0, 0)

    # 2c. Pre-existing explicit READ-only (mask 1) ACL preserved intact (temporarily OR'd to 3, restored to 1)
    await api_env.seed.execute(
        text(
            "INSERT INTO resource_acl_entries "
            "(id, workspace_id, object_id, principal_id, effect, capability_mask) "
            "VALUES (uuidv7(), :ws, :obj, :pid, 'ALLOW', 1)"
        ),
        {"ws": api_env.workspace_id, "obj": target_id, "pid": agent_p.id},
    )
    await api_env.seed.commit()

    async with session_factory.session(admin_rls_ctx) as rls_sess:
        await _post_agent_gate_comment(
            rls_sess,
            workspace_id=api_env.workspace_id,
            issue_id=target_id,
            author_id=agent_p.id,
            body_markdown="Preserve pre-existing READ mask",
            use_ephemeral_acl=True,
        )
        mask_after = (
            await rls_sess.execute(
                text(
                    "SELECT capability_mask FROM resource_acl_entries "
                    "WHERE workspace_id = :ws AND object_id = :obj AND principal_id = :pid"
                ),
                {"ws": api_env.workspace_id, "obj": target_id, "pid": agent_p.id},
            )
        ).scalar_one()
        assert int(mask_after) == 1
        await rls_sess.commit()

    # 2d. Pre-existing READ | COMMENT (mask 3) takes direct non-ephemeral path without modifying ACL
    await api_env.seed.execute(
        text(
            "UPDATE resource_acl_entries SET capability_mask = 3 "
            "WHERE workspace_id = :ws AND object_id = :obj AND principal_id = :pid"
        ),
        {"ws": api_env.workspace_id, "obj": target_id, "pid": agent_p.id},
    )
    await api_env.seed.commit()
    async with session_factory.session(admin_rls_ctx) as rls_sess:
        await _post_agent_gate_comment(
            rls_sess,
            workspace_id=api_env.workspace_id,
            issue_id=target_id,
            author_id=agent_p.id,
            body_markdown="Direct path when mask 3 already granted",
            use_ephemeral_acl=True,
        )
        await rls_sess.commit()

    # Clean explicit ACL and verify hook deletion + timeout sweep leave zero grants
    await api_env.seed.execute(
        text(
            "DELETE FROM resource_acl_entries "
            "WHERE workspace_id = :ws AND object_id = :obj AND principal_id = :pid"
        ),
        {"ws": api_env.workspace_id, "obj": target_id, "pid": agent_p.id},
    )
    await api_env.seed.commit()

    ex, _ = await _find_active_execution(api_env.seed, target_id)
    ex_to = await GateCoordinator.record_failure(api_env.seed, ex.id, hook_a.id, "GATE_TIMEOUT")
    assert ex_to.status == "timed_out"
    await api_env.seed.commit()
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent_p.id) == (0, 0, 0)

    c_admin = as_principal(admin, aal_level=2)
    hook_deletable = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_a,
        agent_def.id,
        to_state_id=states_a["Cancelled"],
        name="sb4_deletable_gate",
    )
    r_dis = await c_admin.post(f"/api/v1/workflow-hooks/{hook_a.id}/disable")
    assert r_dis.status_code == 200, r_dis.text
    r_del = await c_admin.delete(f"/api/v1/workflow-hooks/{hook_deletable.id}")
    assert r_del.status_code in (200, 204), r_del.text
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent_p.id) == (0, 0, 0)


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_case_3_mode_compatibility_parity_and_sequential_chain(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """MEMBER dispatch, chained hooks, fail_open_warn, and agent-less comments preserve parity."""
    owner = await make_user("sndbx4_mode_owner", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("sndbx4_mode_member", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project(
        "SB4M", created_by=owner, roles={owner: "PROJECT_ADMIN", member: "MEMBER"}
    )
    states = await _get_states(api_env.seed, proj_id)

    agent1, agent1_p = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="sb4-chain-1", display_name="Chain 1"
    )
    agent1_p_id = agent1_p.id
    agent2, agent2_p = await create_agent_definition(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        slug="sb4-chain-2",
        display_name="Chain 2",
        harness_kind="cli_pipe",
    )
    agent2_p_id = agent2_p.id

    h1 = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent1.id,
        to_state_id=states["Todo"],
        sort_rank="10",
        name="chain_1",
        failure_policy="fail_open_warn",
        allowed_mutable_fields=["description_markdown"],
    )
    h1_id = h1.id
    h2 = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent2.id,
        to_state_id=states["Todo"],
        sort_rank="20",
        name="chain_2",
        failure_policy="fail_open_warn",
    )
    h2_id = h2.id

    c_member = as_principal(member)
    r_iss = await c_member.post(
        "/api/v1/projects/SB4M/issues",
        json={"summary": "Chained member issue", "state_id": str(states["In Progress"])},
    )
    assert r_iss.status_code == 201
    iss_key = r_iss.json()["key"]
    iss_id = uuid.UUID(r_iss.json()["id"])
    await api_env.seed.rollback()

    # Non-admin MEMBER dispatch succeeds without ACL error (42501 avoided completely)
    r_disp = await c_member.post(
        f"/api/v1/issues/{iss_key}/transitions",
        json={"to_state": "Todo"},
    )
    assert r_disp.status_code == 202
    await api_env.seed.rollback()

    ex, _ = await _find_active_execution(api_env.seed, iss_id)

    # First hook approves (with unauthorized field_updates under fail_open_warn) -> chains to h2 via _open_next_agent_invocation
    ex_mid = await GateCoordinator.record_decision(
        api_env.seed,
        ex.id,
        h1_id,
        GateDecision(
            decision="approve",
            reason_markdown="Step 1 done",
            field_updates={"summary": "disallowed mutation"},
            verdict_sha256=b"c1",
            latency_ms=10,
        ),
    )
    assert ex_mid.status == "pending_async"
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent1_p_id) == (0, 0, 0)
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent2_p_id) == (0, 0, 0)

    # Second hook completes via fail_open_warn record_failure (non-completed target Todo)
    coord = GateCoordinator(api_env.seed)
    ex_fin = await coord.record_failure(ex.id, h2_id, "TIMED_OUT")  # type: ignore[arg-type]
    assert ex_fin.status == "approved"
    await api_env.seed.commit()
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent1_p_id) == (0, 0, 0)
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent2_p_id) == (0, 0, 0)

    # Non-agent direct comment path (use_ephemeral_acl=False when author == saved_p)
    sf_mode = cast(
        "RLSSessionFactory",
        cast("Any", api_env.client._transport).app.state.session_factory,  # noqa: SLF001
    )
    async with sf_mode.session(
        RLSContext(
            principal_id=owner.id,
            workspace_id=api_env.workspace_id,
            token_scopes=("session",),
            aal_level=2,
        )
    ) as owner_rls:
        direct_c = await _post_agent_gate_comment(
            owner_rls,
            workspace_id=api_env.workspace_id,
            issue_id=iss_id,
            author_id=owner.id,
            body_markdown="Owner direct comment parity",
            use_ephemeral_acl=False,
        )
        assert direct_c.author_id == owner.id
        await owner_rls.commit()

    # Cancel parity: unauthorized outsider rejected (404), invoker cancels cleanly, repeat cancel rejected (404)
    outsider = await make_user("sndbx4_outsider", workspace_role="WORKSPACE_MEMBER")
    r_iss_c = await c_member.post(
        "/api/v1/projects/SB4M/issues",
        json={"summary": "Cancel gate issue", "state_id": str(states["In Progress"])},
    )
    assert r_iss_c.status_code == 201
    iss_c_key = r_iss_c.json()["key"]
    iss_c_id = uuid.UUID(r_iss_c.json()["id"])
    r_disp_c = await c_member.post(
        f"/api/v1/issues/{iss_c_key}/transitions",
        json={"to_state": "Todo"},
    )
    assert r_disp_c.status_code == 202
    await api_env.seed.rollback()
    ex_c, _ = await _find_active_execution(api_env.seed, iss_c_id)
    ex_c_id = ex_c.id
    with pytest.raises(ProblemException):
        await GateCoordinator.cancel(
            api_env.seed,
            ex_c_id,
            PrincipalContext(principal_id=outsider.id, workspace_id=api_env.workspace_id),
        )
    await api_env.seed.rollback()
    ex_cancelled = await GateCoordinator.cancel(
        api_env.seed,
        ex_c_id,
        PrincipalContext(principal_id=member.id, workspace_id=api_env.workspace_id),
    )
    assert ex_cancelled.status == "cancelled"
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent1_p_id) == (0, 0, 0)
    with pytest.raises(ProblemException):
        await GateCoordinator.cancel(
            api_env.seed,
            ex_c_id,
            PrincipalContext(principal_id=member.id, workspace_id=api_env.workspace_id),
        )
    await api_env.seed.rollback()


# ---------------------------------------------------------------------------
# Test Case 4: Boundary, Rollback & Error-Recovery Safety
# ---------------------------------------------------------------------------


async def test_case_4_savepoint_rollback_and_edge_guards(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Failed _post_agent_gate_comment rolls back ephemeral ACL atomically; edge guards hold."""
    admin = await make_user("sndbx4_edge_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SB4E", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    c_admin = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)

    agent_def, agent_p = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="sb4-edge-bot", display_name="Edge Bot"
    )
    r_iss = await c_admin.post(
        "/api/v1/projects/SB4E/issues",
        json={"summary": "Rollback guard issue", "state_id": str(states["In Progress"])},
    )
    assert r_iss.status_code == 201
    iss_id = uuid.UUID(r_iss.json()["id"])
    await api_env.seed.commit()

    # 4a. Non-existent issue causes trigger ISSUE_NOT_FOUND inside begin_nested() -> SAVEPOINT rolls back ephemeral ACL
    session_factory = cast(
        "RLSSessionFactory",
        cast("Any", api_env.client._transport).app.state.session_factory,  # noqa: SLF001
    )
    admin_ctx = RLSContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    async with session_factory.session(admin_ctx) as rls_sess:
        with pytest.raises(DBAPIError):
            await _post_agent_gate_comment(
                rls_sess,
                workspace_id=api_env.workspace_id,
                issue_id=uuid.uuid4(),
                author_id=agent_p.id,
                body_markdown="Will fail inside SAVEPOINT",
                use_ephemeral_acl=True,
            )
        # Outer transaction survived cleanly with zero leaked ACL grants & restored GUC
        assert await _count_agent_grants(rls_sess, api_env.workspace_id, agent_p.id) == (0, 0, 0)
        cur_p = (
            await rls_sess.execute(text("SELECT current_setting('app.principal_id', true)"))
        ).scalar_one()
        assert cur_p == str(admin.id)
        assert iss_id != uuid.UUID(int=0)

    # 4b. Static/unit edge guards & STALE_SNAPSHOT checks in async_gate.py
    assert compute_harness_label(None) == "in_app_sdk"
    assert (
        compute_harness_label(
            cast("Any", SimpleNamespace(harness_kind="remote_runner", remote_runner_pool_slug="p1"))
        )
        == "remote: p1"
    )
    assert (
        compute_harness_label(cast("Any", SimpleNamespace(harness_kind="custom_kind")))
        == "custom_kind"
    )
    assert "Grade: B" in format_veto_comment("hk", "in_app_sdk", "A", "B", "bad", grade="B")
    assert _split_failure_code("ERR_CODE: detail msg") == ("ERR_CODE", "detail msg")
    assert _bound_detail(None) is None
    assert _gate_result_from_row(uuid.uuid4(), "rejected", {"decision": "error"})["system_error"]

    with pytest.raises(ValueError, match="session is required"):
        await GateCoordinator(None)._record_failure_instance(uuid.uuid4(), uuid.uuid4())  # noqa: SLF001
    with pytest.raises(ValueError, match="session must be provided"):
        await GateCoordinator.record_failure(None, uuid.uuid4(), uuid.uuid4())
    with pytest.raises(ValueError, match="execution_id and hook_id"):
        await GateCoordinator.record_failure(api_env.seed, None, None)
    with pytest.raises(ProblemException) as exc_inv:
        await GateCoordinator.record_failure(api_env.seed, invocation_id=uuid.uuid4())
    assert exc_inv.value.code == "INVOCATION_NOT_FOUND"

    class _BadSession:
        async def execute(self, *_a: object, **_kw: object) -> object:
            stmt_err = "stmt"
            raise ProgrammingError(stmt_err, {}, Exception("missing table"))

    assert await _resolve_transcript_activity_stats(
        cast("AsyncSession", _BadSession()), uuid.uuid4()
    ) == (
        0,
        False,
    )
    # Apply duplicate label + link no-op sanity via ProblemException coverage check
    await GateCoordinator._apply_labels(api_env.seed, await api_env.seed.get(Issue, iss_id), ())  # type: ignore[arg-type]  # noqa: SLF001
    with pytest.raises(ProblemException):
        await GateCoordinator.record_failure(api_env.seed, uuid.uuid4(), uuid.uuid4())

    # STALE_SNAPSHOT cancel on concurrent description modification before approve and before fail_open_warn
    h_stale = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        to_state_id=states["Done"],
        name="sb4_stale_gate",
        failure_policy="fail_open_warn",
    )
    r_stale = await c_admin.post(
        "/api/v1/projects/SB4E/issues",
        json={"summary": "Stale snapshot test", "state_id": str(states["In Progress"])},
    )
    assert r_stale.status_code == 201
    stale_key = r_stale.json()["key"]
    stale_id = uuid.UUID(r_stale.json()["id"])
    r_disp_s1 = await c_admin.post(
        f"/api/v1/issues/{stale_key}/transitions", json={"to_state": "Done"}
    )
    assert r_disp_s1.status_code == 202
    await api_env.seed.rollback()
    ex_s1, _ = await _find_active_execution(api_env.seed, stale_id)
    iss_obj = await api_env.seed.get(Issue, stale_id)
    assert iss_obj is not None
    iss_obj.description_markdown = "concurrently changed"
    await api_env.seed.flush()
    res_s1 = await GateCoordinator.record_decision(
        api_env.seed,
        ex_s1.id,
        h_stale.id,
        GateDecision(decision="approve", reason_markdown="ok", verdict_sha256=b"st1"),
    )
    assert res_s1.status == "cancelled"
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent_p.id) == (0, 0, 0)
    await api_env.seed.commit()

    # Re-dispatch and verify fail_open_warn STALE_SNAPSHOT cancels cleanly
    r_disp_s2 = await c_admin.post(
        f"/api/v1/issues/{stale_key}/transitions", json={"to_state": "Done"}
    )
    assert r_disp_s2.status_code == 202
    await api_env.seed.rollback()
    ex_s2, _ = await _find_active_execution(api_env.seed, stale_id)
    # Force non-completed target state or reset to Todo for fail_open_warn stale check
    ex_s2.to_state_id = states["Todo"]
    iss_obj2 = await api_env.seed.get(Issue, stale_id)
    assert iss_obj2 is not None
    iss_obj2.description_markdown = "mutated again"
    await api_env.seed.flush()
    res_s2 = await GateCoordinator.record_failure(api_env.seed, ex_s2.id, h_stale.id, "TIMED_OUT")
    assert res_s2.status == "cancelled"
    assert await _count_agent_grants(api_env.seed, api_env.workspace_id, agent_p.id) == (0, 0, 0)
