# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501
"""KAN-625: Outside-harness timeout partial transcripts, error codes, and activity counts."""

from __future__ import annotations

import asyncio
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import ProgrammingError

from agent.gates.worker import GateWorker, HarnessRegistry
from agent.tools.repo_path_guard import RepoToolPolicyError
from database.models.activity import ActivityRecord
from database.models.workflow import WorkflowGateTranscript
from kanban.tests.workflows.test_async_gate import (
    _get_states,
    create_agent_definition,
    create_agent_hook,
)
from kanban.workflows.async_gate import (
    _FAIL_CLOSED_SECURITY_CODES,
    GateCoordinator,
    _resolve_transcript_activity_stats,
)
from kanban.workflows.gate_types import GateDecision
from kanban.workflows.transcript_collector import TranscriptCollector
from kanban.workflows.transcripts import persist_gate_transcript

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from agent.context.transition_context import RenderedContext
    from kanban.tests.api.conftest import ApiEnv, SeededUser


@pytest.mark.asyncio
async def test_gate_worker_persists_partial_transcript_on_cancelled_wait_for() -> None:
    """asyncio.wait_for cancellation persists partial timed_out transcript before re-raising."""
    recorded_transcripts: list[tuple[object, object, dict[str, Any]]] = []
    recorded_failures: list[tuple[object, object, str]] = []

    class _Coord:
        async def record_transcript(
            self, execution_id: object, hook_id: object, data: dict[str, Any]
        ) -> None:
            recorded_transcripts.append((execution_id, hook_id, data))

        async def record_failure(self, execution_id: object, hook_id: object, code: str) -> None:
            recorded_failures.append((execution_id, hook_id, code))

    class _SlowToolHarness:
        async def run(self, ctx: RenderedContext, _agent_def: object) -> bytes:
            assert ctx.transcript_collector is not None
            ctx.transcript_collector.record_message("system", "sys", turn_index=0)
            ctx.transcript_collector.record_tool_call(
                call_id="c-slow-1",
                turn_index=1,
                tool_name="repo_read_file",
                args={"path": "a.py"},
                output_preview="ok",
                output_bytes=2,
                duration_ms=5,
                status="ok",
            )
            await asyncio.sleep(5.0)
            return b""

    registry = HarnessRegistry(auto_register_defaults=False)
    registry.register("in_app_sdk", _SlowToolHarness())
    coord = _Coord()
    worker = GateWorker(registry=registry, coordinator=coord)

    event = {
        "execution_id": "0196ed40-7b2a-7000-8000-112233445566",
        "hook_id": "0196ed40-7b2a-7000-8000-998877665544",
        "project_key": "KAN",
        "agent_def": {
            "slug": "rc",
            "harness_kind": "in_app_sdk",
            "timeout_ms": 60_000,
        },
        "issue": {"key": "KAN-625", "summary": "Timeout partial", "description_markdown": "D"},
    }

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(worker.handle_dispatch(event), timeout=0.05)

    assert len(recorded_transcripts) == 1
    _exec_id, _hook_id, data = recorded_transcripts[0]
    assert data["outcome_status"] == "timed_out"
    assert data["is_partial"] is True
    assert data["error_code"] == "GATE_TIMEOUT"
    assert data["tool_call_count"] == 1
    assert data["tool_calls_json"][0]["call_id"] == "c-slow-1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fatal_code",
    [
        "TOOL_NOT_PERMITTED",
        "MCP_CALL_CAP_EXCEEDED",
        "TOOL_LOOP_LIMIT_EXCEEDED",
        "MODEL_INELIGIBLE_FOR_TASK",
        "EGRESS_DENIED",
        "REDIRECT_REFUSED",
    ],
)
async def test_gate_worker_preserves_specific_fatal_error_codes(fatal_code: str) -> None:
    """GateWorker forwards exc.code rather than collapsing fatal errors to generic HARNESS_ERROR."""
    recorded_failures: list[tuple[object, object, str, str | None]] = []
    recorded_transcripts: list[dict[str, Any]] = []

    class _Coord:
        async def record_transcript(
            self, _execution_id: object, _hook_id: object, data: dict[str, Any]
        ) -> None:
            recorded_transcripts.append(data)

        async def record_failure(
            self, execution_id: object, hook_id: object, code: str, *, detail: str | None = None
        ) -> None:
            recorded_failures.append((execution_id, hook_id, code, detail))

    class _FatalHarness:
        async def run(self, _ctx: RenderedContext, _agent_def: object) -> bytes:
            raise RepoToolPolicyError(fatal_code, f"Blocked by {fatal_code}")

    registry = HarnessRegistry(auto_register_defaults=False)
    registry.register("in_app_sdk", _FatalHarness())
    worker = GateWorker(registry=registry, coordinator=_Coord())
    await worker.handle_dispatch(
        {
            "execution_id": "0196ed40-7b2a-7000-8000-112233445566",
            "hook_id": "0196ed40-7b2a-7000-8000-998877665544",
            "project_key": "KAN",
            "agent_def": {"slug": "rc", "harness_kind": "in_app_sdk", "timeout_ms": 5000},
            "issue": {"key": "KAN-625", "summary": "Fatal error", "description_markdown": "D"},
        }
    )

    assert len(recorded_failures) == 1
    assert recorded_failures[0][2] == fatal_code
    assert len(recorded_transcripts) == 1
    assert recorded_transcripts[0]["error_code"] == fatal_code
    assert recorded_transcripts[0]["is_partial"] is True


