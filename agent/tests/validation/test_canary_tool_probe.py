# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Comprehensive tests for canary tool-call probe core, CLI pipe SIGKILL, and remote cancel."""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from pydantic import ValidationError

if TYPE_CHECKING:
    from pathlib import Path

from agent.harnesses.remote_runner import RemoteRunnerHarness
from agent.providers.base import ChatToolCall, EmittedToolCall, ToolCallStep
from agent.remote_runner.config import RunnerConfig
from agent.remote_runner.executor import RunnerJobExecutor
from agent.runners.cli_pipe import CliPipeHarness
from agent.testing.fixtures import Cassette, FixtureCLIRunner, FixtureLLMProvider
from agent.validation import (
    CANARY_TOOL_DEFINITION,
    CANARY_TOOL_PARAMETERS_SCHEMA,
    VALIDATION_CANARY_TOOL_NAME,
    CanaryPingArgs,
    build_canary_cli_context,
    build_canary_prompt,
    generate_challenge_nonce,
    run_cli_canary_probe,
    run_provider_canary_probe,
    run_remote_runner_canary_probe,
    scrub_canary_secrets,
    validate_canary_tool_calls,
)
from kanban.runners.hub import JobDispatchFrame, RunnerWssHub
from kanban.security.validation_mcp_tokens import ValidationProbeStore


def test_canary_schema_is_strict_and_defs_free() -> None:
    """Verify canary tool schema has no $defs/$ref and enforces strict properties."""
    assert VALIDATION_CANARY_TOOL_NAME == "kanban_validation_ping"
    serialized = json.dumps(CANARY_TOOL_PARAMETERS_SCHEMA)
    assert "$defs" not in serialized
    assert "$ref" not in serialized
    assert CANARY_TOOL_PARAMETERS_SCHEMA["additionalProperties"] is False
    assert set(CANARY_TOOL_PARAMETERS_SCHEMA["required"]) == {"echo_nonce", "probe_status"}
    props = CANARY_TOOL_PARAMETERS_SCHEMA["properties"]
    assert props["echo_nonce"]["minLength"] == 16
    assert props["echo_nonce"]["maxLength"] == 128
    assert props["probe_status"]["enum"] == ["ready"]
    assert CANARY_TOOL_DEFINITION.name == VALIDATION_CANARY_TOOL_NAME


def test_canary_ping_args_pydantic_validation() -> None:
    """Verify CanaryPingArgs enforces frozen, extra=forbid, nonce length, and probe_status."""
    nonce = generate_challenge_nonce()
    assert 16 <= len(nonce) <= 128
    assert nonce != generate_challenge_nonce()

    valid = CanaryPingArgs(echo_nonce=nonce, probe_status="ready")
    assert valid.echo_nonce == nonce
    assert valid.probe_status == "ready"

    with pytest.raises(ValidationError):
        CanaryPingArgs(echo_nonce="too-short", probe_status="ready")

    with pytest.raises(ValidationError):
        CanaryPingArgs(echo_nonce="x" * 129, probe_status="ready")

    with pytest.raises(ValidationError):
        CanaryPingArgs(echo_nonce=nonce, probe_status="not_ready")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        CanaryPingArgs(echo_nonce=nonce, probe_status="ready", extra_field=1)  # type: ignore[call-arg]


