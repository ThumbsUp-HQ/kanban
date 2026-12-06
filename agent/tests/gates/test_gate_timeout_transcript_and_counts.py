# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""KAN-625: Gate timeout partial transcript persistence, fatal error codes, and activity counts."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import types
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy.exc import ProgrammingError

from agent.gates.runner import GateWorkerRunner
from agent.gates.worker import GateWorker, HarnessRegistry
from agent.tools.repo_path_guard import RepoToolPolicyError
from kanban.workflows.async_gate import (
    _FAIL_CLOSED_SECURITY_CODES,
    _resolve_transcript_activity_stats,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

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


@pytest.mark.asyncio
async def test_fail_closed_security_codes_and_transcript_count_resolution() -> None:
    """_FAIL_CLOSED_SECURITY_CODES and _resolve_transcript_activity_stats preserve real counts."""
    expected_codes = {
        "TOOL_NOT_PERMITTED",
        "MCP_CALL_CAP_EXCEEDED",
        "TOOL_LOOP_LIMIT_EXCEEDED",
        "EGRESS_DENIED",
        "REDIRECT_REFUSED",
    }
    assert expected_codes.issubset(_FAIL_CLOSED_SECURITY_CODES)

    class _Scalars:
        def __init__(self, items: list[object]) -> None:
            self._items = items

        def all(self) -> list[object]:
            return self._items

    class _Result:
        def __init__(self, items: list[object]) -> None:
            self._items = items

        def scalars(self) -> _Scalars:
            return _Scalars(self._items)

    class _FoundSession:
        async def execute(self, *_a: object, **_kw: object) -> _Result:
            return _Result([4, True])

    class _EmptySession:
        async def execute(self, *_a: object, **_kw: object) -> _Result:
            return _Result([])

    class _ErrSession:
        async def execute(self, *_a: object, **_kw: object) -> object:
            msg = "stmt"
            raise ProgrammingError(msg, {}, Exception("missing relation"))

    assert await _resolve_transcript_activity_stats(
        _FoundSession(),  # type: ignore[arg-type]
        uuid.uuid4(),
    ) == (4, True)
    assert await _resolve_transcript_activity_stats(
        _EmptySession(),  # type: ignore[arg-type]
        uuid.uuid4(),
    ) == (0, False)
    assert await _resolve_transcript_activity_stats(
        _ErrSession(),  # type: ignore[arg-type]
        uuid.uuid4(),
    ) == (0, False)


@pytest.mark.asyncio
async def test_gate_worker_runner_deadline_and_no_deadline_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GateWorkerRunner.run_once handles missing deadline_at and pre-dispatch timeout safely."""
    ws_id = uuid.uuid4()
    admin_pid = uuid.uuid4()
    inv_no_dl = types.SimpleNamespace(
        id=uuid.uuid4(),
        execution_id=uuid.uuid4(),
        hook_id=uuid.uuid4(),
        workspace_id=ws_id,
        status="running",
        started_at=None,
        deadline_at=None,
        output_json={},
    )
    inv_tight_dl = types.SimpleNamespace(
        id=uuid.uuid4(),
        execution_id=uuid.uuid4(),
        hook_id=uuid.uuid4(),
        workspace_id=ws_id,
        status="running",
        started_at=dt.datetime.now(dt.UTC),
        deadline_at=dt.datetime.now(dt.UTC) + dt.timedelta(milliseconds=15),
        output_json={},
    )
    inv_non_running = types.SimpleNamespace(
        id=uuid.uuid4(),
        execution_id=uuid.uuid4(),
        hook_id=uuid.uuid4(),
        workspace_id=ws_id,
        status="approved",
        started_at=None,
        deadline_at=None,
        output_json={},
    )

    class _Scalars:
        def all(self) -> list[object]:
            return [inv_no_dl, inv_tight_dl, inv_non_running]

    class _Res:
        def scalars(self) -> _Scalars:
            return _Scalars()

    class _NoFlushSession:
        async def execute(self, *_a: object, **_kw: object) -> _Res:
            return _Res()

    class _FakeFactory:
        @contextlib.asynccontextmanager
        async def session(self, _ctx: object) -> AsyncIterator[_NoFlushSession]:
            yield _NoFlushSession()

    registry = HarnessRegistry(auto_register_defaults=False)
    runner = GateWorkerRunner(
        session_factory=_FakeFactory(),  # type: ignore[arg-type]
        harness_registry=registry,
        workspace_id=ws_id,
        admin_principal_id=admin_pid,
        heartbeat_interval_s=10.0,
    )

    dispatched: list[str] = []

    async def _fake_handle(event: dict[str, Any]) -> None:
        dispatched.append(event["execution_id"])
        await asyncio.sleep(0.03)

    async def _failing_record_failure(*_a: object, **_kw: object) -> None:
        msg = "simulated db write error"
        raise RuntimeError(msg)

    monkeypatch.setattr(runner.worker, "handle_dispatch", _fake_handle)
    monkeypatch.setattr(runner, "record_failure", _failing_record_failure)

    handled = await runner.poll_once()
    assert handled == 1
    assert dispatched == [str(inv_no_dl.execution_id)]
    assert len(runner.active_invocations) == 0
