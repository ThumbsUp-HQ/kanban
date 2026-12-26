# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0913, PLR0915, PLR0917, ARG002, ANN401
"""Security and non-regression unit tests for SEC-SNDBX-001 (KAN-771).

Covers all 4 mandatory test groups:
  1. Authorized Happy-Path Non-Regression (Positive).
  2. Exploit / Bypass Closure (SEC-SNDBX-001 Negative Security Invariant):
     - begin_work routes through TransitionEngine whenever enabled hooks exist.
     - complete_work requires verification_proof (or active agent_interceptor) unconditionally.
     - TransitionEngine enforces fail_closed on completed target states for all sync hooks.
     - AgentGateDispatcher & GateCoordinator verify compute_hook_manifest_sha256 on dispatch,
       decision, failure, and sequential chaining.
     - GateCoordinator filters remaining_stmt by from_state_id == execution.from_state_id OR NULL.
  3. Environment & Mode Compatibility Parity.
  4. Resource, Concurrency & Boundary Limits.
"""

from __future__ import annotations

import hashlib
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from sqlalchemy import select, text

from database.models.activity import ActivityRecord
from database.models.issues import Issue, IssueAssignee
from database.models.workflow import (
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
)
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.issues.workflow_service import (
    GateHoldResult,
    WorkflowGateHook,
    _pick_started_state,
    begin_work,
    complete_work,
    set_workflow_gate_hook,
    transition_ticket,
)
from kanban.sandbox.wasm_runner import TierAWasmRunner
from kanban.tests.workflows.test_async_gate import (
    _get_states,
    create_agent_definition,
    create_agent_hook,
)
from kanban.tests.workflows.test_transition_engine import (
    create_hook,
    make_wat_bytes,
    register_wasm_module,
)
from kanban.workflows.async_gate import GateCoordinator, _is_valid_hook_manifest
from kanban.workflows.engine import TransitionEngine
from kanban.workflows.gate_types import GateDecision

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _make_valid_proof(key: str) -> dict[str, Any]:
    """Build a valid VerificationProof dictionary for a ticket key."""
    return {
        "qa_dir": f"docs/qa/{key}/",
        "reality_checker": {
            "verdict": "READY",
            "grade": "A",
            "report_path": f"docs/qa/{key}/reality-checker-report.md",
        },
        "ci_run_url": "https://dash.hackedyour.info/runs/77100",
        "artifacts": [
            f"docs/qa/{key}/git-diff.patch",
            f"docs/qa/{key}/unit-test-results.txt",
        ],
    }


