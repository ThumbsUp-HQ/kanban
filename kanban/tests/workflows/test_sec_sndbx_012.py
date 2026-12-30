# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0913, PLR0915
"""Security regression and boundary tests for SEC-SNDBX-012 / KAN-750 (CWE-613).

Verifies immediate revocation and fail-closed introspection of ephemeral
``kb_agt_eph_*`` MCP tokens upon gate cancellation, terminal outcomes,
failures, and timeouts:
  1. Authorized Happy-Path Non-Regression (Positive):
     Active ``pending_async`` gate execution mints ``kb_agt_eph_*`` and consumes
     MCP calls normally up to call budget while ``pending_async``; hookless
     transitions remain untouched.
  2. Exploit / Bypass Closure (SEC-SNDBX-012 Negative Security Invariant):
     - ``GateCoordinator.cancel()`` revokes tokens and immediately blocks both
       non-consuming and consuming introspection.
     - Terminal ``GateCoordinator.record_decision()`` (approved, rejected, and
       STALE_SNAPSHOT cancelled) and ``GateCoordinator.record_failure()``
       (timeout, error, fail_open_warn, and ``GateTimeoutSweeper``) revoke tokens
       and immediately block subsequent introspection.
     - Defense-in-depth DB check: even if ``revoked_at`` is NULL on
       ``mcp_ephemeral_tokens``, ``introspect_and_consume_ephemeral_token`` fails
       closed whenever the bound ``workflow_transition_executions`` row is missing
       or not in an active status (without incrementing ``calls_used``).
  3. Environment & Mode Compatibility Parity:
     Multi-step sequential agent hooks (fresh token per step), ``agent`` vs
     ``docs`` (``search`` alias) vs ``admin`` surface parity, and hookless
     projects execute cleanly.
  4. Resource, Concurrency & Boundary Limits:
     ``kanban_app`` ``FORCE ROW LEVEL SECURITY`` unbound/bound session
     enforcement, call-budget and inactive-principal boundaries, and concurrent
     ``GateCoordinator.cancel()`` + ``introspect_and_consume_ephemeral_token``
     race safety.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from database.models.issues import Issue
from database.models.mcp_ephemeral_token import McpEphemeralToken
from database.models.workflow import WorkflowHookInvocation, WorkflowTransitionExecution
from kanban.api.deps import PrincipalContext
from kanban.security.ephemeral_mcp_tokens import (
    EPHEMERAL_TOKEN_PREFIX,
    _is_execution_active,
    generate_ephemeral_mcp_token,
    introspect_and_consume_ephemeral_token,
    mint_ephemeral_token,
    revoke_ephemeral_tokens_by_execution,
)
from kanban.tests.security.helpers import rebuild_era
from kanban.tests.workflows.test_async_gate import (
    _get_states,
    create_agent_definition,
    create_agent_hook,
)
from kanban.workflows.async_gate import GateCoordinator
from kanban.workflows.gate_sweeper import GateTimeoutSweeper
from kanban.workflows.gate_types import GateDecision

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_test_key_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test key material for token hashing."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _find_latest_execution(
    session: AsyncSession, issue_id: uuid.UUID
) -> tuple[WorkflowTransitionExecution, WorkflowHookInvocation]:
    """Return latest transition execution and invocation for an issue."""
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


async def _grant_project_view(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> None:
    """Ensure principal holds READ ACL on project and rebuild ERA."""
    await session.execute(
        text(
            "INSERT INTO resource_acl_entries ("
            "  workspace_id, object_id, principal_id, effect, capability_mask"
            ") VALUES (:ws_id, :obj_id, :p_id, 'ALLOW', 1) "
            "ON CONFLICT (object_id, principal_id, effect) DO NOTHING"
        ),
        {"ws_id": workspace_id, "obj_id": project_id, "p_id": principal_id},
    )
    await rebuild_era(session, workspace_id)


async def _create_gated_issue_and_dispatch(
    api_env: ApiEnv,
    client: httpx.AsyncClient,
    *,
    project_identifier: str,
    from_state_id: uuid.UUID,
    to_state_name: str,
    summary: str,
) -> tuple[uuid.UUID, str, WorkflowTransitionExecution, WorkflowHookInvocation]:
    """Create an issue and trigger an async gated transition returning 202."""
    r_iss = await client.post(
        f"/api/v1/projects/{project_identifier}/issues",
        json={"summary": summary, "state_id": str(from_state_id)},
    )
    assert r_iss.status_code == 201, r_iss.text
    issue_key = r_iss.json()["key"]
    issue_id = uuid.UUID(r_iss.json()["id"])

    r_disp = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": to_state_name},
    )
    assert r_disp.status_code == 202, r_disp.text
    await api_env.seed.rollback()
    ex, inv = await _find_latest_execution(api_env.seed, issue_id)
    assert ex.status == "pending_async"
    return issue_id, issue_key, ex, inv


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_case_1_positive_active_gate_consumes_and_hookless_untouched(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Pending gate execution allows ephemeral calls up to budget; hookless transitions pass 200."""
    admin = await make_user("sb12_pos_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SB12P", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    hookless_proj_id = await make_project("SB12H", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    c_admin = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)
    hookless_states = await _get_states(api_env.seed, hookless_proj_id)

    agent_def, agent_p = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="sb12-pos-bot", display_name="SB12 Bot"
    )
    await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        to_state_id=states["Done"],
        name="sb12_pos_gate",
    )
    await api_env.seed.commit()

    # Hookless transition remains completely untouched (sync 200)
    r_hl_iss = await c_admin.post(
        "/api/v1/projects/SB12H/issues",
        json={"summary": "Hookless ticket", "state_id": str(hookless_states["Todo"])},
    )
    assert r_hl_iss.status_code == 201
    hl_key = r_hl_iss.json()["key"]
    r_hl_tr = await c_admin.post(
        f"/api/v1/issues/{hl_key}/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_hl_tr.status_code == 200
    r_hl_done = await c_admin.post(
        f"/api/v1/issues/{hl_key}/transitions",
        json={"to_state": "Done"},
    )
    assert r_hl_done.status_code == 200

    # Active pending_async execution mints token and consumes normally up to max_calls=2
    _iss_id, _iss_key, ex, _inv = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12P",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="Happy path gated issue",
    )

    rec, token = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex.id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p.id,
        project_id=proj_id,
        allowed_tools=["read_ticket", "read_doc"],
        ttl_seconds=60,
        max_calls=2,
    )
    await api_env.seed.commit()
    assert token.startswith(EPHEMERAL_TOKEN_PREFIX)
    assert rec.execution_id == ex.id

    intro = await introspect_and_consume_ephemeral_token(
        api_env.seed, token=token, surface="agent", consume_call=False
    )
    assert intro.active is True
    assert intro.execution_id == ex.id

    call1 = await introspect_and_consume_ephemeral_token(
        api_env.seed,
        token=token,
        surface="agent",
        consume_call=True,
        tool_name="read_ticket",
    )
    assert call1.active is True
    assert call1.calls_used == 1

    call2 = await introspect_and_consume_ephemeral_token(
        api_env.seed,
        token=token,
        surface="docs",
        consume_call=True,
        tool_name="read_doc",
    )
    assert call2.active is True
    assert call2.calls_used == 2
    assert call2.allowed_tools is not None
    assert "read_doc" in call2.allowed_tools
    assert "search" not in call2.allowed_tools


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-SNDBX-012 Negative Invariant)
# ---------------------------------------------------------------------------


