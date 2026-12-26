# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security tests for KAN-889 zero-defect streak gate guard."""

from __future__ import annotations

import hashlib
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from sqlalchemy import select

from database.models import (
    UserMetricCounter,
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from database.seeds.achievement_catalog import seed_achievement_definitions
from database.session import RLSContext
from kanban.achievements.evaluator import (
    clear_achievement_listener,
    handle_activity_event,
    register_achievement_listener,
)
from kanban.achievements.rules import (
    derive_simple_signals_for_activity,
    is_valid_gate_approved_payload,
)
from kanban.api.deps import PrincipalContext
from kanban.api.v1.achievements import router as achievements_router
from kanban.services.activity import (
    ActivityCategory,
    ActivityEnvelope,
    ActivityEventType,
    clear_activity_listeners,
    record_activity,
)
from kanban.tests.workflows.test_async_gate import (
    _get_states,
    create_agent_definition,
    create_agent_hook,
)
from kanban.workflows.async_gate import GateCoordinator
from kanban.workflows.gate_types import GateDecision
from kanban.workflows.manifest import compute_hook_manifest_sha256

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


@pytest.fixture(autouse=True)
def _clean_achievement_listeners() -> Iterator[None]:
    clear_activity_listeners()
    clear_achievement_listener()
    register_achievement_listener()
    yield
    clear_achievement_listener()
    clear_activity_listeners()


def _mount_achievements_route(client: httpx.AsyncClient) -> None:
    transport = getattr(client, "_transport", None)
    app = getattr(transport, "app", None)
    if not isinstance(app, FastAPI):
        return
    route_paths = {getattr(route, "path", "") for route in app.routes}
    if "/api/v1/users/me/achievements" not in route_paths:
        before_len = len(app.router.routes)
        app.include_router(achievements_router, prefix="/api/v1")
        added = app.router.routes[before_len:]
        del app.router.routes[before_len:]
        app.router.routes[0:0] = added


def test_rules_gate_approved_payload_guard_and_resets() -> None:
    """Reject missing/invalid/warned/bypassed GATE_APPROVED payloads; emit resets on failures."""
    ws_id = uuid.uuid4()
    pid = uuid.uuid4()
    oid = uuid.uuid4()
    act_id = uuid.uuid4()

    invalid_payloads: tuple[dict[str, Any], ...] = (
        {},
        {"execution_id": None},
        {"execution_id": True},
        {"execution_id": "not-a-uuid"},
        {"execution_id": str(uuid.uuid4()), "fail_open_warn": True},
        {"execution_id": str(uuid.uuid4()), "fail_open_warn": "GATE_TIMEOUT"},
        {"execution_id": str(uuid.uuid4()), "gate_bypassed": True},
        {"execution_id": str(uuid.uuid4()), "gate_evaluated": False},
    )
    for bad in invalid_payloads:
        assert is_valid_gate_approved_payload(bad) is False
        sigs = derive_simple_signals_for_activity(
            ActivityEventType.GATE_APPROVED.value,
            workspace_id=ws_id,
            principal_id=pid,
            actor_channel="human",
            object_id=oid,
            activity_id=act_id,
            payload=bad,
        )
        assert not any(s.metric_key == "quality.zero_defect_streak" for s in sigs)

    valid_payload = {
        "execution_id": str(uuid.uuid4()),
        "gate_evaluated": True,
        "fail_open_warn": False,
        "gate_bypassed": False,
    }
    assert is_valid_gate_approved_payload(valid_payload) is True
    inc_sigs = derive_simple_signals_for_activity(
        ActivityEventType.GATE_APPROVED.value,
        workspace_id=ws_id,
        principal_id=pid,
        actor_channel="human",
        object_id=oid,
        activity_id=act_id,
        payload=valid_payload,
    )
    streak_inc = [s for s in inc_sigs if s.metric_key == "quality.zero_defect_streak"]
    assert len(streak_inc) == 1
    assert streak_inc[0].streak_mode == "increment"
    assert streak_inc[0].delta == 1

    for reset_event in (
        ActivityEventType.GATE_REJECTED.value,
        ActivityEventType.GATE_ABORTED_STALE.value,
        ActivityEventType.GATE_TIMED_OUT.value,
        ActivityEventType.SYNC_HOOK_REJECTED.value,
    ):
        reset_sigs = derive_simple_signals_for_activity(
            reset_event,
            workspace_id=ws_id,
            principal_id=pid,
            actor_channel="human",
            object_id=oid,
            activity_id=act_id,
            payload={},
        )
        streak_resets = [s for s in reset_sigs if s.metric_key == "quality.zero_defect_streak"]
        assert len(streak_resets) == 1
        assert streak_resets[0].streak_mode == "reset"
        assert streak_resets[0].delta == 0


async def _find_latest_exec_and_inv(
    session: AsyncSession, issue_id: uuid.UUID
) -> tuple[WorkflowTransitionExecution, WorkflowHookInvocation]:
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


async def _exercise_zero_hook_transitions(
    client: httpx.AsyncClient,
    todo_id: uuid.UUID,
    in_prog_id: uuid.UUID,
    done_id: uuid.UUID,
) -> list[uuid.UUID]:
    """Run transition_ticket, complete_work, PATCH, and move with 0 hooks."""
    keys: list[str] = []
    issue_ids: list[uuid.UUID] = []
    for idx in range(4):
        cr = await client.post(
            "/api/v1/projects/GZG/issues",
            json={
                "summary": f"Zero Hook {idx}",
                "description_markdown": "Body",
                "state_id": str(todo_id),
            },
        )
        assert cr.status_code == 201, cr.text
        keys.append(cr.json()["key"])
        issue_ids.append(uuid.UUID(cr.json()["id"]))

    assert (
        await client.post(f"/api/v1/issues/{keys[0]}/transition", json={"to_state": "In Progress"})
    ).status_code == 200
    assert (
        await client.post(
            f"/api/v1/issues/{keys[1]}/complete-work",
            json={
                "summary_markdown": (
                    "# Integration Agent Reality-Based Report\n\n"
                    "## Reality Check Validation\n- Verified deliverables.\n\n"
                    "## Complete System Evidence\n- All checks passed.\n\n"
                    "## Integration Testing Results\n- Suites passing.\n\n"
                    "## Comprehensive Issue Assessment\n- Resolved cleanly.\n\n"
                    "## Realistic Quality Certification\n- Verdict: READY\n- Grade: A\n\n"
                    "## Deployment Readiness Assessment\n- Ready for deployment.\n"
                ),
                "verification_proof": {
                    "qa_dir": "docs/qa/GZG-2/",
                    "artifacts": ["docs/qa/GZG-2/unit-test-results.txt"],
                    "ci_run_url": "https://dash.hackedyour.info/runs/1",
                    "reality_checker": {
                        "verdict": "READY",
                        "grade": "A",
                        "report_path": "docs/qa/GZG-2/reality-checker-report.md",
                    },
                },
            },
        )
    ).status_code == 200
    assert (
        await client.patch(f"/api/v1/issues/{keys[2]}", json={"state_id": str(in_prog_id)})
    ).status_code == 200
    assert (
        await client.post(f"/api/v1/issues/{keys[3]}/move", json={"target_state_id": str(done_id)})
    ).status_code == 200
    return issue_ids


async def _seed_disabled_hook_execution(  # noqa: PLR0913
    session: AsyncSession,
    *,
    ws_id: uuid.UUID,
    proj_id: uuid.UUID,
    issue_id: uuid.UUID,
    invoker_id: uuid.UUID,
    agent_def_id: uuid.UUID,
    todo_id: uuid.UUID,
    in_prog_id: uuid.UUID,
) -> uuid.UUID:
    """Create an approved execution backed only by a disabled WorkflowTransitionHook."""
    disabled_hook = WorkflowTransitionHook(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        name="disabled_gate",
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        hook_kind="agent_interceptor",
        sort_rank="a",
        is_enabled=False,
        agent_definition_id=agent_def_id,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        manifest_sha256=compute_hook_manifest_sha256(
            hook_kind="agent_interceptor",
            wasm_module_sha256=None,
            agent_definition_id=agent_def_id,
            allowed_mutable_fields=[],
            failure_policy="fail_closed",
            from_state_id=todo_id,
            to_state_id=in_prog_id,
        ),
    )
    session.add(disabled_hook)
    await session.flush()

    disabled_exec = WorkflowTransitionExecution(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        issue_id=issue_id,
        invoking_principal_id=invoker_id,
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        status="approved",
        issue_body_sha256_snapshot=b"\x00" * 32,
        verdict_json={"decision": "approve"},
    )
    session.add(disabled_exec)
    await session.flush()
    session.add(
        WorkflowHookInvocation(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            execution_id=disabled_exec.id,
            hook_id=disabled_hook.id,
            hook_kind="agent_interceptor",
            status="allowed",
            duration_us=100,
        )
    )
    await session.flush()
    return disabled_exec.id


async def test_zero_hook_transitions_and_forged_gate_events_never_increment_streak(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Zero-hook transitions, disabled hooks, and forged/fail_open_warn gates emit zero streak."""
    admin = await make_user("guard_zero_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("GZG", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    await seed_achievement_definitions(api_env.seed)
    await api_env.seed.commit()
    client = as_principal(admin)
    _mount_achievements_route(client)
    states = await _get_states(api_env.seed, proj_id)
    todo_id, in_prog_id, done_id = states["Todo"], states["In Progress"], states["Done"]

    issue_ids = await _exercise_zero_hook_transitions(client, todo_id, in_prog_id, done_id)

    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=issue_ids[0],
        actor_principal_id=admin.id,
        event_type=ActivityEventType.GATE_APPROVED,
        payload={"execution_id": str(uuid.uuid4()), "gate_evaluated": True},
    )

    agent_def, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="disabled-hook-bot"
    )
    disabled_exec_id = await _seed_disabled_hook_execution(
        api_env.seed,
        ws_id=api_env.workspace_id,
        proj_id=proj_id,
        issue_id=issue_ids[0],
        invoker_id=admin.id,
        agent_def_id=agent_def.id,
        todo_id=todo_id,
        in_prog_id=in_prog_id,
    )
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=issue_ids[0],
        actor_principal_id=admin.id,
        event_type=ActivityEventType.GATE_APPROVED,
        payload={"execution_id": str(disabled_exec_id)},
    )

    fail_open_hook = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        name="fail_open_gate",
        allowed_mutable_fields=["description_markdown"],
        failure_policy="fail_open_warn",
    )

    for suffix in ("mut-warn", "timeout-warn"):
        cr = await client.post(
            "/api/v1/projects/GZG/issues",
            json={
                "summary": f"Warn {suffix}",
                "description_markdown": "Body",
                "state_id": str(todo_id),
            },
        )
        assert cr.status_code == 201
        disp = await client.post(
            f"/api/v1/issues/{cr.json()['key']}/transitions",
            json={"to_state": "In Progress"},
        )
        assert disp.status_code == 202
        ex, inv = await _find_latest_exec_and_inv(api_env.seed, uuid.UUID(cr.json()["id"]))
        if suffix == "mut-warn":
            res_ex = await GateCoordinator.record_decision(
                api_env.seed,
                ex.id,
                inv.hook_id,
                GateDecision(
                    decision="approve",
                    reason_markdown="Forbidden field under fail_open_warn",
                    verdict_sha256=hashlib.sha256(b"warn-mut").digest(),
                    field_updates={"forbidden_field": "bad"},
                    latency_ms=25,
                ),
            )
            assert res_ex.status == "approved"
            assert (res_ex.verdict_json or {}).get("fail_open_warn")
            assert (res_ex.verdict_json or {}).get("gate_evaluated") is False
        else:
            res_ex = await GateCoordinator.record_failure(
                api_env.seed,
                ex.id,
                fail_open_hook.id,
                "GATE_TIMEOUT",
                detail="Timed out under fail_open_warn",
            )
            assert res_ex.status == "approved"
            assert (res_ex.verdict_json or {}).get("fail_open_warn") == "GATE_TIMEOUT"
            assert (res_ex.verdict_json or {}).get("gate_evaluated") is False
        await api_env.seed.commit()

    ach_data = (await client.get("/api/v1/users/me/achievements")).json()
    assert ach_data["summary"]["current_zero_defect_streak"] == 0
    assert ach_data["summary"]["best_zero_defect_streak"] == 0
    streak_series = next(
        s for s in ach_data["series_progress"] if s["series_slug"] == "belly_up_bliss_streak"
    )
    assert streak_series["current_value"] == 0
    assert streak_series["current_streak"] == 0
    assert streak_series["best_streak"] == 0


async def _approve_gate_clean(
    session: AsyncSession,
    exec_id: uuid.UUID,
    hook_id: uuid.UUID,
    label: str,
) -> WorkflowTransitionExecution:
    ex_done = await GateCoordinator.record_decision(
        session,
        exec_id,
        hook_id,
        GateDecision(
            decision="approve",
            reason_markdown=label,
            grade="A",
            verdict_sha256=hashlib.sha256(label.encode()).digest(),
            latency_ms=25,
        ),
    )
    assert ex_done.status == "approved"
    assert (ex_done.verdict_json or {}).get("gate_evaluated") is True
    assert (ex_done.verdict_json or {}).get("fail_open_warn") is False
    await session.commit()
    return ex_done


async def test_real_gate_lifecycle_3_approve_reject_1_approve_timeout_2_approve_no_inflation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """3 real approvals -> reject -> 1 approve -> timeout -> 2 approvals (value=3, cur=2)."""
    admin = await make_user("streak_life_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SLF", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    await seed_achievement_definitions(api_env.seed)
    await api_env.seed.commit()
    client = as_principal(admin)
    _mount_achievements_route(client)
    states = await _get_states(api_env.seed, proj_id)
    todo_id = states["Todo"]
    in_prog_id = states["In Progress"]

    agent_def, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="real-qa-gate-bot"
    )
    await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        name="real_qa_gate",
        failure_policy="fail_closed",
    )

    async def _dispatch_to_in_progress(idx: int) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        cr = await client.post(
            "/api/v1/projects/SLF/issues",
            json={
                "summary": f"Real Gate Issue {idx}",
                "description_markdown": "Body",
                "state_id": str(todo_id),
            },
        )
        assert cr.status_code == 201, cr.text
        ikey = cr.json()["key"]
        iid = uuid.UUID(cr.json()["id"])
        disp = await client.post(
            f"/api/v1/issues/{ikey}/transitions",
            json={"to_state": "In Progress"},
        )
        assert disp.status_code == 202, disp.text
        ex, inv = await _find_latest_exec_and_inv(api_env.seed, iid)
        return ex.id, inv.hook_id, iid

    # 3 real GATE_APPROVED passes -> current=3, best=3
    for i in range(3):
        ex_id, hk_id, _ = await _dispatch_to_in_progress(i)
        await _approve_gate_clean(api_env.seed, ex_id, hk_id, f"Clean pass {i}")

    mid_res = await client.get("/api/v1/users/me/achievements")
    assert mid_res.json()["summary"]["current_zero_defect_streak"] == 3
    assert mid_res.json()["summary"]["best_zero_defect_streak"] == 3

    # 1 GATE_REJECTED -> current=0, best=3
    ex_rej_id, hk_rej_id, _ = await _dispatch_to_in_progress(10)
    await GateCoordinator.record_decision(
        api_env.seed,
        ex_rej_id,
        hk_rej_id,
        GateDecision(
            decision="reject",
            reason_markdown="Needs rework",
            grade="C",
            verdict_sha256=hashlib.sha256(b"reject-10").digest(),
            latency_ms=25,
        ),
    )
    await api_env.seed.commit()
    assert (await client.get("/api/v1/users/me/achievements")).json()["summary"][
        "current_zero_defect_streak"
    ] == 0

    # 1 real approve -> current=1, best=3
    ex_mid_id, hk_mid_id, _ = await _dispatch_to_in_progress(11)
    await _approve_gate_clean(api_env.seed, ex_mid_id, hk_mid_id, "Recovered pass")
    assert (await client.get("/api/v1/users/me/achievements")).json()["summary"][
        "current_zero_defect_streak"
    ] == 1

    # 1 GATE_TIMED_OUT -> current=0, best=3
    ex_to_id, hk_to_id, _ = await _dispatch_to_in_progress(12)
    await GateCoordinator.record_failure(
        api_env.seed, ex_to_id, hk_to_id, "GATE_TIMEOUT", detail="Timed out on purpose"
    )
    await api_env.seed.commit()
    assert (await client.get("/api/v1/users/me/achievements")).json()["summary"][
        "current_zero_defect_streak"
    ] == 0

    # 2 more real GATE_APPROVED passes -> current=2, best=3, belly-up-bliss-streak.current_value==3
    for i in (20, 21):
        ex_id, hk_id, _ = await _dispatch_to_in_progress(i)
        await _approve_gate_clean(api_env.seed, ex_id, hk_id, f"Post-timeout pass {i}")

    final_res = await client.get("/api/v1/users/me/achievements")
    assert final_res.status_code == 200
    final_data = final_res.json()
    assert final_data["summary"]["current_zero_defect_streak"] == 2
    assert final_data["summary"]["best_zero_defect_streak"] == 3
    streak_series = next(
        s for s in final_data["series_progress"] if s["series_slug"] == "belly_up_bliss_streak"
    )
    assert streak_series["current_streak"] == 2
    assert streak_series["best_streak"] == 3
    assert streak_series["current_value"] == 3


async def test_channel_attribution_consistency_across_gate_worker_runner_and_sync_reject(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Delegated transitions approved/rejected/timed-out in background worker use identical row."""
    from database.session import RLSSessionFactory  # noqa: PLC0415

    alice = await make_user("chan_alice", workspace_role="WORKSPACE_ADMIN")
    admin_runner = await make_user("chan_runner_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project(
        "CHA",
        created_by=alice,
        roles={alice: "PROJECT_ADMIN", admin_runner: "PROJECT_ADMIN"},
    )
    states = await _get_states(api_env.seed, proj_id)
    todo_id = states["Todo"]
    in_prog_id = states["In Progress"]

    agent_def, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="runner-chan-bot"
    )
    await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        name="runner_chan_gate",
        failure_policy="fail_closed",
    )

    await api_env.seed.commit()

    alice_session_client = as_principal(alice)
    _mount_achievements_route(alice_session_client)

    def _use_alice_delegated() -> httpx.AsyncClient:
        api_env.resolver.principal = PrincipalContext(
            principal_id=alice.id,
            workspace_id=alice.workspace_id,
            token_scopes=("agent:read", "agent:write"),
            aal_level=1,
            token_kind="api_key",  # noqa: S106
            owner_kind="personal_user",
            is_mcp_credential=True,
        )
        return api_env.client

    async def _create_and_dispatch_delegated(idx: int) -> tuple[uuid.UUID, uuid.UUID]:
        alice_delegated_client = _use_alice_delegated()
        cr = await alice_delegated_client.post(
            "/api/v1/projects/CHA/issues",
            json={
                "summary": f"Delegated Gate {idx}",
                "description_markdown": f"Delegated transition {idx}",
                "state_id": str(todo_id),
            },
        )
        assert cr.status_code == 201, cr.text
        ikey = cr.json()["key"]
        iid = uuid.UUID(cr.json()["id"])
        disp = await alice_delegated_client.post(
            f"/api/v1/issues/{ikey}/transitions",
            json={"to_state": "In Progress"},
        )
        assert disp.status_code == 202, disp.text
        ex, inv = await _find_latest_exec_and_inv(api_env.seed, iid)
        return ex.id, inv.hook_id

    factory = RLSSessionFactory(pg_worker_db)
    runner_ctx = RLSContext(
        principal_id=admin_runner.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )

    # 1. Background GateWorkerRunner-style session approves (no session.info["actor_channel"])
    ex1_id, hk1_id = await _create_and_dispatch_delegated(1)
    async with factory.session(runner_ctx) as bg_session:
        await GateCoordinator.record_decision(
            bg_session,
            ex1_id,
            hk1_id,
            GateDecision(
                decision="approve",
                reason_markdown="Delegated gate pass 1",
                grade="A",
                verdict_sha256=hashlib.sha256(b"del-pass-1").digest(),
                latency_ms=18,
            ),
        )
        await bg_session.commit()

    rows_after_1 = (
        await api_env.seed.execute(
            select(
                UserMetricCounter.actor_channel,
                UserMetricCounter.current_streak,
                UserMetricCounter.best_streak,
            ).where(
                UserMetricCounter.workspace_id == api_env.workspace_id,
                UserMetricCounter.principal_id == alice.id,
                UserMetricCounter.metric_key == "quality.zero_defect_streak",
            )
        )
    ).all()
    assert {(str(ch), int(cur), int(best)) for ch, cur, best in rows_after_1} == {
        ("agent_delegated", 1, 1)
    }

    # 2. Background GateWorkerRunner-style session times out -> resets exact agent_delegated row!
    ex2_id, hk2_id = await _create_and_dispatch_delegated(2)
    async with factory.session(runner_ctx) as bg_session:
        await GateCoordinator.record_failure(
            bg_session,
            ex2_id,
            hk2_id,
            "GATE_TIMEOUT",
            detail="Background runner timeout",
        )
        await bg_session.commit()

    rows_after_to = (
        await api_env.seed.execute(
            select(
                UserMetricCounter.actor_channel,
                UserMetricCounter.current_streak,
                UserMetricCounter.best_streak,
            ).where(
                UserMetricCounter.workspace_id == api_env.workspace_id,
                UserMetricCounter.principal_id == alice.id,
                UserMetricCounter.metric_key == "quality.zero_defect_streak",
            )
        )
    ).all()
    assert {(str(ch), int(cur), int(best)) for ch, cur, best in rows_after_to} == {
        ("agent_delegated", 0, 1)
    }

    # 3. Approve again, then SYNC_HOOK_REJECTED resets current_streak back to 0
    ex3_id, hk3_id = await _create_and_dispatch_delegated(3)
    async with factory.session(runner_ctx) as bg_session:
        await GateCoordinator.record_decision(
            bg_session,
            ex3_id,
            hk3_id,
            GateDecision(
                decision="approve",
                reason_markdown="Delegated gate pass 2",
                grade="A",
                verdict_sha256=hashlib.sha256(b"del-pass-2").digest(),
                latency_ms=15,
            ),
        )
        await bg_session.commit()

    await handle_activity_event(
        api_env.seed,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            object_id=None,
            actor_principal_id=alice.id,
            event_type=ActivityEventType.SYNC_HOOK_REJECTED,
            category=ActivityCategory.AGENT_GATE,
            payload={"execution_id": str(ex3_id)},
        ),
    )
    await api_env.seed.commit()

    alice_ach = (await as_principal(alice).get("/api/v1/users/me/achievements")).json()
    assert alice_ach["summary"]["current_zero_defect_streak"] == 0
    assert alice_ach["summary"]["best_zero_defect_streak"] == 1