def _make_valid_report(verdict: str = "READY", grade: str = "A") -> str:
    """Build canonical 6-section reality-checker report markdown."""
    return f"""# Integration Agent Reality-Based Report

## Reality Check Validation
- Verified all deliverables against acceptance criteria.

## Complete System Evidence
- Verification artifacts collected in docs/qa.

## Integration Testing Results
- Full regression suite passing with zero errors.

## Comprehensive Issue Assessment
- Security and boundary invariants verified.

## Realistic Quality Certification
- Verdict: {verdict}
- Grade: {grade}

## Deployment Readiness Assessment
- Ready for production deployment.
"""


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_01_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Legitimate begin_work, complete_work, and chained agent gates preserve behavior."""
    admin = await make_user("s1_admin", workspace_role="WORKSPACE_ADMIN")
    dev = await make_user("s1_dev")
    proj_id = await make_project(
        "S1P", created_by=admin, roles={admin: "PROJECT_ADMIN", dev: "MEMBER"}
    )
    states = await _get_states(api_env.seed, proj_id)
    todo_id = states["Todo"]
    in_prog_id = states["In Progress"]

    # 1a. Hooked begin_work with allowing sync_validator -> 200 started via TransitionEngine
    allow_wasm = make_wat_bytes('{"decision": "allow"}')
    allow_sha = await register_wasm_module(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, allow_wasm, "allow_bw.wasm"
    )
    await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=in_prog_id,
        from_state_id=todo_id,
        sort_rank="10",
        name="allow_begin_work",
        hook_kind="sync_validator",
        wasm_module_sha256=allow_sha,
    )

    client_dev = as_principal(dev)
    c1 = await client_dev.post(
        "/api/v1/projects/S1P/issues",
        json={
            "summary": "Hooked begin_work",
            "description_markdown": "Details",
            "state_id": str(todo_id),
        },
    )
    assert c1.status_code == 201
    key1 = c1.json()["key"]
    issue1_id = uuid.UUID(c1.json()["id"])

    bw1 = await client_dev.post(
        f"/api/v1/issues/{key1}/begin-work",
        json={"plan_markdown": "1. Implement\n2. Test"},
    )
    assert bw1.status_code == 200, bw1.text
    assert bw1.json()["status"] == "started"
    assert bw1.json()["to_state"]["name"] == "In Progress"

    # Execution row was created via TransitionEngine (not bypass)
    await api_env.seed.rollback()
    exec_rows = (
        (
            await api_env.seed.execute(
                select(WorkflowTransitionExecution).where(
                    WorkflowTransitionExecution.issue_id == issue1_id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(exec_rows) == 1
    assert exec_rows[0].status == "approved"
    assert exec_rows[0].to_state_id == in_prog_id

    # Second begin_work call while already in In Progress succeeds idempotently
    bw1_again = await client_dev.post(
        f"/api/v1/issues/{key1}/begin-work",
        json={"plan_markdown": "Updated plan"},
    )
    assert bw1_again.status_code == 200, bw1_again.text

    # 1b. Ungated complete_work with valid verification_proof + report -> 200 completed
    cw1 = await client_dev.post(
        f"/api/v1/issues/{key1}/complete-work",
        json={
            "summary_markdown": _make_valid_report(),
            "verification_proof": _make_valid_proof(key1),
        },
    )
    assert cw1.status_code == 200, cw1.text
    assert cw1.json()["status"] == "completed"
    assert cw1.json()["to_state"]["name"] == "Done"

    # 1c. Chained agent_interceptor hooks (Todo -> Done) with valid manifests + from_state_id
    proj2_id = await make_project(
        "S1C", created_by=admin, roles={admin: "PROJECT_ADMIN", dev: "MEMBER"}
    )
    states2 = await _get_states(api_env.seed, proj2_id)
    ag1, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj2_id, slug="ag-1"
    )
    ag2, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj2_id, slug="ag-2"
    )
    h1 = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj2_id,
        ag1.id,
        to_state_id=states2["Done"],
        from_state_id=states2["Todo"],
        sort_rank="10",
        name="chain_hook_1",
    )
    h2 = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj2_id,
        ag2.id,
        to_state_id=states2["Done"],
        from_state_id=None,
        sort_rank="20",
        name="chain_hook_2",
    )
    c2 = await client_dev.post(
        "/api/v1/projects/S1C/issues",
        json={
            "summary": "Chained agent gate",
            "description_markdown": "Desc",
            "state_id": str(states2["Todo"]),
        },
    )
    assert c2.status_code == 201
    key2 = c2.json()["key"]
    issue2_id = uuid.UUID(c2.json()["id"])

    # Omitted verification_proof is permitted when active agent_interceptor is attached
    cw2 = await client_dev.post(
        f"/api/v1/issues/{key2}/complete-work",
        json={"summary_markdown": "Ready for agent gate"},
    )
    assert cw2.status_code == 202, cw2.text
    exec2_id = uuid.UUID(cw2.json()["execution_id"])

    ex_mid = await GateCoordinator.record_decision(
        api_env.seed,
        exec2_id,
        h1.id,
        GateDecision(
            decision="approve",
            reason_markdown="Hook 1 passed",
            verdict_sha256=hashlib.sha256(b"h1-ok").digest(),
            latency_ms=10,
        ),
    )
    await api_env.seed.commit()
    assert ex_mid.status == "pending_async"

    ex_done = await GateCoordinator.record_decision(
        api_env.seed,
        exec2_id,
        h2.id,
        GateDecision(
            decision="approve",
            reason_markdown="Hook 2 passed",
            verdict_sha256=hashlib.sha256(b"h2-ok").digest(),
            latency_ms=12,
        ),
    )
    await api_env.seed.commit()
    assert ex_done.status == "approved"

    await api_env.seed.rollback()
    iss2_row = (await api_env.seed.execute(select(Issue).where(Issue.id == issue2_id))).scalar_one()
    assert iss2_row.state_id == states2["Done"]


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-SNDBX-001 Negative Security Invariant)
# ---------------------------------------------------------------------------


async def test_02_sec_sndbx_001_begin_work_and_complete_work_bypass_closure(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Close begin_work bypass and complete_work omitted-proof bypass fail closed."""
    admin = await make_user("s2_admin", workspace_role="WORKSPACE_ADMIN")
    dev = await make_user("s2_dev")
    proj_id = await make_project(
        "S2A", created_by=admin, roles={admin: "PROJECT_ADMIN", dev: "MEMBER"}
    )
    states = await _get_states(api_env.seed, proj_id)
    todo_id = states["Todo"]
    in_prog_id = states["In Progress"]
    done_id = states["Done"]

    # Rejecting sync hook on In Progress
    rej_wasm = make_wat_bytes('{"decision": "reject", "reason": "Plan review required"}')
    rej_sha = await register_wasm_module(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, rej_wasm, "rej_bw.wasm"
    )
    bw_hook = await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=in_prog_id,
        from_state_id=None,
        sort_rank="10",
        name="reject_started",
        hook_kind="sync_validator",
        wasm_module_sha256=rej_sha,
    )
    bw_hook_id = bw_hook.id

    client_dev = as_principal(dev)
    c1 = await client_dev.post(
        "/api/v1/projects/S2A/issues",
        json={
            "summary": "Bypass vector test",
            "description_markdown": "Desc",
            "state_id": str(todo_id),
        },
    )
    assert c1.status_code == 201
    key1 = c1.json()["key"]
    issue1_id = uuid.UUID(c1.json()["id"])

    # Vector 1a: begin_work MUST enforce sync_validator hook and fail closed (422)
    bw_resp = await client_dev.post(
        f"/api/v1/issues/{key1}/begin-work",
        json={"plan_markdown": "Attempting begin_work bypass"},
    )
    assert bw_resp.status_code == 422, bw_resp.text
    assert bw_resp.json()["code"] == "TRANSITION_REJECTED_BY_HOOK"

    dev_ctx_bw = PrincipalContext(
        principal_id=dev.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
    )
    await api_env.seed.execute(
        text("SELECT set_config('app.principal_id', :pid, false)"),
        {"pid": str(dev.id)},
    )
    with pytest.raises(ProblemException) as exc_bw_direct:
        await begin_work(api_env.seed, dev_ctx_bw, key1, "Direct begin_work bypass attempt")
    assert exc_bw_direct.value.code == "TRANSITION_REJECTED_BY_HOOK"
    await api_env.seed.rollback()

    # Zero partial state mutation on issue (still in Todo, not assigned)
    await api_env.seed.rollback()
    iss1 = (await api_env.seed.execute(select(Issue).where(Issue.id == issue1_id))).scalar_one()
    assert iss1.state_id == todo_id
    assignees = (
        (
            await api_env.seed.execute(
                select(IssueAssignee).where(IssueAssignee.issue_id == issue1_id)
            )
        )
        .scalars()
        .all()
    )
    assert assignees == []

    # Vector 1b: begin_work with agent_interceptor holds transition (202 pending_agent_gate)
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET is_enabled = FALSE WHERE id = :id"),
        {"id": bw_hook_id},
    )
    await api_env.seed.commit()

    ag_bw, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="agbw"
    )
    await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        ag_bw.id,
        to_state_id=in_prog_id,
        from_state_id=None,
        sort_rank="10",
        name="bw_agent_gate",
    )

    bw_held = await client_dev.post(
        f"/api/v1/issues/{key1}/begin-work",
        json={"plan_markdown": "Plan held by agent gate"},
    )
    assert bw_held.status_code == 202, bw_held.text
    assert bw_held.json()["status"] == "pending_agent_gate"

    api_env.seed.expire_all()
    iss1_after_hold = (
        await api_env.seed.execute(select(Issue).where(Issue.id == issue1_id))
    ).scalar_one()
    assert iss1_after_hold.state_id == todo_id
    assert iss1_after_hold.pending_transition_exec_id == uuid.UUID(bw_held.json()["execution_id"])

    # Vector 2: complete_work on ungated project (or sync-only project) with omitted proof -> 422
    proj2_id = await make_project(
        "S2B", created_by=admin, roles={admin: "PROJECT_ADMIN", dev: "MEMBER"}
    )
    states2 = await _get_states(api_env.seed, proj2_id)
    in_prog2_id = states2["In Progress"]
    c2 = await client_dev.post(
        "/api/v1/projects/S2B/issues",
        json={
            "summary": "Omitted proof bypass test",
            "description_markdown": "Desc",
            "state_id": str(in_prog2_id),
        },
    )
    assert c2.status_code == 201
    key2 = c2.json()["key"]
    issue2_id = uuid.UUID(c2.json()["id"])

    # 2a. verification_proof omitted (None) via HTTP
    cw_none = await client_dev.post(
        f"/api/v1/issues/{key2}/complete-work",
        json={"summary_markdown": _make_valid_report()},
    )
    assert cw_none.status_code == 422, cw_none.text
    assert cw_none.json()["code"] == "QA_VERDICT_NOT_READY"

    # 2b. verification_proof = {} (empty dict) via HTTP
    cw_empty = await client_dev.post(
        f"/api/v1/issues/{key2}/complete-work",
        json={"summary_markdown": _make_valid_report(), "verification_proof": {}},
    )
    assert cw_empty.status_code == 422, cw_empty.text
    assert cw_empty.json()["code"] == "VALIDATION_FAILED"

    # 2c. Direct service invocation with verification_proof=None fails closed
    dev_ctx = PrincipalContext(
        principal_id=dev.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
    )
    with pytest.raises(ProblemException) as exc_cw:
        await complete_work(
            api_env.seed,
            dev_ctx,
            key2,
            _make_valid_report(),
            verification_proof=None,
        )
    assert exc_cw.value.status == 422
    assert exc_cw.value.code == "QA_VERDICT_NOT_READY"
    await api_env.seed.rollback()

    # Issue stays in In Progress and has zero WORK_COMPLETED activity
    iss2 = (await api_env.seed.execute(select(Issue).where(Issue.id == issue2_id))).scalar_one()
    assert iss2.state_id == in_prog2_id
    wc_count = (
        await api_env.seed.execute(
            text(
                "SELECT count(*) FROM activity_records "
                "WHERE object_id = :oid AND event_type = 'WORK_COMPLETED'"
            ),
            {"oid": issue2_id},
        )
    ).scalar_one()
    assert wc_count == 0
    assert done_id != in_prog2_id


