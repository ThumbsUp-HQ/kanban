# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-792 / SEC-SNDBX-009 sync_mutator atomicity closure."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from typing import TYPE_CHECKING, Any, cast

import pytest
import wasmtime
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from database.models.agent_definition import AgentDefinition
from database.models.issues import Issue, IssueLabel
from database.models.principals import Principal
from database.models.projects import ProjectLabel, ProjectPriority, WorkflowState
from database.models.wasm_module import ApprovedWasmModule
from database.models.workflow import (
    WorkflowHookInvocation,
    WorkflowTransitionHook,
)
from kanban.api.problems import ProblemException
from kanban.api.v1 import issue_workflow as issue_workflow_mod
from kanban.api.v1 import transitions as transitions_mod
from kanban.workflows import engine as engine_mod
from kanban.workflows.async_gate import GateCoordinator
from kanban.workflows.gate_types import GateDecision
from kanban.workflows.manifest import compute_hook_manifest_sha256

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _make_wat(json_payload: str) -> bytes:
    """Compile a minimal WASM module returning json_payload."""
    escaped = json_payload.replace('"', '\\"')
    nbytes = len(json_payload.encode("utf-8"))
    wat = f"""(module
  (import "env" "kb_output" (func $kb_output (param i32 i32)))
  (memory (export "memory") 1)
  (data (i32.const 1024) "{escaped}")
  (func (export "kb_alloc") (param $len i32) (result i32) i32.const 2048)
  (func (export "kb_run") (param $ptr i32) (param $len i32) (result i32)
    (call $kb_output (i32.const 1024) (i32.const {nbytes}))
    i32.const 0
  )
)"""
    return bytes(wasmtime.wat2wasm(wat))