def test_validate_canary_tool_calls_all_outcomes() -> None:
    """Verify validate_canary_tool_calls handles positive and all 5 deterministic failure codes."""
    nonce = generate_challenge_nonce()

    # Positive across DTO types
    res_emitted = validate_canary_tool_calls(
        [
            EmittedToolCall(
                name=VALIDATION_CANARY_TOOL_NAME,
                arguments={"echo_nonce": nonce, "probe_status": "ready"},
            )
        ],
        nonce,
    )
    assert res_emitted.valid is True
    assert res_emitted.parsed_args is not None
    assert res_emitted.parsed_args.echo_nonce == nonce

    res_chat = validate_canary_tool_calls(
        [
            ChatToolCall(
                name=VALIDATION_CANARY_TOOL_NAME,
                arguments={"echo_nonce": nonce, "probe_status": "ready"},
            )
        ],
        nonce,
    )
    assert res_chat.valid is True

    res_step = validate_canary_tool_calls(
        [
            ToolCallStep(
                tool=VALIDATION_CANARY_TOOL_NAME,
                args={"echo_nonce": nonce, "probe_status": "ready"},
            )
        ],
        nonce,
    )
    assert res_step.valid is True

    res_dict = validate_canary_tool_calls(
        [
            {
                "tool": VALIDATION_CANARY_TOOL_NAME,
                "args": {"echo_nonce": nonce, "probe_status": "ready"},
            }
        ],
        nonce,
    )
    assert res_dict.valid is True

    # Negative 1: TOOL_NOT_CALLED
    r1 = validate_canary_tool_calls([], nonce)
    assert r1.valid is False
    assert r1.error_code == "TOOL_NOT_CALLED"

    # Negative 2: MULTIPLE_TOOLS_CALLED
    valid_call = EmittedToolCall(
        name=VALIDATION_CANARY_TOOL_NAME,
        arguments={"echo_nonce": nonce, "probe_status": "ready"},
    )
    r2 = validate_canary_tool_calls([valid_call, valid_call], nonce)
    assert r2.valid is False
    assert r2.error_code == "MULTIPLE_TOOLS_CALLED"

    # Negative 3: WRONG_TOOL_CALLED
    r3 = validate_canary_tool_calls(
        [EmittedToolCall(name="read_ticket", arguments={"identifier": "KAN-1"})],
        nonce,
    )
    assert r3.valid is False
    assert r3.error_code == "WRONG_TOOL_CALLED"

    # Negative 4: SCHEMA_INVALID (missing field, extra field, wrong type, non-dict)
    r4a = validate_canary_tool_calls(
        [EmittedToolCall(name=VALIDATION_CANARY_TOOL_NAME, arguments={"echo_nonce": nonce})],
        nonce,
    )
    assert r4a.valid is False
    assert r4a.error_code == "SCHEMA_INVALID"

    r4b = validate_canary_tool_calls(
        [{"name": VALIDATION_CANARY_TOOL_NAME, "arguments": "not-a-dict"}],
        nonce,
    )
    assert r4b.valid is False
    assert r4b.error_code == "SCHEMA_INVALID"

    # Negative 5: NONCE_MISMATCH
    other_nonce = generate_challenge_nonce()
    r5 = validate_canary_tool_calls(
        [
            EmittedToolCall(
                name=VALIDATION_CANARY_TOOL_NAME,
                arguments={"echo_nonce": other_nonce, "probe_status": "ready"},
            )
        ],
        nonce,
    )
    assert r5.valid is False
    assert r5.error_code == "NONCE_MISMATCH"


def test_canary_prompt_and_scrubbing() -> None:
    """Verify canary prompt has zero workspace data and scrub_canary_secrets redacts secrets."""
    nonce = generate_challenge_nonce()
    prompt = build_canary_prompt(nonce, mcp_agent_url="https://mcp.local/mcp/agent")
    assert "repo_access_mode=none" in prompt
    assert VALIDATION_CANARY_TOOL_NAME in prompt
    assert nonce in prompt

    raw = f"nonce={nonce} bearer=kb_agt_val_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
    scrubbed = scrub_canary_secrets(raw, challenge_nonce=nonce)
    assert nonce not in scrubbed
    assert "kb_agt_val_" not in scrubbed
    assert "[REDACTED_NONCE]" in scrubbed
    assert "[REDACTED:KANBAN_KEY]" in scrubbed

    token_ba = bytearray(b"kb_agt_val_secret")
    ctx = build_canary_cli_context(
        nonce, ephemeral_token=token_ba, mcp_agent_url="http://127.0.0.1/mcp/agent"
    )
    assert b"kb-validation-probe/v1" in ctx.yaml_bytes
    assert b"repo_access_mode: none" in ctx.yaml_bytes


@pytest.mark.asyncio
async def test_run_provider_canary_probe_with_fixtures() -> None:
    """Verify run_provider_canary_probe positive and negative outcomes with FixtureLLMProvider."""
    ok_cas = Cassette.model_validate(
        {
            "cassette_version": 1,
            "matcher": {},
            "simulated_ttft_ms": 2.0,
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            "tool_script": [
                {
                    "call": {
                        "tool": VALIDATION_CANARY_TOOL_NAME,
                        "args": {"echo_nonce": "{{challenge_nonce}}", "probe_status": "ready"},
                    }
                }
            ],
        }
    )
    outcome_ok = await run_provider_canary_probe(FixtureLLMProvider(ok_cas), model="fixture-v1")
    assert outcome_ok.validation.valid is True
    assert outcome_ok.aborted_early is True
    assert outcome_ok.prompt_tokens == 20
    assert outcome_ok.completion_tokens == 10
    assert "[REDACTED_NONCE]" in outcome_ok.prompt_scrubbed
    assert outcome_ok.tool_calls[0].arguments["echo_nonce"] == "[REDACTED_NONCE]"

    not_called_cas = Cassette.model_validate(
        {"cassette_version": 1, "matcher": {}, "stream_chunks": ["hello"]}
    )
    outcome_missing = await run_provider_canary_probe(
        FixtureLLMProvider(not_called_cas), model="fixture-v1"
    )
    assert outcome_missing.validation.valid is False
    assert outcome_missing.validation.error_code == "TOOL_NOT_CALLED"
    assert outcome_missing.aborted_early is False