async def test_02b_sec_sndbx_001_sync_fail_open_on_completed_and_manifest_chaining(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Close sync fail_open_warn on Done, agent manifest tampering, and unfiltered chaining."""
    admin = await make_user("s2c_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("S2C", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)
    backlog_id = states["Backlog"]
    todo_id = states["Todo"]
    in_prog_id = states["In Progress"]
    done_id = states["Done"]

    # Vector 3: Sync hooks with fail_open_warn MUST fail closed on completed target state (Done)
    # 3a. Missing WASM binary -> SYNC_HOOK_OUTPUT_INVALID (422)
    missing_sha = hashlib.sha256(b"nonexistent-wasm-binary").digest()
    h_missing = await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=done_id,
        from_state_id=None,
        sort_rank="10",
        name="missing_wasm_done",
        hook_kind="sync_validator",
        wasm_module_sha256=missing_sha,
        fail_mode="fail_open_warn",
    )
    iss_resp = await client.post(
        "/api/v1/projects/S2C/issues",
        json={"summary": "Sync fail closed on Done", "state_id": str(todo_id)},
    )
    assert iss_resp.status_code == 201
    key = iss_resp.json()["key"]
    iss_id = uuid.UUID(iss_resp.json()["id"])

    tr_missing = await client.post(f"/api/v1/issues/{key}/transitions", json={"to_state": "Done"})
    assert tr_missing.status_code == 422
    assert tr_missing.json()["code"] == "SYNC_HOOK_OUTPUT_INVALID"

    # Verify SYNC_HOOK_REJECTED activity was logged despite fail_open_warn
    await api_env.seed.rollback()
    rej_acts = (
        (
            await api_env.seed.execute(
                select(ActivityRecord).where(
                    ActivityRecord.object_id == iss_id,
                    ActivityRecord.event_type == "SYNC_HOOK_REJECTED",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rej_acts) >= 1

    # 3b. sync_mutator violating allowed_mutable_fields with fail_open_warn on Done -> 422
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET is_enabled = FALSE WHERE id = :id"),
        {"id": h_missing.id},
    )
    await api_env.seed.commit()

    mut_wasm = make_wat_bytes('{"decision": "allow", "field_updates": {"priority": "urgent"}}')
    mut_sha = await register_wasm_module(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, mut_wasm, "bad_mut.wasm"
    )
    h_mut = await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=done_id,
        from_state_id=None,
        sort_rank="10",
        name="bad_mut_done",
        hook_kind="sync_mutator",
        wasm_module_sha256=mut_sha,
        allowed_mutable_fields=["labels"],
        fail_mode="fail_open_warn",
    )
    tr_mut = await client.post(f"/api/v1/issues/{key}/transitions", json={"to_state": "Done"})
    assert tr_mut.status_code == 422
    assert tr_mut.json()["code"] == "HOOK_MUTATION_NOT_ALLOWED"

    # 3c. Direct _handle_hook_failure with target_state=None resolves execution.to_state_id -> 422
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET is_enabled = FALSE WHERE id = :id"),
        {"id": h_mut.id},
    )
    await api_env.seed.commit()
    iss_obj = (await api_env.seed.execute(select(Issue).where(Issue.id == iss_id))).scalar_one()
    direct_exec = WorkflowTransitionExecution(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=iss_id,
        invoking_principal_id=admin.id,
        from_state_id=todo_id,
        to_state_id=done_id,
        status="running_sync",
        hop_depth=0,
        issue_body_sha256_snapshot=b"\x00" * 32,
    )
    api_env.seed.add(direct_exec)
    await api_env.seed.flush()
    engine = TransitionEngine(api_env.seed)
    with pytest.raises(ProblemException) as exc_direct:
        await engine._handle_hook_failure(  # noqa: SLF001
            session=api_env.seed,
            issue=iss_obj,
            execution=direct_exec,
            hook=h_missing,
            error_code="SYNC_HOOK_OUTPUT_INVALID",
            detail="Direct call check",
            duration_us=10,
        )
    assert exc_direct.value.code == "SYNC_HOOK_OUTPUT_INVALID"
    await api_env.seed.rollback()

    # Vector 4: Agent interceptor manifest tampering at dispatch, decision, chaining, and failure
    proj_ag = await make_project("S2M", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    st_ag = await _get_states(api_env.seed, proj_ag)
    ag1, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_ag, slug="m-ag1"
    )

    h_ag1 = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_ag,
        ag1.id,
        to_state_id=st_ag["In Progress"],
        from_state_id=st_ag["Todo"],
        sort_rank="10",
        name="tamper_ag1",
        failure_policy="fail_open_warn",
    )
    h_ag1_id = h_ag1.id
    valid_sha_ag1 = h_ag1.manifest_sha256
    c_ag = await client.post(
        "/api/v1/projects/S2M/issues",
        json={"summary": "Manifest check", "state_id": str(st_ag["Todo"])},
    )
    assert c_ag.status_code == 201
    key_ag = c_ag.json()["key"]
    iss_ag_id = uuid.UUID(c_ag.json()["id"])

    # 4a. Tamper manifest BEFORE dispatch -> 422 HOOK_MANIFEST_MISMATCH, no pending hold
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET manifest_sha256 = :bad WHERE id = :id"),
        {"bad": b"\xaa" * 32, "id": h_ag1.id},
    )
    await api_env.seed.commit()

    tr_bad_disp = await client.post(
        f"/api/v1/issues/{key_ag}/transitions", json={"to_state": "In Progress"}
    )
    assert tr_bad_disp.status_code == 422
    assert tr_bad_disp.json()["code"] == "HOOK_MANIFEST_MISMATCH"
    await api_env.seed.rollback()
    iss_ag_row = (
        await api_env.seed.execute(select(Issue).where(Issue.id == iss_ag_id))
    ).scalar_one()
    assert iss_ag_row.pending_transition_exec_id is None
    assert iss_ag_row.state_id == st_ag["Todo"]

    # 4b. Restore valid manifest on h_ag1, dispatch cleanly, then tamper h_ag1 BEFORE record_decision
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET manifest_sha256 = :good WHERE id = :id"),
        {"good": valid_sha_ag1, "id": h_ag1_id},
    )
    await api_env.seed.commit()

    tr_ok_disp = await client.post(
        f"/api/v1/issues/{key_ag}/transitions", json={"to_state": "In Progress"}
    )
    assert tr_ok_disp.status_code == 202
    exec_ag_id = uuid.UUID(tr_ok_disp.json()["execution_id"])

    # Tamper h_ag1 while execution is pending_async
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET manifest_sha256 = :bad WHERE id = :id"),
        {"bad": b"\xbb" * 32, "id": h_ag1_id},
    )
    await api_env.seed.commit()
    api_env.seed.expire_all()

    with pytest.raises(ProblemException) as exc_dec:
        await GateCoordinator.record_decision(
            api_env.seed,
            exec_ag_id,
            h_ag1_id,
            GateDecision(
                decision="approve",
                reason_markdown="Tampered hook approve attempt",
                verdict_sha256=hashlib.sha256(b"tampered-dec").digest(),
                latency_ms=5,
            ),
        )
    assert exc_dec.value.code == "HOOK_MANIFEST_MISMATCH"
    await api_env.seed.commit()

    await api_env.seed.rollback()
    iss_ag_row2 = (
        await api_env.seed.execute(select(Issue).where(Issue.id == iss_ag_id))
    ).scalar_one()
    assert iss_ag_row2.pending_transition_exec_id is None
    assert iss_ag_row2.state_id == st_ag["Todo"]

    # 4c. record_failure on tampered fail_open_warn hook -> MUST fail closed with HOOK_MANIFEST_MISMATCH
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET manifest_sha256 = :good WHERE id = :id"),
        {"good": valid_sha_ag1, "id": h_ag1_id},
    )
    await api_env.seed.commit()

    tr_fail_disp = await client.post(
        f"/api/v1/issues/{key_ag}/transitions", json={"to_state": "In Progress"}
    )
    assert tr_fail_disp.status_code == 202
    exec_fail_id = uuid.UUID(tr_fail_disp.json()["execution_id"])

    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET manifest_sha256 = :bad WHERE id = :id"),
        {"bad": b"\xcc" * 32, "id": h_ag1_id},
    )
    await api_env.seed.commit()
    api_env.seed.expire_all()

    ex_fail = await GateCoordinator.record_failure(
        api_env.seed, exec_fail_id, h_ag1_id, "TRANSIENT_ERROR"
    )
    await api_env.seed.commit()
    assert ex_fail.status == "rejected"
    assert ex_fail.verdict_json is not None
    assert ex_fail.verdict_json["code"] == "HOOK_MANIFEST_MISMATCH"

    # 4d. Sequential chaining skips wrong from_state_id hooks and validates next_hook manifest
    proj_ch = await make_project("S2CH", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    st_ch = await _get_states(api_env.seed, proj_ch)
    ag_c1, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_ch, slug="c-1"
    )
    ag_c2, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_ch, slug="c-2"
    )
    ag_c3, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_ch, slug="c-3"
    )

    # Rank 10: Todo -> In Progress (matches issue)
    hc1 = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_ch,
        ag_c1.id,
        to_state_id=st_ch["In Progress"],
        from_state_id=st_ch["Todo"],
        sort_rank="10",
        name="chain_todo_only",
        failure_policy="fail_open_warn",
    )
    hc1_id = hc1.id
    # Rank 20: Backlog -> In Progress (MUST BE SKIPPED for Todo -> In Progress!)
    hc2_wrong_from = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_ch,
        ag_c2.id,
        to_state_id=st_ch["In Progress"],
        from_state_id=st_ch["Backlog"],
        sort_rank="20",
        name="chain_backlog_only",
    )
    # Rank 30: None -> In Progress (wildcard, matches, will be tampered mid-flight)
    hc3_wild = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_ch,
        ag_c3.id,
        to_state_id=st_ch["In Progress"],
        from_state_id=None,
        sort_rank="30",
        name="chain_wild",
    )

    c_ch = await client.post(
        "/api/v1/projects/S2CH/issues",
        json={"summary": "Chaining filter test", "state_id": str(st_ch["Todo"])},
    )
    assert c_ch.status_code == 201
    key_ch = c_ch.json()["key"]

    # Temporarily disable hc3_wild to verify hc2_wrong_from is NOT chained when hc1 approves
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET is_enabled = FALSE WHERE id = :id"),
        {"id": hc3_wild.id},
    )
    await api_env.seed.commit()

    tr_ch1 = await client.post(
        f"/api/v1/issues/{key_ch}/transitions", json={"to_state": "In Progress"}
    )
    assert tr_ch1.status_code == 202
    exec_ch1_id = uuid.UUID(tr_ch1.json()["execution_id"])

    # Approve hc1 -> MUST commit immediately (hc2_wrong_from skipped!)
    ex_ch1 = await GateCoordinator.record_decision(
        api_env.seed,
        exec_ch1_id,
        hc1.id,
        GateDecision(
            decision="approve",
            reason_markdown="hc1 approved",
            verdict_sha256=hashlib.sha256(b"ch1-ok").digest(),
            latency_ms=5,
        ),
    )
    await api_env.seed.commit()
    assert ex_ch1.status == "approved"

    # Verify hc2_wrong_from never received an invocation
    inv_hc2 = (
        await api_env.seed.execute(
            select(WorkflowHookInvocation).where(
                WorkflowHookInvocation.execution_id == exec_ch1_id,
                WorkflowHookInvocation.hook_id == hc2_wrong_from.id,
            )
        )
    ).scalar_one_or_none()
    assert inv_hc2 is None

    # Same check on record_failure with fail_open_warn: move issue back to Todo, verify hc2 skipped
    await api_env.seed.execute(text("SELECT set_config('app.transition_exec_id', 'bypass', true)"))
    c_ch2 = await client.post(
        "/api/v1/projects/S2CH/issues",
        json={"summary": "Chaining fail_open_warn filter test", "state_id": str(st_ch["Todo"])},
    )
    key_ch2 = c_ch2.json()["key"]
    tr_ch2 = await client.post(
        f"/api/v1/issues/{key_ch2}/transitions", json={"to_state": "In Progress"}
    )
    assert tr_ch2.status_code == 202
    exec_ch2_id = uuid.UUID(tr_ch2.json()["execution_id"])
    ex_ch2 = await GateCoordinator.record_failure(api_env.seed, exec_ch2_id, hc1.id, "TIMEOUT")
    await api_env.seed.commit()
    assert ex_ch2.status == "approved"
    inv_hc2_b = (
        await api_env.seed.execute(
            select(WorkflowHookInvocation).where(
                WorkflowHookInvocation.execution_id == exec_ch2_id,
                WorkflowHookInvocation.hook_id == hc2_wrong_from.id,
            )
        )
    ).scalar_one_or_none()
    assert inv_hc2_b is None

    # Enable hc3_wild, start transition, tamper hc3_wild mid-flight, then approve hc1 -> fails closed
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET is_enabled = TRUE WHERE id = :id"),
        {"id": hc3_wild.id},
    )
    await api_env.seed.commit()
    c_ch3 = await client.post(
        "/api/v1/projects/S2CH/issues",
        json={"summary": "Midflight chain tamper test", "state_id": str(st_ch["Todo"])},
    )
    key_ch3 = c_ch3.json()["key"]
    tr_ch3 = await client.post(
        f"/api/v1/issues/{key_ch3}/transitions", json={"to_state": "In Progress"}
    )
    assert tr_ch3.status_code == 202
    exec_ch3_id = uuid.UUID(tr_ch3.json()["execution_id"])

    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET manifest_sha256 = :bad WHERE id = :id"),
        {"bad": b"\xdd" * 32, "id": hc3_wild.id},
    )
    await api_env.seed.commit()
    api_env.seed.expire_all()

    with pytest.raises(ProblemException) as exc_mid:
        await GateCoordinator.record_decision(
            api_env.seed,
            exec_ch3_id,
            hc1_id,
            GateDecision(
                decision="approve",
                reason_markdown="hc1 approved before tampered hc3",
                verdict_sha256=hashlib.sha256(b"ch3-ok").digest(),
                latency_ms=5,
            ),
        )
    assert exc_mid.value.code == "HOOK_MANIFEST_MISMATCH"
    await api_env.seed.rollback()
    assert backlog_id != in_prog_id
    monkeypatch.undo()


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_03_environment_and_mode_compatibility_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Hookless, WorkflowGateHook, composite ETag, and agent-scoped modes remain compatible."""
    admin = await make_user("s3_admin", workspace_role="WORKSPACE_ADMIN")
    dev = await make_user("s3_dev")
    proj_hookless = await make_project(
        "S3H", created_by=admin, roles={admin: "PROJECT_ADMIN", dev: "MEMBER"}
    )
    del proj_hookless

    # 3a. Hookless begin_work with use_workpad=False (comment mode)
    client_dev = as_principal(dev, scopes=("session", "agent:write"))
    c1 = await client_dev.post(
        "/api/v1/projects/S3H/issues",
        json={"summary": "Hookless comment mode", "description_markdown": "Body"},
    )
    assert c1.status_code == 201
    key1 = c1.json()["key"]
    bw_comment = await client_dev.post(
        f"/api/v1/issues/{key1}/begin-work",
        json={"plan_markdown": "Comment plan", "use_workpad": False},
    )
    assert bw_comment.status_code == 200, bw_comment.text
    assert "#c-" in bw_comment.json()["comment_ref"]

    # 3b. Hookless begin_work with custom WorkflowGateHook hold
    class _HoldHook(WorkflowGateHook):
        async def evaluate_transition(
            self,
            session: Any,
            caller: Any,
            issue: Any,
            from_state: Any,
            to_state: Any,
            verification_proof: Any = None,
        ) -> GateHoldResult | None:
            return GateHoldResult(
                execution_id=uuid.uuid4(),
                active_agent="custom-gate",
                from_state=from_state.name,
                to_state=to_state.name,
            )

    c2 = await client_dev.post(
        "/api/v1/projects/S3H/issues",
        json={"summary": "Custom gate hook", "description_markdown": "Body"},
    )
    key2 = c2.json()["key"]
    set_workflow_gate_hook(_HoldHook())
    try:
        bw_hold = await client_dev.post(
            f"/api/v1/issues/{key2}/begin-work",
            json={"plan_markdown": "Hold plan"},
        )
        assert bw_hold.status_code == 202
        assert bw_hold.json()["active_agent"] == "custom-gate"
    finally:
        set_workflow_gate_hook(None)

    # 3c. Hooked begin_work with composite If-Match ETag (must not false-412 after assignee/cycle)
    proj_hooked = await make_project(
        "S3K", created_by=admin, roles={admin: "PROJECT_ADMIN", dev: "MEMBER"}
    )
    states_k = await _get_states(api_env.seed, proj_hooked)
    ok_wasm = make_wat_bytes('{"allowed": true}')
    ok_sha = await register_wasm_module(
        api_env.seed, api_env.workspace_id, proj_hooked, admin.id, ok_wasm, "ok_etag.wasm"
    )
    await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_hooked,
        admin.id,
        to_state_id=states_k["In Progress"],
        from_state_id=None,
        sort_rank="10",
        name="ok_etag",
        hook_kind="sync_validator",
        wasm_module_sha256=ok_sha,
    )
    c3 = await client_dev.post(
        "/api/v1/projects/S3K/issues",
        json={"summary": "Composite ETag hooked begin_work", "description_markdown": "Body"},
    )
    assert c3.status_code == 201
    key3 = c3.json()["key"]
    composite_etag = c3.headers["etag"]

    bw_etag = await client_dev.post(
        f"/api/v1/issues/{key3}/begin-work",
        json={"plan_markdown": "Plan with composite ETag"},
        headers={"if-match": composite_etag},
    )
    assert bw_etag.status_code == 200, bw_etag.text
    assert bw_etag.json()["to_state"]["name"] == "In Progress"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


