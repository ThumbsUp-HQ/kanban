# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""KAN-625: GateWorker partial timeout transcript persistence and fatal error code preservation."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest

from agent.gates.worker import GateWorker, HarnessRegistry
from agent.tools.repo_path_guard import RepoToolPolicyError

if TYPE_CHECKING:
    from agent.context.transition_context import RenderedContext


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