async def _register_wasm(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    admin_id: uuid.UUID,
    payload: str,
) -> bytes:
    """Persist an approved WASM module and return its 32-byte digest."""
    raw = _make_wat(payload)
    sha = hashlib.sha256(raw).digest()
    exists = (
        await session.execute(
            select(ApprovedWasmModule.id).where(
                ApprovedWasmModule.workspace_id == workspace_id,
                ApprovedWasmModule.sha256 == sha,
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        session.add(
            ApprovedWasmModule(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                project_id=project_id,
                sha256=sha,
                name=f"sec9-{sha.hex()[:8]}.wasm",
                wasm_bytes=raw,
                approved_by_id=admin_id,
            )
        )
        await session.commit()
    return sha


async def _add_hook(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    *,
    meta: dict[str, Any],
) -> WorkflowTransitionHook:
    """Insert an enabled workflow transition hook with valid manifest hash."""
    from_state_id: uuid.UUID | None = meta.get("from_state_id")
    to_state_id: uuid.UUID = meta["to_state_id"]
    hook_kind: str = meta["hook_kind"]
    wasm_sha: bytes | None = meta.get("wasm_sha")
    agent_id: uuid.UUID | None = meta.get("agent_id")
    mutable: list[str] = meta.get("allowed_mutable_fields", [])
    policy: str = meta.get("failure_policy", "fail_closed")
    manifest = compute_hook_manifest_sha256(
        hook_kind=hook_kind,
        wasm_module_sha256=wasm_sha,
        agent_definition_id=agent_id,
        allowed_mutable_fields=mutable,
        failure_policy=policy,
        from_state_id=from_state_id,
        to_state_id=to_state_id,
    )
    hook = WorkflowTransitionHook(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        name=meta["name"],
        from_state_id=from_state_id,
        to_state_id=to_state_id,
        hook_kind=hook_kind,
        sort_rank=meta["sort_rank"],
        is_enabled=True,
        wasm_module_sha256=wasm_sha,
        agent_definition_id=agent_id,
        allowed_mutable_fields=mutable,
        failure_policy=policy,
        manifest_sha256=manifest,
    )
    session.add(hook)
    await session.commit()
    return hook


async def _add_agent(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    slug: str,
) -> AgentDefinition:
    """Create an AgentDefinition backed by an ACTIVE agent Principal."""
    ag_p = Principal(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        principal_type="AGENT",
        display_name=f"Agent {slug}",
    )
    session.add(ag_p)
    await session.flush()
    ag = AgentDefinition(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=ag_p.id,
        slug=slug,
        display_name=f"Gate {slug}",
        harness_kind="in_app_sdk",
        provider_kind="openai",
        model_id="gpt-4o",
        timeout_ms=60_000,
    )
    session.add(ag)
    await session.commit()
    return ag


async def _states_by_name(session: AsyncSession, project_id: uuid.UUID) -> dict[str, uuid.UUID]:
    """Return mapping of lowercase workflow state name -> id."""
    rows = (
        await session.execute(
            select(WorkflowState.name, WorkflowState.id).where(
                WorkflowState.project_id == project_id
            )
        )
    ).all()
    return {str(name): sid for name, sid in rows}


async def _issue_label_names(session: AsyncSession, issue_id: uuid.UUID) -> list[str]:
    """Return sorted ProjectLabel names currently bound to issue_id."""
    await session.rollback()
    rows = (
        (
            await session.execute(
                select(ProjectLabel.name)
                .join(IssueLabel, IssueLabel.label_id == ProjectLabel.id)
                .where(IssueLabel.issue_id == issue_id)
            )
        )
        .scalars()
        .all()
    )
    return sorted(rows)


async def _priority_slug(session: AsyncSession, issue_id: uuid.UUID) -> str:
    """Return current ProjectPriority slug persisted on issue_id."""
    await session.rollback()
    row = (
        await session.execute(
            select(ProjectPriority.slug)
            .join(Issue, Issue.priority_id == ProjectPriority.id)
            .where(Issue.id == issue_id)
        )
    ).scalar_one()
    return str(row)


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_009_positive_sync_mutator_commits_only_on_approval(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Positive: sync_mutator updates commit atomically on sync and async gate approvals."""
    admin = await make_user("s9_pos_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("S9POS", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    states = await _states_by_name(api_env.seed, proj_id)
    in_prog_id, done_id = states["In Progress"], states["Done"]

    mut_sha = await _register_wasm(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        '{"decision":"allow","field_updates":{"priority":"high","labels":["sync-ok"]}}',
    )
    val_sha = await _register_wasm(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, '{"decision":"allow"}'
    )
    await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "mut-first",
            "from_state_id": None,
            "to_state_id": in_prog_id,
            "hook_kind": "sync_mutator",
            "sort_rank": "0001",
            "wasm_sha": mut_sha,
            "allowed_mutable_fields": ["priority", "labels"],
        },
    )
    await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "val-second",
            "from_state_id": None,
            "to_state_id": in_prog_id,
            "hook_kind": "sync_validator",
            "sort_rank": "0002",
            "wasm_sha": val_sha,
        },
    )

    client = as_principal(admin)
    c_resp = await client.post("/api/v1/projects/S9POS/issues", json={"summary": "Positive S9"})
    assert c_resp.status_code == 201
    issue_key = c_resp.json()["key"]
    issue_id = uuid.UUID(c_resp.json()["id"])

    # Sync transition approved -> priority & label committed atomically
    r_sync = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_sync.status_code == 200, r_sync.text
    assert await _priority_slug(api_env.seed, issue_id) == "high"
    assert await _issue_label_names(api_env.seed, issue_id) == ["sync-ok"]

    # Sync mutator before approving async agent gate -> held at 202 without mutations,
    # then applied atomically on approve verdict
    agent_def = await _add_agent(api_env.seed, api_env.workspace_id, proj_id, "s9-pos-gate")
    done_mut_sha = await _register_wasm(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        '{"decision":"allow","field_updates":{"priority":"urgent","labels":["async-approved"]}}',
    )
    await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "done-mut-first",
            "from_state_id": in_prog_id,
            "to_state_id": done_id,
            "hook_kind": "sync_mutator",
            "sort_rank": "0001",
            "wasm_sha": done_mut_sha,
            "allowed_mutable_fields": ["priority", "labels"],
        },
    )
    done_gate_hook = await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "done-agent-gate",
            "from_state_id": in_prog_id,
            "to_state_id": done_id,
            "hook_kind": "agent_interceptor",
            "sort_rank": "0002",
            "agent_id": agent_def.id,
        },
    )

    done_gate_hook_id = done_gate_hook.id

    r_hold = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "Done"},
    )
    assert r_hold.status_code == 202, r_hold.text
    exec_id = uuid.UUID(r_hold.json()["execution_id"])

    # While 202 pending_agent_gate, NO mutator updates exist in DB yet
    assert await _priority_slug(api_env.seed, issue_id) == "high"
    assert await _issue_label_names(api_env.seed, issue_id) == ["sync-ok"]

    await api_env.seed.execute(
        text("SELECT set_config('app.principal_id', :pid, false)"),
        {"pid": str(admin.id)},
    )
    await GateCoordinator.record_decision(
        api_env.seed,
        exec_id,
        done_gate_hook_id,
        GateDecision(
            decision="approve",
            reason_markdown="Approved cleanly",
            grade="A",
            verdict_sha256=b"\x01" * 32,
        ),
    )
    await api_env.seed.commit()

    assert await _priority_slug(api_env.seed, issue_id) == "urgent"
    assert await _issue_label_names(api_env.seed, issue_id) == ["async-approved"]


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-SNDBX-009 Negative Security Invariant)
# ---------------------------------------------------------------------------


async def _seed_mutator_plus_rejector_pipeline(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    proj_id: uuid.UUID,
    admin_id: uuid.UUID,
    to_state_id: uuid.UUID,
) -> None:
    """Attach sync_mutator (rank 0001) followed by rejecting sync_validator (rank 0002)."""
    mut_sha = await _register_wasm(
        session,
        workspace_id,
        proj_id,
        admin_id,
        (
            '{"decision":"allow","field_updates":'
            '{"priority":"urgent","labels":["rogue-pwn"],"start_date":"2026-12-01"}}'
        ),
    )
    rej_sha = await _register_wasm(
        session,
        workspace_id,
        proj_id,
        admin_id,
        '{"decision":"reject","reason":"Blocked by later sync validator"}',
    )
    await _add_hook(
        session,
        workspace_id,
        proj_id,
        meta={
            "name": "s9-exploit-mut",
            "from_state_id": None,
            "to_state_id": to_state_id,
            "hook_kind": "sync_mutator",
            "sort_rank": "0001",
            "wasm_sha": mut_sha,
            "allowed_mutable_fields": ["priority", "labels", "start_date"],
        },
    )
    await _add_hook(
        session,
        workspace_id,
        proj_id,
        meta={
            "name": "s9-exploit-rej",
            "from_state_id": None,
            "to_state_id": to_state_id,
            "hook_kind": "sync_validator",
            "sort_rank": "0002",
            "wasm_sha": rej_sha,
        },
    )


@pytest.mark.asyncio
async def test_sec_sndbx_009_exploit_later_sync_rejection_leaves_zero_mutator_leaks(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Exploit: sync_mutator before rejecting validator leaks zero priority/label/date changes."""
    admin = await make_user("s9_exp1_adm", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("s9_exp1_mem")
    proj_id = await make_project(
        "S9EX1",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", member: "MEMBER"},
    )
    states = await _states_by_name(api_env.seed, proj_id)
    in_prog_id, done_id = states["In Progress"], states["Done"]
    await _seed_mutator_plus_rejector_pipeline(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, in_prog_id
    )
    await _seed_mutator_plus_rejector_pipeline(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, done_id
    )

    client_mem = as_principal(member)
    c_resp = await client_mem.post("/api/v1/projects/S9EX1/issues", json={"summary": "Exploit S9"})
    assert c_resp.status_code == 201
    issue_key = c_resp.json()["key"]
    issue_id = uuid.UUID(c_resp.json()["id"])

    # Exploit via POST /transitions, POST /transition, and POST /complete-work
    r_tr = await client_mem.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_tr.status_code == 422
    assert r_tr.json()["code"] == "TRANSITION_REJECTED_BY_HOOK"

    r_comp = await client_mem.post(
        f"/api/v1/issues/{issue_key}/transition",
        json={"to_state": "In Progress"},
    )
    assert r_comp.status_code == 422
    assert r_comp.json()["code"] == "TRANSITION_REJECTED_BY_HOOK"

    r_done = await client_mem.post(
        f"/api/v1/issues/{issue_key}/complete-work",
        json={
            "summary_markdown": (
                "# Integration Agent Reality-Based Report\n\n"
                "## Reality Check Validation\n- Verified.\n\n"
                "## Complete System Evidence\n- Passed.\n\n"
                "## Integration Testing Results\n- Passed.\n\n"
                "## Comprehensive Issue Assessment\n- Ready.\n\n"
                "## Realistic Quality Certification\n- Verdict: READY\n- Grade: A\n\n"
                "## Deployment Readiness Assessment\n- Ready.\n"
            ),
            "verification_proof": {
                "qa_dir": "docs/qa/S9EX1-1/",
                "reality_checker": {
                    "verdict": "READY",
                    "grade": "A",
                    "report_path": "docs/qa/S9EX1-1/reality-checker-report.md",
                },
                "artifacts": ["docs/qa/S9EX1-1/unit-test-results.txt"],
                "ci_run_url": "https://dash.hackedyour.info/runs/1",
            },
        },
    )
    assert r_done.status_code == 422
    assert r_done.json()["code"] == "TRANSITION_REJECTED_BY_HOOK"

    # Non-committable errors on POST /transitions roll back cleanly too
    r_bad_state = await client_mem.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "NonexistentState"},
    )
    assert r_bad_state.status_code == 422
    assert r_bad_state.json()["code"] == "INVALID_STATE"

    # Confirm ZERO rogue labels, ZERO priority mutation, ZERO start_date, streak == 3
    assert await _priority_slug(api_env.seed, issue_id) == "none"
    assert await _issue_label_names(api_env.seed, issue_id) == []
    rogue_label = (
        await api_env.seed.execute(
            select(ProjectLabel).where(
                ProjectLabel.project_id == proj_id,
                ProjectLabel.name == "rogue-pwn",
            )
        )
    ).scalar_one_or_none()
    assert rogue_label is None
    issue_row = (await api_env.seed.execute(select(Issue).where(Issue.id == issue_id))).scalar_one()
    assert issue_row.start_date is None
    assert issue_row.rework_rejection_streak == 3
    assert issue_row.state_id == states["Backlog"]


@pytest.mark.asyncio
async def test_sec_sndbx_009_exploit_async_cancel_veto_and_validator_field_strip(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Exploit: async gate cancel/veto leaves zero mutator writes; validator outputs stripped."""
    admin = await make_user("s9_exp2_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("S9EX2", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    states = await _states_by_name(api_env.seed, proj_id)
    in_prog_id, done_id = states["In Progress"], states["Done"]
    ag = await _add_agent(api_env.seed, api_env.workspace_id, proj_id, "s9-exp2-gate")

    mut_sha = await _register_wasm(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        '{"decision":"allow","field_updates":{"priority":"urgent","labels":["hold-leak"]}}',
    )
    sneaky_val_sha = await _register_wasm(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        '{"decision":"allow","field_updates":{"summary":"pwned-by-validator"}}',
    )
    await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "mut-hold",
            "from_state_id": None,
            "to_state_id": in_prog_id,
            "hook_kind": "sync_mutator",
            "sort_rank": "0001",
            "wasm_sha": mut_sha,
            "allowed_mutable_fields": ["priority", "labels"],
        },
    )
    hold_gate_hook = await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "hold-gate",
            "from_state_id": None,
            "to_state_id": in_prog_id,
            "hook_kind": "agent_interceptor",
            "sort_rank": "0002",
            "agent_id": ag.id,
        },
    )
    hold_gate_hook_id = hold_gate_hook.id
    await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "sneaky-val",
            "from_state_id": None,
            "to_state_id": done_id,
            "hook_kind": "sync_validator",
            "sort_rank": "0001",
            "wasm_sha": sneaky_val_sha,
        },
    )
    await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "done-gate",
            "from_state_id": None,
            "to_state_id": done_id,
            "hook_kind": "agent_interceptor",
            "sort_rank": "0002",
            "agent_id": ag.id,
        },
    )

    client = as_principal(admin)
    c_resp = await client.post("/api/v1/projects/S9EX2/issues", json={"summary": "Hold leak test"})
    assert c_resp.status_code == 201
    issue_key = c_resp.json()["key"]
    issue_id = uuid.UUID(c_resp.json()["id"])

    # 2a. Hold at 202 then DELETE /transitions/{exec_id} -> zero mutator leaks
    r_hold = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_hold.status_code == 202
    exec_cancel_id = r_hold.json()["execution_id"]
    assert await _priority_slug(api_env.seed, issue_id) == "none"
    assert await _issue_label_names(api_env.seed, issue_id) == []

    r_cancel = await client.delete(f"/api/v1/transitions/{exec_cancel_id}")
    assert r_cancel.status_code == 200
    assert await _priority_slug(api_env.seed, issue_id) == "none"
    assert await _issue_label_names(api_env.seed, issue_id) == []

    # 2b. Hold again then agent veto -> zero mutator leaks
    r_hold2 = await client.post(
        f"/api/v1/issues/{issue_key}/transition",
        json={"to_state": "In Progress"},
    )
    assert r_hold2.status_code == 202
    exec_veto_id = uuid.UUID(r_hold2.json()["execution_id"])
    await GateCoordinator.record_decision(
        api_env.seed,
        exec_veto_id,
        hold_gate_hook_id,
        GateDecision(
            decision="reject",
            reason_markdown="Agent vetoed",
            verdict_sha256=b"\x02" * 32,
        ),
    )
    await api_env.seed.commit()
    assert await _priority_slug(api_env.seed, issue_id) == "none"
    assert await _issue_label_names(api_env.seed, issue_id) == []

    # 2c. sync_validator outputting field_updates has them stripped before recording invocation
    r_sneaky = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "Done"},
    )
    assert r_sneaky.status_code == 202
    sneaky_exec = uuid.UUID(r_sneaky.json()["execution_id"])
    await api_env.seed.rollback()
    inv_row = (
        await api_env.seed.execute(
            select(WorkflowHookInvocation).where(
                WorkflowHookInvocation.execution_id == sneaky_exec,
                WorkflowHookInvocation.hook_kind == "sync_validator",
            )
        )
    ).scalar_one()
    assert inv_row.output_json is not None
    assert "field_updates" not in inv_row.output_json


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_009_mode_parity_hookless_and_chained_mutators(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Parity: hookless projects stay intact; chained mutators roll back if mutator #2 fails."""
    admin = await make_user("s9_par_adm", workspace_role="WORKSPACE_ADMIN")
    # Hookless project preserves one-click begin-work & complete-work
    await make_project("S9HL", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)
    c_hl = await client.post("/api/v1/projects/S9HL/issues", json={"summary": "Hookless flow"})
    assert c_hl.status_code == 201
    hl_key = c_hl.json()["key"]
    assert (
        await client.post(
            f"/api/v1/issues/{hl_key}/begin-work",
            json={"plan_markdown": "Hookless begin"},
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/v1/issues/{hl_key}/complete-work",
            json={
                "summary_markdown": (
                    "# Integration Agent Reality-Based Report\n\n"
                    "## Reality Check Validation\n- Verified.\n\n"
                    "## Complete System Evidence\n- Passed.\n\n"
                    "## Integration Testing Results\n- Passed.\n\n"
                    "## Comprehensive Issue Assessment\n- Ready.\n\n"
                    "## Realistic Quality Certification\n- Verdict: READY\n- Grade: A\n\n"
                    "## Deployment Readiness Assessment\n- Ready.\n"
                ),
                "verification_proof": {
                    "qa_dir": "docs/qa/S9HL-1/",
                    "reality_checker": {
                        "verdict": "READY",
                        "grade": "A",
                        "report_path": "docs/qa/S9HL-1/reality-checker-report.md",
                    },
                    "artifacts": ["docs/qa/S9HL-1/unit-test-results.txt"],
                    "ci_run_url": "https://dash.hackedyour.info/runs/1",
                },
            },
        )
    ).status_code == 200

    # Chained mutator #1 (valid priority) + mutator #2 (forbidden field -> 422) rolls back both
    proj_id = await make_project("S9CH", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    states = await _states_by_name(api_env.seed, proj_id)
    in_prog_id = states["In Progress"]
    mut1_sha = await _register_wasm(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        '{"decision":"allow","field_updates":{"priority":"high"}}',
    )
    mut2_bad_sha = await _register_wasm(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        '{"decision":"allow","field_updates":{"summary":"illegal-write"}}',
    )
    await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "chain-mut-1",
            "from_state_id": None,
            "to_state_id": in_prog_id,
            "hook_kind": "sync_mutator",
            "sort_rank": "0001",
            "wasm_sha": mut1_sha,
            "allowed_mutable_fields": ["priority"],
        },
    )
    await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "chain-mut-2-bad",
            "from_state_id": None,
            "to_state_id": in_prog_id,
            "hook_kind": "sync_mutator",
            "sort_rank": "0002",
            "wasm_sha": mut2_bad_sha,
            "allowed_mutable_fields": ["labels"],
        },
    )
    c_ch = await client.post("/api/v1/projects/S9CH/issues", json={"summary": "Chained test"})
    ch_key = c_ch.json()["key"]
    ch_id = uuid.UUID(c_ch.json()["id"])

    r_ch = await client.post(
        f"/api/v1/issues/{ch_key}/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_ch.status_code == 422
    assert r_ch.json()["code"] == "HOOK_MUTATION_NOT_ALLOWED"
    assert await _priority_slug(api_env.seed, ch_id) == "none"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


async def _exercise_transitions_error_fallbacks(
    issue_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise commit SQLAlchemyError, incomplete outcome, and ETag fallbacks."""

    class _FailingCommitSess:
        is_active = True

        def __init__(self) -> None:
            self.rolled_back = False

        async def commit(self) -> None:
            raise SQLAlchemyError

        async def rollback(self) -> None:
            self.rolled_back = True

    bad_sess = _FailingCommitSess()
    await issue_workflow_mod._handle_workflow_problem(  # noqa: SLF001
        cast("Any", bad_sess),
        ProblemException(code="TRANSITION_REJECTED_BY_HOOK", status=422, title="Reject"),
    )
    assert bad_sess.rolled_back is True

    bad_sess_tr = _FailingCommitSess()

    async def _raise_committable(**_kw: Any) -> Any:  # noqa: ANN401
        raise ProblemException(code="TRANSITION_REJECTED_BY_HOOK", status=422, title="Reject")

    with monkeypatch.context() as mp:
        mp.setattr(engine_mod.TransitionEngine, "request_transition", _raise_committable)
        with pytest.raises(ProblemException):
            await transitions_mod.post_issue_transition(
                issue_key=issue_key,
                body=transitions_mod.TransitionRequest(to_state="In Progress"),
                caller=cast("Any", None),
                session=cast("Any", bad_sess_tr),
            )
    assert bad_sess_tr.rolled_back is True

    async def _return_incomplete(**_kw: Any) -> Any:  # noqa: ANN401
        return engine_mod.TransitionOutcome(execution_id=None, state=None)

    with monkeypatch.context() as mp:
        mp.setattr(engine_mod.TransitionEngine, "request_transition", _return_incomplete)
        with pytest.raises(RuntimeError):
            await transitions_mod.post_issue_transition(
                issue_key=issue_key,
                body=transitions_mod.TransitionRequest(to_state="In Progress"),
                caller=cast("Any", None),
                session=cast("Any", bad_sess_tr),
            )

    hdrs: dict[str, str] = {}
    await transitions_mod._attach_issue_etag(  # noqa: SLF001
        cast("Any", bad_sess_tr), cast("Any", None), issue_key, hdrs
    )
    assert hdrs == {}


@pytest.mark.asyncio
async def test_sec_sndbx_009_savepoint_atomicity_and_sqlerror_fallback(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boundary: mid-apply failure rolls back SAVEPOINT cleanly; concurrent calls stay safe."""
    admin = await make_user("s9_bnd_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("S9BND", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    states = await _states_by_name(api_env.seed, proj_id)
    in_prog_id = states["In Progress"]

    mut1_sha = await _register_wasm(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        '{"decision":"allow","field_updates":{"priority":"urgent","labels":["sp-rollback"]}}',
    )
    mut2_sha = await _register_wasm(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        '{"decision":"allow","field_updates":{"priority":"low"}}',
    )
    await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "sp-mut-1",
            "from_state_id": None,
            "to_state_id": in_prog_id,
            "hook_kind": "sync_mutator",
            "sort_rank": "0001",
            "wasm_sha": mut1_sha,
            "allowed_mutable_fields": ["priority", "labels"],
        },
    )
    await _add_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        meta={
            "name": "sp-mut-2",
            "from_state_id": None,
            "to_state_id": in_prog_id,
            "hook_kind": "sync_mutator",
            "sort_rank": "0002",
            "wasm_sha": mut2_sha,
            "allowed_mutable_fields": ["priority"],
        },
    )

    client = as_principal(admin)
    c_resp = await client.post("/api/v1/projects/S9BND/issues", json={"summary": "Savepoint S9"})
    issue_key = c_resp.json()["key"]
    issue_id = uuid.UUID(c_resp.json()["id"])

    # Simulate failure on second apply_field_updates call inside Section 7 SAVEPOINT
    orig_apply = getattr(engine_mod, "apply_field_updates")  # noqa: B009
    calls = 0

    async def _fail_on_second(
        sess: Any,  # noqa: ANN401
        iss: Any,  # noqa: ANN401
        updates: Any,  # noqa: ANN401
        actor: Any,  # noqa: ANN401
    ) -> Any:  # noqa: ANN401
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Mid-apply failure",
                detail="Simulated savepoint rollback",
            )
        return await orig_apply(sess, iss, updates, actor)

    monkeypatch.setattr(engine_mod, "apply_field_updates", _fail_on_second)
    r_fail = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_fail.status_code == 422
    assert r_fail.json()["code"] == "VALIDATION_FAILED"

    # First mutator's label + priority inside SAVEPOINT rolled back completely
    assert await _priority_slug(api_env.seed, issue_id) == "none"
    assert await _issue_label_names(api_env.seed, issue_id) == []

    # Cover commit-failure SQLAlchemyError, incomplete outcome, and ETag fallbacks
    await _exercise_transitions_error_fallbacks(issue_key, monkeypatch)

    # Restore real apply_field_updates and verify concurrent transitions serialize cleanly
    monkeypatch.setattr(engine_mod, "apply_field_updates", orig_apply)
    r1, r2 = await asyncio.gather(
        client.post(f"/api/v1/issues/{issue_key}/transitions", json={"to_state": "In Progress"}),
        client.post(f"/api/v1/issues/{issue_key}/transitions", json={"to_state": "In Progress"}),
    )
    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses in ([200, 200], [200, 409]), (r1.text, r2.text)
    assert await _priority_slug(api_env.seed, issue_id) == "low"
    assert await _issue_label_names(api_env.seed, issue_id) == ["sp-rollback"]
    assert transitions_mod.router is not None