async def test_04_resource_concurrency_and_boundary_limits(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boundary checks: mismatched source state, disabled agent_interceptor, and sync budget."""
    admin = await make_user("s4_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("S4B", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)
    backlog_id = states["Backlog"]
    in_prog_id = states["In Progress"]
    done_id = states["Done"]

    # 4a. Disabled agent_interceptor on Done does NOT waive verification_proof requirement
    ag_dis, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="ag-dis"
    )
    h_dis = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        ag_dis.id,
        to_state_id=done_id,
        from_state_id=None,
        sort_rank="10",
        name="disabled_ag",
    )
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET is_enabled = FALSE WHERE id = :id"),
        {"id": h_dis.id},
    )
    await api_env.seed.commit()

    # 4b. Agent interceptor scoped to Backlog -> Done does NOT waive proof for In Progress -> Done
    await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        ag_dis.id,
        to_state_id=done_id,
        from_state_id=backlog_id,
        sort_rank="20",
        name="backlog_only_ag",
    )

    c1 = await client.post(
        "/api/v1/projects/S4B/issues",
        json={
            "summary": "Boundary proof check",
            "description_markdown": "Body",
            "state_id": str(in_prog_id),
        },
    )
    assert c1.status_code == 201
    key1 = c1.json()["key"]

    cw_bad = await client.post(
        f"/api/v1/issues/{key1}/complete-work",
        json={"summary_markdown": _make_valid_report()},
    )
    assert cw_bad.status_code == 422, cw_bad.text
    assert cw_bad.json()["code"] == "QA_VERDICT_NOT_READY"

    # 4c. Sync hook budget exceeded with fail_open_warn: allowed on In Progress, rejected on Done
    ok_wasm = make_wat_bytes('{"allowed": true}')
    ok_sha = await register_wasm_module(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, ok_wasm, "budget.wasm"
    )
    await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=in_prog_id,
        from_state_id=None,
        sort_rank="10",
        name="budget_in_prog",
        hook_kind="sync_validator",
        wasm_module_sha256=ok_sha,
        fail_mode="fail_open_warn",
    )
    await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=done_id,
        from_state_id=None,
        sort_rank="10",
        name="budget_done",
        hook_kind="sync_validator",
        wasm_module_sha256=ok_sha,
        fail_mode="fail_open_warn",
    )
    monkeypatch.setattr("kanban.workflows.engine.SYNC_TOTAL_BUDGET_MS", 0.0)
    monkeypatch.setattr(TierAWasmRunner, "run_sync", lambda *_a, **_kw: b'{"allowed": true}')

    c2 = await client.post(
        "/api/v1/projects/S4B/issues",
        json={"summary": "Budget boundary", "state_id": str(backlog_id)},
    )
    key2 = c2.json()["key"]

    tr_ip = await client.post(
        f"/api/v1/issues/{key2}/transitions", json={"to_state": "In Progress"}
    )
    assert tr_ip.status_code == 200, tr_ip.text

    tr_dn = await client.post(f"/api/v1/issues/{key2}/transitions", json={"to_state": "Done"})
    assert tr_dn.status_code == 422, tr_dn.text
    assert tr_dn.json()["code"] == "SYNC_HOOK_BUDGET_EXCEEDED"

    # 4d. Empty manifest_sha256 on hook fails _is_valid_hook_manifest fail-closed
    assert _is_valid_hook_manifest(cast("Any", SimpleNamespace(manifest_sha256=b""))) is False


async def test_05_workflow_service_and_engine_edge_branches(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover workflow_service validation/breaker guards and engine deterministic/fail-open paths."""
    # _pick_started_state branches
    assert _pick_started_state([]) is None
    st_idea: Any = SimpleNamespace(name="Crazy Ideas", is_default=False)
    st_ip: Any = SimpleNamespace(name="In Progress", is_default=False)
    st_def: Any = SimpleNamespace(name="Active", is_default=True)
    st_rev: Any = SimpleNamespace(name="Review", is_default=False)
    st_ideas: Any = SimpleNamespace(name="Ideas", is_default=False)
    assert _pick_started_state([st_idea, st_ip, st_def]) is st_def
    assert _pick_started_state([st_idea, st_ip]) is st_ip
    assert _pick_started_state([st_idea, st_rev]) is st_rev
    assert _pick_started_state([st_idea, st_ideas]) is st_idea

    admin = await make_user("s5_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("S5E", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)
    todo_id = states["Todo"]
    in_prog_id = states["In Progress"]

    c_resp = await client.post(
        "/api/v1/projects/S5E/issues",
        json={"summary": "Edge branches", "state_id": str(todo_id)},
    )
    assert c_resp.status_code == 201
    key = c_resp.json()["key"]
    iss_id = uuid.UUID(c_resp.json()["id"])

    # Bump fencing_token and set rework_tripped_at
    await api_env.seed.execute(
        text("UPDATE issues SET fencing_token = 5, rework_tripped_at = now() WHERE id = :id"),
        {"id": iss_id},
    )
    await api_env.seed.commit()

    agent_ctx = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("agent:write",),
    )
    await api_env.seed.execute(
        text("SELECT set_config('app.principal_id', :pid, false)"),
        {"pid": str(admin.id)},
    )

    with pytest.raises(ProblemException) as e_fence:
        await begin_work(api_env.seed, agent_ctx, key, "Plan", fencing_token=1)
    assert e_fence.value.code == "FENCING_TOKEN_STALE"
    await api_env.seed.rollback()

    await api_env.seed.execute(
        text("SELECT set_config('app.principal_id', :pid, false)"),
        {"pid": str(admin.id)},
    )
    with pytest.raises(ProblemException) as e_bw_brk:
        await begin_work(api_env.seed, agent_ctx, key, "Plan")
    assert e_bw_brk.value.code == "REWORK_LOOP_LIMIT_EXCEEDED"
    await api_env.seed.rollback()

    with pytest.raises(ProblemException) as e_tr_brk:
        await transition_ticket(api_env.seed, agent_ctx, key, "In Progress")
    assert e_tr_brk.value.code == "REWORK_LOOP_LIMIT_EXCEEDED"

    with pytest.raises(ProblemException) as e_cw_brk:
        await complete_work(api_env.seed, agent_ctx, key, "Done")
    assert e_cw_brk.value.code == "REWORK_LOOP_LIMIT_EXCEEDED"
    await api_env.seed.rollback()

    # Clear rework_tripped_at and test plan/comment/summary validation errors
    await api_env.seed.execute(
        text("UPDATE issues SET rework_tripped_at = NULL WHERE id = :id"),
        {"id": iss_id},
    )
    await api_env.seed.commit()

    await api_env.seed.execute(
        text("SELECT set_config('app.principal_id', :pid, false)"),
        {"pid": str(admin.id)},
    )
    with pytest.raises(ProblemException) as e_plan:
        await begin_work(api_env.seed, agent_ctx, key, "x" * 65537)
    assert e_plan.value.code == "VALIDATION_FAILED"
    await api_env.seed.rollback()

    with pytest.raises(ProblemException) as e_comm:
        await transition_ticket(
            api_env.seed,
            agent_ctx,
            key,
            "In Progress",
            comment_markdown="x" * 65537,
        )
    assert e_comm.value.code == "VALIDATION_FAILED"

    with pytest.raises(ProblemException) as e_surr:
        await complete_work(api_env.seed, agent_ctx, key, "Bad \ud800")
    assert e_surr.value.code == "VALIDATION_FAILED"

    with pytest.raises(ProblemException) as e_sum_len:
        await complete_work(api_env.seed, agent_ctx, key, "x" * 65537)
    assert e_sum_len.value.code == "VALIDATION_FAILED"
    await api_env.seed.rollback()

    # Deterministic gate missing-proof & manifest mismatch paths in TransitionEngine
    for kind in ("commit_signature", "slsa_provenance", "ci_check_run"):
        hk = await create_hook(
            api_env.seed,
            api_env.workspace_id,
            proj_id,
            admin.id,
            to_state_id=in_prog_id,
            from_state_id=None,
            sort_rank="10",
            name=f"det_{kind}",
            hook_kind=kind,
        )
        hk_id = hk.id
        r_det = await client.post(
            f"/api/v1/issues/{key}/transitions", json={"to_state": "In Progress"}
        )
        assert r_det.status_code == 409
        assert r_det.json()["code"] == "PROVENANCE_ATTESTATION_FAILED"

        # Tamper manifest on deterministic hook -> 422 HOOK_MANIFEST_MISMATCH
        await api_env.seed.execute(
            text("UPDATE workflow_transition_hooks SET manifest_sha256 = :bad WHERE id = :id"),
            {"bad": b"\xee" * 32, "id": hk_id},
        )
        await api_env.seed.commit()
        r_tamper = await client.post(
            f"/api/v1/issues/{key}/transitions", json={"to_state": "In Progress"}
        )
        assert r_tamper.status_code == 422
        assert r_tamper.json()["code"] == "HOOK_MANIFEST_MISMATCH"

        await api_env.seed.execute(
            text("UPDATE workflow_transition_hooks SET is_enabled = FALSE WHERE id = :id"),
            {"id": hk_id},
        )
        await api_env.seed.commit()

    # Sync hook fail_open_warn paths on non-completed state (In Progress):
    # missing wasm, non-dict JSON, missing decision field, generic RuntimeError
    missing_h = await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=in_prog_id,
        from_state_id=None,
        sort_rank="10",
        name="fo_missing_wasm",
        hook_kind="sync_validator",
        wasm_module_sha256=hashlib.sha256(b"missing-s5").digest(),
        fail_mode="fail_open_warn",
    )
    missing_h_id = missing_h.id
    ok_wasm = make_wat_bytes('{"allowed": true}')
    ok_sha = await register_wasm_module(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, ok_wasm, "fo_ok.wasm"
    )
    fo_h = await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=in_prog_id,
        from_state_id=None,
        sort_rank="20",
        name="fo_bad_out",
        hook_kind="sync_validator",
        wasm_module_sha256=ok_sha,
        fail_mode="fail_open_warn",
    )
    fo_h_id = fo_h.id

    # First hook missing wasm (continue), second hook non-dict output (continue) -> 200 approved
    monkeypatch.setattr(TierAWasmRunner, "run_sync", lambda *_a, **_kw: b"[1, 2, 3]")
    r_fo1 = await client.post(f"/api/v1/issues/{key}/transitions", json={"to_state": "In Progress"})
    assert r_fo1.status_code == 200, r_fo1.text

    # Disable missing_h, test missing decision field under fail_open_warn -> 200
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET is_enabled = FALSE WHERE id = :id"),
        {"id": missing_h_id},
    )
    await api_env.seed.commit()
    monkeypatch.setattr(TierAWasmRunner, "run_sync", lambda *_a, **_kw: b'{"other": 1}')
    c2_resp = await client.post(
        "/api/v1/projects/S5E/issues",
        json={"summary": "Edge 2", "state_id": str(todo_id)},
    )
    key2 = c2_resp.json()["key"]
    r_fo2 = await client.post(
        f"/api/v1/issues/{key2}/transitions", json={"to_state": "In Progress"}
    )
    assert r_fo2.status_code == 200, r_fo2.text

    # Disable fo_h so no leftover hooks affect anything
    await api_env.seed.execute(
        text("UPDATE workflow_transition_hooks SET is_enabled = FALSE WHERE id = :id"),
        {"id": fo_h_id},
    )
    await api_env.seed.commit()