async def test_case_2_revocation_on_cancel_terminal_outcomes_and_db_defense(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Cancel, approve, reject, stale-cancel, failure, sweeper, and DB check all reject tokens."""
    admin = await make_user("sb12_neg_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SB12N", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    c_admin = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)

    agent_def, agent_p = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="sb12-neg-bot", display_name="SB12 Neg"
    )
    agent_p_id = agent_p.id
    hook_done = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        to_state_id=states["Done"],
        name="sb12_neg_done_gate",
    )
    hook_done_id = hook_done.id
    hook_todo = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        to_state_id=states["Todo"],
        name="sb12_neg_todo_gate",
        failure_policy="fail_open_warn",
    )
    hook_todo_id = hook_todo.id
    await api_env.seed.commit()

    async def _assert_revoked(tok: str, exec_id: uuid.UUID, expected_calls: int = 0) -> None:
        db_row = (
            await api_env.seed.execute(
                select(McpEphemeralToken)
                .where(McpEphemeralToken.execution_id == exec_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert db_row.revoked_at is not None
        assert db_row.calls_used == expected_calls

        res_nc = await introspect_and_consume_ephemeral_token(
            api_env.seed, token=tok, surface="agent", consume_call=False
        )
        assert res_nc.active is False
        assert res_nc.reason == "TOKEN_EXPIRED_OR_REVOKED"

        res_c = await introspect_and_consume_ephemeral_token(
            api_env.seed,
            token=tok,
            surface="agent",
            consume_call=True,
            tool_name="read_ticket",
        )
        assert res_c.active is False
        assert res_c.reason == "TOKEN_EXPIRED_OR_REVOKED"

        db_row_after = (
            await api_env.seed.execute(
                select(McpEphemeralToken)
                .where(McpEphemeralToken.execution_id == exec_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert db_row_after.calls_used == expected_calls

    # 2a. GateCoordinator.cancel() revokes token immediately
    _iss_c, _k_c, ex_c, _inv_c = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12N",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="Cancel revocation test",
    )
    ex_c_id = ex_c.id
    _, tok_c = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex_c_id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p_id,
        project_id=proj_id,
    )
    await api_env.seed.commit()
    cancelled_ex = await GateCoordinator.cancel(
        api_env.seed,
        ex_c_id,
        PrincipalContext(principal_id=admin.id, workspace_id=api_env.workspace_id),
    )
    assert cancelled_ex.status == "cancelled"
    await api_env.seed.commit()
    await _assert_revoked(tok_c, ex_c_id)

    # 2b. Terminal GateCoordinator.record_decision(approve / READY) revokes token
    _iss_a, _k_a, ex_a, _inv_a = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12N",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="Approve revocation test",
    )
    ex_a_id = ex_a.id
    _, tok_a = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex_a_id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p_id,
        project_id=proj_id,
    )
    await api_env.seed.commit()
    approved_ex = await GateCoordinator.record_decision(
        api_env.seed,
        ex_a_id,
        hook_done_id,
        GateDecision(
            decision="approve",
            reason_markdown="READY",
            grade="A",
            verdict_sha256=b"app-sec12",
            latency_ms=12,
        ),
    )
    assert approved_ex.status == "approved"
    await api_env.seed.commit()
    await _assert_revoked(tok_a, ex_a_id)

    # 2c. Terminal GateCoordinator.record_decision(reject / NEEDS_WORK) revokes token
    _iss_r, _k_r, ex_r, _inv_r = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12N",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="Reject revocation test",
    )
    ex_r_id = ex_r.id
    _, tok_r = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex_r_id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p_id,
        project_id=proj_id,
    )
    await api_env.seed.commit()
    rejected_ex = await GateCoordinator.record_decision(
        api_env.seed,
        ex_r_id,
        hook_done_id,
        GateDecision(
            decision="reject",
            reason_markdown="NEEDS_WORK",
            grade="C",
            verdict_sha256=b"rej-sec12",
            latency_ms=14,
        ),
    )
    assert rejected_ex.status == "rejected"
    await api_env.seed.commit()
    await _assert_revoked(tok_r, ex_r_id)

    # 2d. Terminal GateCoordinator.record_decision(approve with STALE_SNAPSHOT) revokes token
    iss_s, _k_s, ex_s, _inv_s = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12N",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="Stale snapshot revocation test",
    )
    ex_s_id = ex_s.id
    _, tok_s = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex_s_id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p_id,
        project_id=proj_id,
    )
    issue_row = (await api_env.seed.execute(select(Issue).where(Issue.id == iss_s))).scalar_one()
    issue_row.description_markdown = "concurrently modified body"
    await api_env.seed.commit()
    stale_ex = await GateCoordinator.record_decision(
        api_env.seed,
        ex_s_id,
        hook_done_id,
        GateDecision(
            decision="approve",
            reason_markdown="Stale check",
            verdict_sha256=b"stale-sec12",
            latency_ms=8,
        ),
    )
    assert stale_ex.status == "cancelled"
    await api_env.seed.commit()
    await _assert_revoked(tok_s, ex_s_id)

    # 2e. GateCoordinator.record_failure() fail_closed and fail_open_warn terminal paths revoke token
    _iss_f, _k_f, ex_f, _inv_f = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12N",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="Failure revocation test",
    )
    ex_f_id = ex_f.id
    _, tok_f = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex_f_id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p_id,
        project_id=proj_id,
    )
    await api_env.seed.commit()
    failed_ex = await GateCoordinator.record_failure(api_env.seed, ex_f_id, hook_done_id, "ERR")
    assert failed_ex.status == "rejected"
    await api_env.seed.commit()
    await _assert_revoked(tok_f, ex_f_id)

    _iss_fo, _k_fo, ex_fo, _inv_fo = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12N",
        from_state_id=states["In Progress"],
        to_state_name="Todo",
        summary="Fail open warn revocation test",
    )
    ex_fo_id = ex_fo.id
    _, tok_fo = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex_fo_id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p_id,
        project_id=proj_id,
    )
    await api_env.seed.commit()
    fo_ex = await GateCoordinator.record_failure(
        api_env.seed, ex_fo_id, hook_todo_id, "TRANSIENT_WARN"
    )
    assert fo_ex.status == "approved"
    await api_env.seed.commit()
    await _assert_revoked(tok_fo, ex_fo_id)

    # 2f. GateTimeoutSweeper.run_once() revokes token on timed-out gate
    _iss_sw, _k_sw, ex_sw, inv_sw = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12N",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="Sweeper timeout revocation test",
    )
    ex_sw_id = ex_sw.id
    inv_sw_id = inv_sw.id
    _, tok_sw = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex_sw_id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p_id,
        project_id=proj_id,
    )
    inv_row = (
        await api_env.seed.execute(
            select(WorkflowHookInvocation).where(WorkflowHookInvocation.id == inv_sw_id)
        )
    ).scalar_one()
    inv_row.deadline_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=5)
    await api_env.seed.commit()
    swept = await GateTimeoutSweeper.run_once(api_env.seed)
    assert swept >= 1
    await api_env.seed.commit()
    await _assert_revoked(tok_sw, ex_sw_id)

    # 2g. Defense-in-depth DB check: even with revoked_at IS NULL, any non-active
    # workflow_transition_executions.status or missing execution row fails closed!
    _iss_db, _k_db, ex_db, _inv_db = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12N",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="Defense in depth DB status check",
    )
    ex_db_id = ex_db.id
    rec_db, tok_db = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex_db_id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p_id,
        project_id=proj_id,
        max_calls=5,
    )
    rec_db_id = rec_db.id
    assert rec_db.revoked_at is None
    await api_env.seed.commit()

    for terminal_status in ("approved", "rejected", "cancelled", "timed_out"):
        await api_env.seed.execute(
            text(
                "UPDATE workflow_transition_executions SET status = :st, "
                "completed_at = clock_timestamp() WHERE id = :eid"
            ),
            {"st": terminal_status, "eid": ex_db_id},
        )
        await api_env.seed.commit()

        # Verify revoked_at is STILL NULL (simulating missed revocation)
        raw_revoked = (
            await api_env.seed.execute(
                select(McpEphemeralToken.revoked_at).where(McpEphemeralToken.id == rec_db_id)
            )
        ).scalar_one()
        assert raw_revoked is None

        nc_res = await introspect_and_consume_ephemeral_token(
            api_env.seed, token=tok_db, surface="agent", consume_call=False
        )
        assert nc_res.active is False
        assert nc_res.reason == "TOKEN_EXPIRED_OR_REVOKED"

        c_res = await introspect_and_consume_ephemeral_token(
            api_env.seed,
            token=tok_db,
            surface="agent",
            consume_call=True,
            tool_name="read_ticket",
        )
        assert c_res.active is False
        assert c_res.reason == "TOKEN_EXPIRED_OR_REVOKED"

        # calls_used MUST NOT have been incremented when rejected by execution status guard
        used_after = (
            await api_env.seed.execute(
                select(McpEphemeralToken.calls_used).where(McpEphemeralToken.id == rec_db_id)
            )
        ).scalar_one()
        assert used_after == 0

    # Orphaned token row with non-existent execution_id must also fail closed
    orphan_tok, orphan_sha = generate_ephemeral_mcp_token()
    now = dt.datetime.now(dt.UTC)
    await api_env.seed.execute(
        text(
            "INSERT INTO mcp_ephemeral_tokens ("
            "  workspace_id, execution_id, invoking_principal_id, agent_principal_id, "
            "  project_id, token_sha256, allowed_tools, max_calls, calls_used, expires_at"
            ") VALUES ("
            "  :ws, :eid, :inv, :agt, :proj, :sha, ARRAY['read_ticket']::text[], 3, 0, :exp"
            ")"
        ),
        {
            "ws": api_env.workspace_id,
            "eid": uuid.uuid4(),
            "inv": admin.id,
            "agt": agent_p_id,
            "proj": proj_id,
            "sha": orphan_sha,
            "exp": now + dt.timedelta(seconds=60),
        },
    )
    await api_env.seed.commit()
    orphan_nc = await introspect_and_consume_ephemeral_token(
        api_env.seed, token=orphan_tok, surface="agent", consume_call=False
    )
    assert orphan_nc.active is False
    assert orphan_nc.reason == "TOKEN_EXPIRED_OR_REVOKED"
    orphan_c = await introspect_and_consume_ephemeral_token(
        api_env.seed,
        token=orphan_tok,
        surface="agent",
        consume_call=True,
        tool_name="read_ticket",
    )
    assert orphan_c.active is False
    assert orphan_c.reason == "TOKEN_EXPIRED_OR_REVOKED"


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_case_3_multi_hook_sequential_parity_and_surface_isolation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Multi-step sequential agent hooks mint fresh token per step; step 1 revoked on transition."""
    admin = await make_user("sb12_par_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SB12M", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    c_admin = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)

    agent1_def, agent1_p = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="sb12-seq-1", display_name="Seq 1"
    )
    agent2_def, agent2_p = await create_agent_definition(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        slug="sb12-seq-2",
        display_name="Seq 2",
        harness_kind="cli_pipe",
    )
    h1 = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent1_def.id,
        to_state_id=states["Done"],
        sort_rank="10",
        name="seq_hook_1",
    )
    h2 = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent2_def.id,
        to_state_id=states["Done"],
        sort_rank="20",
        name="seq_hook_2",
    )
    await api_env.seed.commit()

    _iss_id, _iss_key, ex, _inv1 = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12M",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="Sequential multi-hook gate issue",
    )

    # Step 1 mints token_1 and consumes normally
    _, token_1 = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex.id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent1_p.id,
        project_id=proj_id,
        allowed_tools=["read_ticket", "read_doc"],
        max_calls=4,
    )
    await api_env.seed.commit()

    s1_call = await introspect_and_consume_ephemeral_token(
        api_env.seed,
        token=token_1,
        surface="agent",
        consume_call=True,
        tool_name="read_ticket",
    )
    assert s1_call.active is True
    assert s1_call.calls_used == 1

    # Docs surface preserves 'read_doc' without expanding to 'search'; admin is always rejected
    s1_docs = await introspect_and_consume_ephemeral_token(
        api_env.seed, token=token_1, surface="docs", consume_call=False
    )
    assert s1_docs.active is True
    assert s1_docs.allowed_tools is not None
    assert "read_doc" in s1_docs.allowed_tools
    assert "search" not in s1_docs.allowed_tools

    s1_admin = await introspect_and_consume_ephemeral_token(
        api_env.seed, token=token_1, surface="admin", consume_call=False
    )
    assert s1_admin.active is False
    assert s1_admin.reason == "SURFACE_KEY_MISMATCH"

    # Hook 1 approves -> execution remains pending_async for Hook 2; token_1 is revoked
    ex_mid = await GateCoordinator.record_decision(
        api_env.seed,
        ex.id,
        h1.id,
        GateDecision(
            decision="approve",
            reason_markdown="Step 1 approved",
            verdict_sha256=b"seq1",
            latency_ms=10,
        ),
    )
    assert ex_mid.status == "pending_async"
    await api_env.seed.commit()

    t1_after_s1 = await introspect_and_consume_ephemeral_token(
        api_env.seed, token=token_1, surface="agent", consume_call=False
    )
    assert t1_after_s1.active is False
    assert t1_after_s1.reason == "TOKEN_EXPIRED_OR_REVOKED"

    # Step 2 mints a fresh token_2 and executes normally while pending_async
    _, token_2 = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex.id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent2_p.id,
        project_id=proj_id,
        allowed_tools=["read_ticket"],
        max_calls=3,
    )
    await api_env.seed.commit()

    s2_call = await introspect_and_consume_ephemeral_token(
        api_env.seed,
        token=token_2,
        surface="agent",
        consume_call=True,
        tool_name="read_ticket",
    )
    assert s2_call.active is True
    assert s2_call.calls_used == 1

    # Hook 2 approves -> terminal 'approved' -> token_2 is immediately revoked
    ex_done = await GateCoordinator.record_decision(
        api_env.seed,
        ex.id,
        h2.id,
        GateDecision(
            decision="approve",
            reason_markdown="Step 2 approved",
            grade="A",
            verdict_sha256=b"seq2",
            latency_ms=11,
        ),
    )
    assert ex_done.status == "approved"
    await api_env.seed.commit()

    t2_after_done = await introspect_and_consume_ephemeral_token(
        api_env.seed, token=token_2, surface="agent", consume_call=True, tool_name="read_ticket"
    )
    assert t2_after_done.active is False
    assert t2_after_done.reason == "TOKEN_EXPIRED_OR_REVOKED"


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