def test_fail_closed_security_codes_include_all_harness_policy_codes() -> None:
    """_FAIL_CLOSED_SECURITY_CODES includes all fatal policy & egress error codes."""
    expected = {
        "TOOL_NOT_PERMITTED",
        "MCP_CALL_CAP_EXCEEDED",
        "TOOL_LOOP_LIMIT_EXCEEDED",
        "EGRESS_DENIED",
        "REDIRECT_REFUSED",
    }
    assert expected.issubset(_FAIL_CLOSED_SECURITY_CODES)


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_gate_coordinator_records_real_tool_call_count_and_partial_timeout_api(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """record_decision & record_failure populate real tool_call_count and persisted partial transcripts stay readable."""
    admin = await make_user("adm_kan625_cnt", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("K625C", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)

    agent_def, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="ag-kan625-cnt"
    )
    hook = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        to_state_id=states["In Progress"],
        name="kan625_gate",
        failure_policy="fail_closed",
    )

    # 1. Partial timeout transcript persisted -> GET /transcript returns 200 and GATE_TIMED_OUT has tool_call_count=3
    r1 = await client.post(
        "/api/v1/projects/K625C/issues",
        json={
            "summary": "Timeout issue",
            "description_markdown": "Body",
            "state_id": str(states["Todo"]),
        },
    )
    assert r1.status_code == 201
    issue1_key = r1.json()["key"]
    issue1_id = uuid.UUID(r1.json()["id"])

    tr1 = await client.post(
        f"/api/v1/issues/{issue1_key}/transitions",
        json={"to_state": "In Progress"},
    )
    assert tr1.status_code == 202
    exec1_id = uuid.UUID(tr1.json()["execution_id"])

    col1 = TranscriptCollector(
        harness_kind="in_app_sdk",
        harness_label="in_app_sdk (ollama/qwen3:30b)",
        provider_kind="ollama",
        model_id="qwen3:30b",
    )
    for i in range(3):
        col1.record_tool_call(
            call_id=f"tc-{i}",
            turn_index=1,
            tool_name="repo_read_file",
            args={"path": f"f{i}.py"},
            output_preview="ok",
            output_bytes=2,
            duration_ms=4,
            status="ok",
        )
    col1.set_outcome("timed_out", is_partial=True, error_code="GATE_TIMEOUT", duration_ms=100)
    await persist_gate_transcript(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue1_id,
        execution_id=exec1_id,
        hook_id=hook.id,
        hook_name=hook.name,
        collector=col1,
    )
    await GateCoordinator.record_failure(
        api_env.seed, exec1_id, hook.id, "GATE_TIMEOUT", detail="Deadline exceeded"
    )
    await api_env.seed.commit()

    # Verify activity payload has real tool_call_count == 3 and has_transcript == True
    acts1 = (
        (
            await api_env.seed.execute(
                select(ActivityRecord).where(ActivityRecord.object_id == issue1_id)
            )
        )
        .scalars()
        .all()
    )
    to_acts = [a for a in acts1 if a.event_type == "GATE_TIMED_OUT"]
    assert len(to_acts) == 1
    assert to_acts[0].payload["tool_call_count"] == 3
    assert to_acts[0].payload["has_transcript"] is True

    # Verify HTTP transcript endpoint returns 200 (not 404!) with partial transcript
    resp1 = await client.get(f"/api/v1/issues/{issue1_key}/gate-executions/{exec1_id}/transcript")
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["outcome_status"] == "timed_out"
    assert body1["is_partial"] is True
    assert body1["error_code"] == "GATE_TIMEOUT"
    assert body1["tool_call_count"] == 3

    # 2. Approved decision resolves real tool_call_count == 2 into GATE_APPROVED activity
    r2 = await client.post(
        "/api/v1/projects/K625C/issues",
        json={
            "summary": "Approve issue",
            "description_markdown": "Body",
            "state_id": str(states["Todo"]),
        },
    )
    issue2_key = r2.json()["key"]
    issue2_id = uuid.UUID(r2.json()["id"])
    tr2 = await client.post(
        f"/api/v1/issues/{issue2_key}/transitions",
        json={"to_state": "In Progress"},
    )
    exec2_id = uuid.UUID(tr2.json()["execution_id"])

    col2 = TranscriptCollector(
        harness_kind="in_app_sdk", harness_label="in_app_sdk (ollama/qwen3:30b)"
    )
    for i in range(2):
        col2.record_tool_call(
            call_id=f"app-{i}",
            turn_index=1,
            tool_name="repo_grep",
            args={"pattern": "x"},
            output_preview="match",
            output_bytes=5,
            duration_ms=2,
            status="ok",
        )
    col2.set_outcome("approved", is_partial=False, duration_ms=50)
    await persist_gate_transcript(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue2_id,
        execution_id=exec2_id,
        hook_id=hook.id,
        hook_name=hook.name,
        collector=col2,
    )
    await GateCoordinator.record_decision(
        api_env.seed,
        exec2_id,
        hook.id,
        GateDecision(
            decision="approve",
            reason_markdown="All verified.",
            grade="A",
            latency_ms=50,
        ),
    )
    await api_env.seed.commit()

    acts2 = (
        (
            await api_env.seed.execute(
                select(ActivityRecord).where(ActivityRecord.object_id == issue2_id)
            )
        )
        .scalars()
        .all()
    )
    app_acts = [a for a in acts2 if a.event_type == "GATE_APPROVED"]
    assert len(app_acts) == 1
    assert app_acts[0].payload["tool_call_count"] == 2
    assert app_acts[0].payload["has_transcript"] is True
    assert (
        await api_env.seed.execute(
            select(WorkflowGateTranscript).where(WorkflowGateTranscript.execution_id == exec2_id)
        )
    ).scalar_one().tool_call_count == 2


@pytest.mark.asyncio
async def test_resolve_transcript_activity_stats_programming_error_fallback() -> None:
    """_resolve_transcript_activity_stats falls back cleanly when table is missing."""

    class _ErrSession:
        async def execute(self, *_a: object, **_kw: object) -> object:
            msg = "stmt"
            raise ProgrammingError(msg, {}, Exception("no table"))

    cnt, has_tr = await _resolve_transcript_activity_stats(
        _ErrSession(),  # type: ignore[arg-type]
        uuid.uuid4(),
    )
    assert (cnt, has_tr) == (0, False)