async def test_evaluator_db_guard_branches_and_pending_activity_channel_fallback(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Reject pending_async/degraded invocations and resolve channel from GATE_PENDING activity."""
    user = await make_user("guard_branch_user", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("GBB", created_by=user, roles={user: "PROJECT_ADMIN"})
    client = as_principal(user)
    _mount_achievements_route(client)
    states = await _get_states(api_env.seed, proj_id)
    todo_id, in_prog_id = states["Todo"], states["In Progress"]

    cr = await client.post(
        "/api/v1/projects/GBB/issues",
        json={"summary": "Branch guard issue", "state_id": str(todo_id)},
    )
    assert cr.status_code == 201
    issue_id = uuid.UUID(cr.json()["id"])

    agent_def, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="branch-guard-bot"
    )
    hook = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        name="branch_guard_gate",
        failure_policy="fail_closed",
    )

    # 1. Execution with status='pending_async' -> rejected by DB guard
    pending_exec = WorkflowTransitionExecution(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue_id,
        invoking_principal_id=user.id,
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        status="pending_async",
        issue_body_sha256_snapshot=b"\x00" * 32,
    )
    api_env.seed.add(pending_exec)
    await api_env.seed.flush()
    await handle_activity_event(
        api_env.seed,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            object_id=issue_id,
            actor_principal_id=user.id,
            event_type=ActivityEventType.GATE_APPROVED,
            category=ActivityCategory.AGENT_GATE,
            payload={"execution_id": str(pending_exec.id)},
        ),
    )

    # 2. Execution status='approved' with one 'allowed' + one 'error' invocation -> rejected
    hook_err = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        name="branch_guard_err_gate",
        sort_rank="b",
        failure_policy="fail_closed",
    )
    degraded_exec = WorkflowTransitionExecution(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue_id,
        invoking_principal_id=user.id,
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        status="approved",
        issue_body_sha256_snapshot=b"\x00" * 32,
        verdict_json={"decision": "approve", "gate_evaluated": True},
    )
    api_env.seed.add(degraded_exec)
    await api_env.seed.flush()
    api_env.seed.add_all(
        [
            WorkflowHookInvocation(
                id=uuid.uuid4(),
                workspace_id=api_env.workspace_id,
                execution_id=degraded_exec.id,
                hook_id=hook.id,
                hook_kind="agent_interceptor",
                status="allowed",
                duration_us=10,
            ),
            WorkflowHookInvocation(
                id=uuid.uuid4(),
                workspace_id=api_env.workspace_id,
                execution_id=degraded_exec.id,
                hook_id=hook_err.id,
                hook_kind="agent_interceptor",
                status="error",
                duration_us=10,
            ),
        ]
    )
    await api_env.seed.flush()
    await handle_activity_event(
        api_env.seed,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            object_id=issue_id,
            actor_principal_id=user.id,
            event_type=ActivityEventType.GATE_APPROVED,
            category=ActivityCategory.AGENT_GATE,
            payload={"execution_id": str(degraded_exec.id)},
        ),
    )

    # 3. Channel fallback via GATE_PENDING activity when invocation output_json lacks actor_channel
    clean_exec = WorkflowTransitionExecution(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue_id,
        invoking_principal_id=user.id,
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        status="approved",
        issue_body_sha256_snapshot=b"\x00" * 32,
        verdict_json={"decision": "approve"},
    )
    api_env.seed.add(clean_exec)
    await api_env.seed.flush()
    api_env.seed.add(
        WorkflowHookInvocation(
            id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            execution_id=clean_exec.id,
            hook_id=hook.id,
            hook_kind="agent_interceptor",
            status="mutated",
            output_json={},
            duration_us=10,
        )
    )
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=issue_id,
        actor_principal_id=user.id,
        event_type=ActivityEventType.GATE_PENDING,
        payload={"execution_id": str(clean_exec.id), "actor_channel": "agent_delegated"},
    )
    await handle_activity_event(
        api_env.seed,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            object_id=issue_id,
            actor_principal_id=user.id,
            event_type=ActivityEventType.GATE_APPROVED,
            category=ActivityCategory.AGENT_GATE,
            payload={"execution_id": str(clean_exec.id)},
        ),
    )
    await api_env.seed.commit()

    cnt = (
        await api_env.seed.execute(
            select(
                UserMetricCounter.actor_channel,
                UserMetricCounter.current_streak,
                UserMetricCounter.best_streak,
            ).where(
                UserMetricCounter.workspace_id == api_env.workspace_id,
                UserMetricCounter.principal_id == user.id,
                UserMetricCounter.metric_key == "quality.zero_defect_streak",
            )
        )
    ).all()
    assert {(str(ch), int(cur), int(best)) for ch, cur, best in cnt} == {("agent_delegated", 1, 1)}