async def test_case_4_rls_kanban_app_boundaries_and_concurrent_cancel_race(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Enforce FORCE RLS under kanban_app, disabled-principal / None guards, and cancel race."""
    admin = await make_user("sb12_rls_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SB12R", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    c_admin = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)

    agent_def, agent_p = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="sb12-rls-bot", display_name="SB12 RLS"
    )
    hook_done = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        to_state_id=states["Done"],
        name="sb12_rls_gate",
    )
    await _grant_project_view(api_env.seed, api_env.workspace_id, proj_id, admin.id)
    await _grant_project_view(api_env.seed, api_env.workspace_id, proj_id, agent_p.id)
    await api_env.seed.commit()

    # Non-transition helper boundary check (_is_execution_active(None) -> True)
    assert await _is_execution_active(api_env.seed, None) is True

    # 4a. Unbound kanban_app session with FORCE ROW LEVEL SECURITY active
    _iss_id, _iss_key, ex_rls, _inv_rls = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12R",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="RLS kanban_app enforcement issue",
    )
    _, tok_rls = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex_rls.id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p.id,
        project_id=proj_id,
        allowed_tools=["read_ticket"],
        max_calls=3,
    )
    await api_env.seed.commit()

    async with api_env.seed.begin_nested():
        await api_env.seed.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
        await api_env.seed.execute(
            text(
                "SELECT set_config('app.workspace_id', '', true), "
                "set_config('app.principal_id', '', true)"
            )
        )
        rls_ok = await introspect_and_consume_ephemeral_token(
            api_env.seed,
            token=tok_rls,
            surface="agent",
            consume_call=True,
            tool_name="read_ticket",
        )
        assert rls_ok.active is True
        assert rls_ok.calls_used == 1
    await api_env.seed.commit()

    # Disable agent principal -> consume_call=True returns TOKEN_EXPIRED_OR_REVOKED
    await api_env.seed.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :pid"),
        {"pid": agent_p.id},
    )
    await api_env.seed.commit()
    res_disabled = await introspect_and_consume_ephemeral_token(
        api_env.seed,
        token=tok_rls,
        surface="agent",
        consume_call=True,
        tool_name="read_ticket",
    )
    assert res_disabled.active is False
    assert res_disabled.reason == "TOKEN_EXPIRED_OR_REVOKED"

    # Re-enable principal, complete execution, and verify kanban_app RLS sees cancellation/approval
    await api_env.seed.execute(
        text("UPDATE principals SET status = 'ACTIVE' WHERE id = :pid"),
        {"pid": agent_p.id},
    )
    await api_env.seed.commit()
    await GateCoordinator.record_decision(
        api_env.seed,
        ex_rls.id,
        hook_done.id,
        GateDecision(
            decision="approve",
            reason_markdown="Done under RLS",
            verdict_sha256=b"rls-done",
            latency_ms=5,
        ),
    )
    await api_env.seed.commit()

    async with api_env.seed.begin_nested():
        await api_env.seed.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
        await api_env.seed.execute(
            text(
                "SELECT set_config('app.workspace_id', '', true), "
                "set_config('app.principal_id', '', true)"
            )
        )
        rls_revoked = await introspect_and_consume_ephemeral_token(
            api_env.seed,
            token=tok_rls,
            surface="agent",
            consume_call=True,
            tool_name="read_ticket",
        )
        assert rls_revoked.active is False
        assert rls_revoked.reason == "TOKEN_EXPIRED_OR_REVOKED"
    await api_env.seed.commit()

    # 4b. Concurrent cancel + introspect race across independent sessions
    _iss_race, _k_race, ex_race, _inv_race = await _create_gated_issue_and_dispatch(
        api_env,
        c_admin,
        project_identifier="SB12R",
        from_state_id=states["In Progress"],
        to_state_name="Done",
        summary="Concurrent cancel race issue",
    )
    _, tok_race = await mint_ephemeral_token(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        execution_id=ex_race.id,
        invoking_principal_id=admin.id,
        agent_principal_id=agent_p.id,
        project_id=proj_id,
        allowed_tools=["read_ticket"],
        max_calls=25,
    )
    await api_env.seed.commit()

    session_maker = async_sessionmaker(api_env.seed.bind, expire_on_commit=False)

    async def _do_cancel() -> str:
        async with session_maker() as s:
            ex_out = await GateCoordinator.cancel(
                s,
                ex_race.id,
                PrincipalContext(principal_id=admin.id, workspace_id=api_env.workspace_id),
            )
            await s.commit()
            return ex_out.status

    async def _do_consume() -> tuple[bool, str | None]:
        async with session_maker() as s:
            res = await introspect_and_consume_ephemeral_token(
                s,
                token=tok_race,
                surface="agent",
                consume_call=True,
                tool_name="read_ticket",
            )
            await s.commit()
            return res.active, res.reason

    race_results: list[Any] = list(
        await asyncio.gather(_do_cancel(), *[_do_consume() for _ in range(6)])
    )
    assert race_results[0] == "cancelled"
    for active, reason in race_results[1:]:
        if not active:
            assert reason == "TOKEN_EXPIRED_OR_REVOKED"

    # Strictly zero subsequent calls succeed once cancel() committed
    post_race_nc = await introspect_and_consume_ephemeral_token(
        api_env.seed, token=tok_race, surface="agent", consume_call=False
    )
    assert post_race_nc.active is False
    assert post_race_nc.reason == "TOKEN_EXPIRED_OR_REVOKED"

    post_race_c = await introspect_and_consume_ephemeral_token(
        api_env.seed,
        token=tok_race,
        surface="agent",
        consume_call=True,
        tool_name="read_ticket",
    )
    assert post_race_c.active is False
    assert post_race_c.reason == "TOKEN_EXPIRED_OR_REVOKED"

    # Idempotent repeat revoke returns 0
    assert await revoke_ephemeral_tokens_by_execution(api_env.seed, execution_id=ex_race.id) == 0
