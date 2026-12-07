# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & regression tests for SEC-RUNNR-010 (KAN-798).

Covers:
1. Server-authoritative ConnectedRunner.active_jobs (never overwritten by HeartbeatFrame).
2. HeartbeatFrame.runner_id spoofing rejection (CrossRunnerJobForgeryError).
3. Cross-runner job abort protection in unregister_runner() via _job_to_runner ownership.
4. Enforced max_concurrency capacity limits in dispatch_job() via select_runner().
"""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from typing import Any, cast

import pytest

from kanban.runners.hub import (
    CrossRunnerJobForgeryError,
    RemoteRunnerDisconnectedError,
    RemoteRunnerExecutionError,
    RemoteRunnerUnavailableError,
    RunnerWssHub,
)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


class _MockTextWs:
    """In-memory mock WebSocket implementing send_text and close."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed: list[tuple[int, str]] = []
        self.sent_event = asyncio.Event()

    async def send_text(self, text_payload: str) -> None:
        self.sent.append(text_payload)
        self.sent_event.set()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed.append((code, reason))


class _LegacySendWs:
    """Mock WebSocket exposing send() instead of send_text() for adapter parity."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.sent_event = asyncio.Event()

    async def send(self, text_payload: str) -> None:
        self.sent.append(text_payload)
        self.sent_event.set()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        _ = (code, reason)


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_010_authorized_heartbeat_dispatch_and_server_job_tracking() -> None:
    """Legitimate heartbeats refresh timestamp without perturbing server-tracked active_jobs."""
    clock = 2000.0
    hub = RunnerWssHub(time_func=lambda: clock)
    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    ws = _MockTextWs()

    runner = hub.register_runner(
        runner_id,
        ws_id,
        "pool-pos",
        "node-pos",
        cast("Any", ws),
        max_concurrency=2,
    )

    dispatch_task = asyncio.create_task(
        hub.dispatch_job(
            ws_id,
            "pool-pos",
            {"job_id": "job-pos-1", "execution_id": "exec-pos-1"},
        )
    )
    await ws.sent_event.wait()
    assert runner.active_jobs == {"job-pos-1"}

    # Legitimate heartbeat refreshes last_heartbeat_at and leaves server active_jobs intact
    clock += 10.0
    hub.handle_frame(
        runner_id,
        {"type": "heartbeat", "runner_id": str(runner_id), "active_jobs": ["job-pos-1"]},
    )
    assert runner.last_heartbeat_at == 2010.0
    assert runner.active_jobs == {"job-pos-1"}

    hub.handle_frame(
        runner_id,
        {
            "type": "job.result",
            "job_id": "job-pos-1",
            "status": "ok",
            "exit_code": 0,
            "stdout_b64": _b64(b"ok-output"),
        },
    )
    assert await dispatch_task == b"ok-output"
    assert runner.active_jobs == set()


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-RUNNR-010 Negative Security Invariants)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_010_cross_runner_heartbeat_spoofing_and_abort_blocked() -> None:
    """Block cross-runner heartbeat active_jobs injection, empty-list wipe, and runner_id spoof."""
    clock = 100.0
    hub = RunnerWssHub(time_func=lambda: clock)

    ws_victim = uuid.uuid4()
    ws_attacker = uuid.uuid4()
    victim_id = uuid.uuid4()
    attacker_id = uuid.uuid4()

    victim_ws = _MockTextWs()
    attacker_ws = _MockTextWs()

    victim_runner = hub.register_runner(
        victim_id, ws_victim, "pool-v", "victim-node", cast("Any", victim_ws), max_concurrency=2
    )
    attacker_runner = hub.register_runner(
        attacker_id,
        ws_attacker,
        "pool-a",
        "attacker-node",
        cast("Any", attacker_ws),
        max_concurrency=2,
    )

    victim_task = asyncio.create_task(
        hub.dispatch_job(
            ws_victim,
            "pool-v",
            {"job_id": "job-victim-secret", "execution_id": "exec-v"},
        )
    )
    attacker_task = asyncio.create_task(
        hub.dispatch_job(
            ws_attacker,
            "pool-a",
            {"job_id": "job-attacker-own", "execution_id": "exec-a"},
        )
    )
    await victim_ws.sent_event.wait()
    await attacker_ws.sent_event.wait()

    # Vector 1: Attacker spoofs HeartbeatFrame.runner_id -> fail-closed without updating clock
    clock += 5.0
    with pytest.raises(CrossRunnerJobForgeryError, match="Heartbeat runner_id spoofing") as exc_f:
        hub.handle_frame(
            attacker_id,
            {"type": "heartbeat", "runner_id": str(victim_id), "active_jobs": []},
        )
    assert exc_f.value.code == "CROSS_RUNNER_FORGERY_DETECTED"
    assert attacker_runner.last_heartbeat_at == 100.0

    # Vector 2: Attacker sends HeartbeatFrame listing victim's job_id and omitting own job_id
    clock += 5.0
    hub.handle_frame(
        attacker_id,
        {
            "type": "heartbeat",
            "runner_id": str(attacker_id),
            "active_jobs": ["job-victim-secret"],
        },
    )
    assert attacker_runner.active_jobs == {"job-attacker-own"}
    assert "job-victim-secret" not in attacker_runner.active_jobs

    # Vector 3: Defense-in-depth inside unregister_runner() refuses foreign _job_to_runner entries
    attacker_runner.active_jobs.add("job-victim-secret")
    hub.unregister_runner(attacker_id, reason="disconnected")

    with pytest.raises(RemoteRunnerDisconnectedError):
        await attacker_task

    # Victim's job and future in Workspace B MUST remain completely untouched
    assert not victim_task.done()
    assert victim_runner.active_jobs == {"job-victim-secret"}

    hub.handle_frame(
        victim_id,
        {
            "type": "job.result",
            "job_id": "job-victim-secret",
            "status": "ok",
            "exit_code": 0,
            "stdout_b64": _b64(b"victim-intact"),
        },
    )
    assert await victim_task == b"victim-intact"


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_010_tool_event_forgery_legacy_ws_and_error_result() -> None:
    """Verify tool_event forgery guard, legacy send() adapter, error status, and TypeError."""
    hub = RunnerWssHub()
    ws_id = uuid.uuid4()
    r1_id = uuid.uuid4()
    r2_id = uuid.uuid4()

    legacy_ws = _LegacySendWs()
    other_ws = _MockTextWs()
    hub.register_runner(r1_id, ws_id, "pool-legacy", "legacy-node", cast("Any", legacy_ws))
    hub.register_runner(r2_id, ws_id, "pool-other", "other-node", cast("Any", other_ws))

    # Non-dict frame rejected with TypeError
    with pytest.raises(TypeError, match="JSON object"):
        hub.handle_frame(r1_id, cast("Any", ["not-a-dict"]))

    # cancel_job on unknown job returns False
    assert await hub.cancel_job("non-existent-job") is False

    # Legacy send() transport + error status payload with stdout_b64
    job_task = asyncio.create_task(
        hub.dispatch_job(ws_id, "pool-legacy", {"job_id": "job-legacy-err", "execution_id": "e1"})
    )
    await legacy_ws.sent_event.wait()
    assert json.loads(legacy_ws.sent[0])["type"] == "job.dispatch"

    # Cross-runner tool event forgery rejected
    with pytest.raises(CrossRunnerJobForgeryError):
        hub.handle_frame(
            r2_id,
            {
                "type": "job.tool_event",
                "job_id": "job-legacy-err",
                "tool_name": "bash",
                "duration_ms": 1,
                "status": "ok",
            },
        )

    hub.handle_frame(
        r1_id,
        {
            "type": "job.result",
            "job_id": "job-legacy-err",
            "status": "error",
            "error_code": "SANDBOX_FAILED",
            "exit_code": 7,
            "stdout_b64": _b64(b"err-stdout"),
        },
    )
    with pytest.raises(RemoteRunnerExecutionError) as exc_info:
        await job_task
    assert exc_info.value.code == "SANDBOX_FAILED"
    assert exc_info.value.exit_code == 7
    assert exc_info.value.stdout_bytes == b"err-stdout"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_010_dispatch_enforces_max_concurrency_even_with_empty_heartbeats() -> None:
    """dispatch_job() enforces max_concurrency via select_runner() and rejects excess jobs."""
    hub = RunnerWssHub()
    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    ws = _MockTextWs()

    # Empty pool -> REMOTE_RUNNER_POOL_OFFLINE
    with pytest.raises(RemoteRunnerUnavailableError, match="REMOTE_RUNNER_POOL_OFFLINE"):
        await hub.dispatch_job(ws_id, "cap-pool", {"job_id": "j0", "execution_id": "e0"})

    runner = hub.register_runner(
        runner_id,
        ws_id,
        "cap-pool",
        "cap-node",
        cast("Any", ws),
        max_concurrency=2,
    )

    t1 = asyncio.create_task(
        hub.dispatch_job(ws_id, "cap-pool", {"job_id": "cap-j1", "execution_id": "e1"})
    )
    await asyncio.sleep(0.01)
    t2 = asyncio.create_task(
        hub.dispatch_job(ws_id, "cap-pool", {"job_id": "cap-j2", "execution_id": "e2"})
    )
    await asyncio.sleep(0.01)
    assert runner.active_jobs == {"cap-j1", "cap-j2"}

    # Spoofed empty heartbeat MUST NOT open fake capacity
    hub.handle_frame(
        runner_id,
        {"type": "heartbeat", "runner_id": str(runner_id), "active_jobs": []},
    )
    assert runner.active_jobs == {"cap-j1", "cap-j2"}

    with pytest.raises(RemoteRunnerUnavailableError, match="REMOTE_RUNNER_POOL_AT_CAPACITY"):
        await hub.dispatch_job(ws_id, "cap-pool", {"job_id": "cap-j3", "execution_id": "e3"})

    # Completing cap-j1 opens exactly one slot for cap-j3
    hub.handle_frame(
        runner_id,
        {
            "type": "job.result",
            "job_id": "cap-j1",
            "status": "ok",
            "exit_code": 0,
            "stdout_b64": _b64(b"done-1"),
        },
    )
    assert await t1 == b"done-1"

    t3 = asyncio.create_task(
        hub.dispatch_job(ws_id, "cap-pool", {"job_id": "cap-j3", "execution_id": "e3"})
    )
    await asyncio.sleep(0.01)
    assert runner.active_jobs == {"cap-j2", "cap-j3"}

    hub.handle_frame(
        runner_id,
        {
            "type": "job.result",
            "job_id": "cap-j2",
            "status": "ok",
            "exit_code": 0,
            "stdout_b64": _b64(b"done-2"),
        },
    )
    hub.handle_frame(
        runner_id,
        {
            "type": "job.result",
            "job_id": "cap-j3",
            "status": "ok",
            "exit_code": 0,
            "stdout_b64": _b64(b"done-3"),
        },
    )
    assert await t2 == b"done-2"
    assert await t3 == b"done-3"
    assert runner.active_jobs == set()
