# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Agent-layer runtime & FixtureLLMProvider suite for KAN-722 / SEC-AGENT-008."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from agent.harnesses.remote_runner import RemoteRunnerHarness
from agent.providers.base import ToolCallRequest, ToolDefinition
from agent.testing.fixtures import Cassette, FixtureLLMProvider
from kanban.agents.cli_policy import CliPolicyError

if TYPE_CHECKING:
    from agent.context.transition_context import RenderedContext


class _FakeCollector:
    def __init__(self) -> None:
        self.harness_kind: str = ""
        self.harness_metadata: dict[str, object] = {}
        self.tool_calls: list[dict[str, object]] = []
        self.streams: list[tuple[str, str]] = []
        self.outcomes: list[tuple[str, bool, str | None]] = []

    def record_tool_call(self, **kwargs: object) -> None:
        self.tool_calls.append(kwargs)

    def record_stream(self, stream: str, data: str) -> None:
        self.streams.append((stream, data))

    def set_outcome(
        self,
        outcome: str,
        *,
        is_partial: bool = False,
        error_code: str | None = None,
    ) -> None:
        self.outcomes.append((outcome, is_partial, error_code))


class _FakeHub:
    def __init__(
        self,
        *,
        response: bytes = b'{"schema":"kb-transition-verdict/v1","decision":"approve"}',
        fail_exc: Exception | None = None,
        events: list[dict[str, Any]] | None = None,
    ) -> None:
        self.dispatches: list[dict[str, Any]] = []
        self.cancellations: list[str] = []
        self._response = response
        self._fail_exc = fail_exc
        self._events = events or []

    def get_job_tool_events(self, job_id: str) -> list[dict[str, Any]]:
        _ = job_id
        return list(self._events)

    async def dispatch_job(
        self,
        *,
        workspace_id: uuid.UUID,
        pool_slug: str,
        job_spec: dict[str, Any],
        timeout_s: float,
    ) -> bytes:
        self.dispatches.append(
            {
                "workspace_id": workspace_id,
                "pool_slug": pool_slug,
                "job_spec": job_spec,
                "timeout_s": timeout_s,
            }
        )
        if self._fail_exc is not None:
            raise self._fail_exc
        return self._response

    async def cancel_job(self, job_id: str, *, reason: str = "") -> None:
        self.cancellations.append(f"{job_id}:{reason}")


def _dummy_ctx(
    ws_id: uuid.UUID | None = None,
    collector: _FakeCollector | None = None,
) -> RenderedContext:
    return SimpleNamespace(  # type: ignore[return-value]
        yaml_bytes=b"issue_key: KAN-722\n",
        ephemeral_token=b"kb_agt_eph_sec008",
        workspace_id=ws_id or uuid.uuid4(),
        execution_id=f"exec-{uuid.uuid4()}",
        repo_context=None,
        transcript_collector=collector,
    )


@pytest.mark.asyncio
async def test_sec_agent_008_fixture_provider_parity() -> None:
    """Offline FixtureLLMProvider tool probe remains functional under SEC-AGENT-008."""
    cas = Cassette.model_validate(
        {
            "cassette_version": 1,
            "matcher": {},
            "tool_script": [
                {
                    "call": {
                        "tool": "kanban_validation_ping",
                        "args": {"echo_nonce": "sec-008", "probe_status": "ready"},
                    }
                }
            ],
        }
    )
    probe = await FixtureLLMProvider(cas).probe_tool_call(
        ToolCallRequest(
            model="fixture-model",
            prompt="ping",
            tools=(
                ToolDefinition(
                    name="kanban_validation_ping",
                    description="ping",
                    parameters={"type": "object", "properties": {"echo_nonce": {"type": "string"}}},
                ),
            ),
        )
    )
    assert probe.tool_calls[0].arguments["echo_nonce"] == "sec-008"


@pytest.mark.asyncio
async def test_sec_agent_008_harness_runtime_argv_and_attached_short_flags_blocked() -> None:
    """RemoteRunnerHarness.run blocks tampered CLI payloads before hub dispatch."""
    hub = _FakeHub()
    harness = RemoteRunnerHarness(hub=hub)  # type: ignore[arg-type]
    ctx = _dummy_ctx()

    for bad_def in (
        {"remote_runner_pool_slug": "p", "cli_binary_allowlist_id": "python3", "cli_args": ["-c"]},
        {"remote_runner_pool_slug": "p", "cli_binary_allowlist_id": None, "cli_args": ["-p"]},
        {
            "remote_runner_pool_slug": "p",
            "cli_binary_allowlist_id": "codex",
            "cli_args_json": ["exec", "-s", "read-only", "-", "-sdanger-full-access"],
        },
        {
            "remote_runner_pool_slug": "p",
            "cli_binary_allowlist_id": "gemini-cli",
            "cli_args_json": ["-p", "-y"],
        },
    ):
        with pytest.raises(CliPolicyError):
            await harness.run(ctx, bad_def)

    assert len(hub.dispatches) == 0