@pytest.mark.asyncio
async def test_run_cli_canary_probe_immediate_cancellation_and_zeroization() -> None:
    """Verify CLI canary probe forces repo_access_mode=none, cancels on canary, zeroizes token."""
    store = ValidationProbeStore()
    cas = Cassette.model_validate(
        {
            "cassette_version": 1,
            "matcher": {},
            "simulated_ttft_ms": 5000.0,
            "tool_script": [
                {
                    "call": {
                        "tool": VALIDATION_CANARY_TOOL_NAME,
                        "args": {"echo_nonce": "{{challenge_nonce}}", "probe_status": "ready"},
                    }
                }
            ],
        }
    )

    seen_tokens: list[str] = []

    def _on_tool(tool_name: str, tool_args: dict[str, Any], env: dict[str, str] | None) -> None:
        tok = (env or {}).get("KANBAN_EPHEMERAL_MCP_TOKEN", "")
        seen_tokens.append(tok)
        store.consume_and_record(tok, tool_name=tool_name, arguments=tool_args, surface="agent")

    runner = FixtureCLIRunner(cas, on_tool_call=_on_tool)
    harness = CliPipeHarness(runner=runner)

    outcome = await run_cli_canary_probe(
        harness=harness,
        agent_def={
            "cli_binary_allowlist_id": "agy",
            "cli_args_json": ["-p"],
            "repo_access_mode": "ro_vfs_mount",
            "timeout_ms": 5000,
        },
        store=store,
    )
    assert outcome.validation.valid is True
    assert outcome.aborted_early is True
    assert runner.was_cancelled is True
    assert len(seen_tokens) == 1
    assert seen_tokens[0].startswith("kb_agt_val_")
    # Token is revoked after probe completes
    assert store.introspect(seen_tokens[0], surface="agent").active is False
    # Zero workspace mount occurred
    assert runner.mount_spec is None


@pytest.mark.asyncio
async def test_run_cli_canary_probe_wrong_tool_rejected() -> None:
    """Verify CLI wrong tool sets result_event, cancels, and returns WRONG_TOOL_CALLED."""
    store = ValidationProbeStore()
    cas = Cassette.model_validate(
        {
            "cassette_version": 1,
            "matcher": {},
            "simulated_ttft_ms": 5000.0,
            "tool_script": [
                {"call": {"tool": "read_ticket", "args": {"identifier": "KAN-1"}}}
            ],
        }
    )

    def _on_tool(tool_name: str, tool_args: dict[str, Any], env: dict[str, str] | None) -> None:
        tok = (env or {}).get("KANBAN_EPHEMERAL_MCP_TOKEN", "")
        store.consume_and_record(tok, tool_name=tool_name, arguments=tool_args, surface="agent")

    runner = FixtureCLIRunner(cas, on_tool_call=_on_tool)
    harness = CliPipeHarness(runner=runner)
    outcome = await run_cli_canary_probe(
        harness=harness,
        agent_def={"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]},
        store=store,
    )
    assert outcome.validation.valid is False
    assert outcome.validation.error_code == "WRONG_TOOL_CALLED"
    assert runner.was_cancelled is True


@dataclass
class _FakeWs:
    sent_frames: list[dict[str, Any]]
    on_dispatch: Any = None

    async def send_text(self, text_data: str) -> None:
        frame = json.loads(text_data)
        self.sent_frames.append(frame)
        if frame.get("type") == "job.dispatch" and self.on_dispatch is not None:
            await self.on_dispatch(frame)


@pytest.mark.asyncio
async def test_run_remote_runner_canary_probe_cancels_job_and_rejects_missing_ws() -> None:
    """Verify RemoteRunnerHarness rejects missing workspace_id and cancels job on canary."""
    hub = RunnerWssHub()
    harness = RemoteRunnerHarness(hub=hub)
    store = ValidationProbeStore()

    # Missing workspace_id must be rejected instead of falling back to UUID(int=0)
    token_ba = bytearray(b"kb_agt_val_dummy")
    ctx_no_ws = build_canary_cli_context(generate_challenge_nonce(), ephemeral_token=token_ba)
    with pytest.raises(ValueError, match="workspace_id is required"):
        await harness.run(
            ctx_no_ws,
            {"remote_runner_pool_slug": "pool-a"},
            execution_mode="validation_probe",
        )

    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()

    async def _simulate_canary_from_runner(frame: dict[str, Any]) -> None:
        tok = frame["ephemeral_mcp_token"]
        ctx_data = yaml.safe_load(base64.b64decode(frame["context_yaml_b64"]))
        nonce = ctx_data["challenge_nonce"]
        # Schedule canary receipt on next event loop tick
        asyncio.get_running_loop().call_soon(
            lambda: store.consume_and_record(
                tok,
                tool_name=VALIDATION_CANARY_TOOL_NAME,
                arguments={"echo_nonce": nonce, "probe_status": "ready"},
                surface="agent",
            )
        )

    fake_ws = _FakeWs(sent_frames=[], on_dispatch=_simulate_canary_from_runner)
    hub.register_runner(
        runner_id=runner_id,
        workspace_id=ws_id,
        pool_slug="canary-pool",
        hostname="runner-1",
        websocket=fake_ws,  # type: ignore[arg-type]
    )

    outcome = await run_remote_runner_canary_probe(
        harness=harness,
        agent_def={
            "remote_runner_pool_slug": "canary-pool",
            "repo_access_mode": "ro_vfs_mount",
            "timeout_ms": 5000,
        },
        workspace_id=ws_id,
        store=store,
    )
    assert outcome.validation.valid is True
    assert outcome.aborted_early is True

    frame_types = [f["type"] for f in fake_ws.sent_frames]
    assert "job.dispatch" in frame_types
    assert "job.cancel" in frame_types
    dispatch_frame = next(f for f in fake_ws.sent_frames if f["type"] == "job.dispatch")
    assert dispatch_frame["agent_spec"]["repo_access_mode"] == "none"
    assert dispatch_frame["agent_spec"]["execution_mode"] == "validation_probe"
    assert dispatch_frame["agent_spec"]["mcp_allowed_tools"] == [VALIDATION_CANARY_TOOL_NAME]
    cancel_frame = next(f for f in fake_ws.sent_frames if f["type"] == "job.cancel")
    assert cancel_frame["reason"] == "validation_canary_satisfied"


@pytest.mark.asyncio
async def test_remote_executor_forces_repo_access_none_for_validation_probe(
    tmp_path: Path,
) -> None:
    """Verify RunnerJobExecutor forces repo_access_mode=none for validation_probe."""

    class _FakeCliHarness:
        async def run(
            self,
            _ctx: object,
            agent_spec: dict[str, Any],
            repo_context: object = None,
        ) -> bytes:
            captured_specs.append(agent_spec)
            assert repo_context is None
            return b"ok"

    captured_specs: list[dict[str, Any]] = []
    cfg = RunnerConfig(
        server_url="https://127.0.0.1:8443",
        client_cert_path=tmp_path / "client.crt",
        client_key_path=tmp_path / "client.key",
        ca_cert_path=tmp_path / "ca.crt",
        runner_id=uuid.uuid4(),
        repo_mounts={"bad-repo": tmp_path / "nonexistent"},
    )
    executor = RunnerJobExecutor(cfg, cli_pipe_harness_factory=_FakeCliHarness)
    ctx_b64 = base64.b64encode(b"schema: kb-validation-probe/v1\n").decode("ascii")
    frame = JobDispatchFrame(
        job_id="job-val-1",
        execution_id="exec-1",
        agent_spec={
            "harness_kind": "cli_pipe",
            "execution_mode": "validation_probe",
            "repo_access_mode": "ro_vfs_mount",
            "repo_slug": "bad-repo",
            "cli_binary_allowlist_id": "agy",
            "cli_args_json": ["-p"],
        },
        context_yaml_b64=ctx_b64,
        ephemeral_mcp_token="kb_agt_val_1234567890123456",  # noqa: S106
    )
    res = await executor.execute_job(frame)
    assert res.status == "ok"
    assert len(captured_specs) == 1