@pytest.mark.asyncio
async def test_sec_agent_008_validation_probe_mode_parity() -> None:
    """validation_probe remote_runner mode enforces argv policy and runs cleanly when valid."""
    hub = _FakeHub()
    harness = RemoteRunnerHarness(hub=hub)  # type: ignore[arg-type]
    ctx = _dummy_ctx()

    out = await harness.run(
        ctx,
        {
            "remote_runner_pool_slug": "probe-pool",
            "cli_binary_allowlist_id": "gemini-cli",
            "cli_args_json": ["-p"],
        },
        execution_mode="validation_probe",
    )
    assert b"approve" in out
    assert hub.dispatches[0]["job_spec"]["agent_spec"]["execution_mode"] == "validation_probe"
    assert hub.dispatches[0]["job_spec"]["agent_spec"]["harness_kind"] == "cli_pipe"

    with pytest.raises(CliPolicyError, match="BANNED_CLI_FLAG"):
        await harness.run(
            ctx,
            {
                "remote_runner_pool_slug": "probe-pool",
                "cli_binary_allowlist_id": "gemini-cli",
                "cli_args_json": ["-p", "--approval-mode=yolo"],
            },
            execution_mode="validation_probe",
        )
    assert len(hub.dispatches) == 1


@pytest.mark.asyncio
async def test_sec_agent_008_concurrent_harness_dispatches() -> None:
    """Concurrent RemoteRunnerHarness dispatches enforce CLI policy independently."""
    hub = _FakeHub()
    harness = RemoteRunnerHarness(hub=hub)  # type: ignore[arg-type]
    good_a = harness.run(
        _dummy_ctx(),
        {
            "remote_runner_pool_slug": "p-a",
            "cli_binary_allowlist_id": "agy",
            "cli_args_json": ["-p"],
        },
    )
    bad_b = harness.run(
        _dummy_ctx(),
        {
            "remote_runner_pool_slug": "p-b",
            "cli_binary_allowlist_id": "claude-code",
            "cli_args_json": ["-p", "--permission-mode=bypassPermissions"],
        },
    )
    res_a, res_b = await asyncio.gather(good_a, bad_b, return_exceptions=True)
    assert isinstance(res_a, bytes)
    assert isinstance(res_b, CliPolicyError)
    assert len(hub.dispatches) == 1


@pytest.mark.asyncio
async def test_sec_agent_008_stop_event_and_collector_telemetry() -> None:
    """Stop-event completion, empty output, and collector event forwarding stay intact."""
    event_sample = [{"call_id": "c1", "tool_name": "kanban_read", "status": "ok"}]
    collector_ok = _FakeCollector()
    hub_ok = _FakeHub(events=event_sample)
    harness_ok = RemoteRunnerHarness(hub=hub_ok)  # type: ignore[arg-type]
    never_set = asyncio.Event()
    out = await harness_ok.run(
        _dummy_ctx(collector=collector_ok),
        {
            "workspace_id": str(uuid.uuid4()),
            "remote_runner_pool_slug": "probe-pool",
            "cli_binary_allowlist_id": "agy",
            "cli_args_json": ["-p"],
        },
        stop_event=never_set,
        execution_mode="validation_probe",
    )
    assert b"approve" in out
    assert len(collector_ok.tool_calls) == 1
    assert collector_ok.outcomes == [("completed", False, None)]

    # Empty response with collector skips stdout stream recording cleanly
    collector_empty = _FakeCollector()
    hub_empty = _FakeHub(response=b"")
    out_empty = await RemoteRunnerHarness(hub=hub_empty).run(  # type: ignore[arg-type]
        _dummy_ctx(collector=collector_empty),
        {"remote_runner_pool_slug": "probe-pool"},
    )
    assert out_empty == b""
    assert collector_empty.streams == []

    # Dispatch error with collector records partial tool events and timed_out outcome
    collector_err = _FakeCollector()
    hub_err = _FakeHub(fail_exc=TimeoutError("hub timeout"), events=event_sample)
    with pytest.raises(TimeoutError):
        await RemoteRunnerHarness(hub=hub_err).run(  # type: ignore[arg-type]
            _dummy_ctx(collector=collector_err),
            {"remote_runner_pool_slug": "probe-pool"},
        )
    assert len(collector_err.tool_calls) == 1
    assert collector_err.outcomes == [("timed_out", True, "TimeoutError")]

    await hub_ok.cancel_job("j1", reason="cleanup")
    assert hub_ok.cancellations == ["j1:cleanup"]
