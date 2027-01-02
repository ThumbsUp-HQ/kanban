# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for TranscriptCollector across agent harnesses (KAN-580)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from agent.context.transition_context import build_transition_context
from agent.harnesses.in_app_sdk import InAppSdkHarness
from agent.providers.base import (
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ChatTurnResponse,
    CLIRunRequest,
    CLIRunResult,
    StructuredRequest,
    StructuredResponse,
)
from agent.providers.errors import ProviderTimeout
from agent.runners.cli_pipe import CliPipeHarness, GateTimeoutError, NsjailCLISubprocessRunner


@pytest.mark.asyncio
async def test_cli_pipe_exec_process_timeout_captures_partial_streams() -> None:
    """Verify NsjailCLISubprocessRunner._exec_process drains partial stdout/stderr on timeout."""
    import os  # noqa: PLC0415
    import sys  # noqa: PLC0415

    runner = NsjailCLISubprocessRunner()
    argv = [
        sys.executable,
        "-c",
        (
            "import sys, time; "
            "sys.stdout.write('partial-out-line\\n'); sys.stdout.flush(); "
            "sys.stderr.write('partial-err-line\\n'); sys.stderr.flush(); "
            "time.sleep(5)"
        ),
    ]
    with pytest.raises(GateTimeoutError) as exc_info:
        await runner._exec_process(  # noqa: SLF001
            argv,
            stdin_bytes=b"",
            timeout_s=0.2,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        )
    err = exc_info.value
    out_b: bytes = err.partial_stdout  # type: ignore[attr-defined]
    err_b: bytes = err.partial_stderr  # type: ignore[attr-defined]
    assert "partial-out-line" in out_b.decode("utf-8", errors="replace")
    assert "partial-err-line" in err_b.decode("utf-8", errors="replace")


@pytest.mark.asyncio
async def test_cli_pipe_harness_drains_partial_streams_on_timeout() -> None:
    """Verify CliPipeHarness records partial stdout/stderr into TranscriptCollector on timeout."""

    class _TimeoutRunner:
        async def run(
            self,
            req: CLIRunRequest,
            *,
            mount_spec: object = None,
            env: dict[str, str] | None = None,
        ) -> CLIRunResult:
            del req, mount_spec, env
            err = ProviderTimeout("timed out")
            err.partial_stdout = b"partial stdout line 1\n"  # type: ignore[attr-defined]
            err.partial_stderr = b"partial stderr line 1\n"  # type: ignore[attr-defined]
            raise err

    ctx = build_transition_context(
        {
            "id": str(uuid.uuid4()),
            "project_key": "KAN",
            "from_state": "In Progress",
            "to_state": "Done",
        },
        {"key": "KAN-580", "summary": "Test", "description_markdown": "Desc"},
        {"slug": "cli-agent", "harness_kind": "cli_pipe", "cli_binary_allowlist_id": "agy"},
    )
    harness = CliPipeHarness(runner=_TimeoutRunner())
    with pytest.raises(GateTimeoutError):
        await harness.run(
            ctx,
            {
                "slug": "cli-agent",
                "harness_kind": "cli_pipe",
                "cli_binary_allowlist_id": "agy",
                "timeout_ms": 1000,
            },
        )

    tc = ctx.transcript_collector
    assert tc is not None
    assert tc.is_partial is True
    assert tc.outcome_status == "timed_out"
    assert tc.error_code == "GATE_TIMEOUT"
    assert "partial stdout line 1" in tc.harness_metadata.get("stdout_preview", "")
    assert "partial stderr line 1" in tc.harness_metadata.get("stderr_preview", "")


@pytest.mark.asyncio
async def test_in_app_sdk_tool_loop_captures_transcript() -> None:
    """Verify InAppSdkHarness records ordered turns and tool calls into TranscriptCollector."""

    class _FullMockProvider:
        def __init__(self) -> None:
            self.turn = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            del req
            self.turn += 1
            if self.turn == 1:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="Inspecting",
                        tool_calls=(
                            ChatToolCall(
                                id="call-1",
                                name="read_ticket",
                                arguments={"issue_key": "KAN-580"},
                            ),
                        ),
                    ),
                    raw_content="Inspecting",
                    done_reason="tool_calls",
                    ttft_ms=5.0,
                    total_latency_ms=10.0,
                    prompt_tokens=100,
                    completion_tokens=20,
                )
            if self.turn == 2:
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content="All good"),
                    raw_content="All good",
                    done_reason="stop",
                    ttft_ms=5.0,
                    total_latency_ms=10.0,
                    prompt_tokens=50,
                    completion_tokens=10,
                )
            verdict = {
                "schema": "kb-transition-verdict/v1",
                "decision": "approve",
                "grade": "A",
                "reason_markdown": "Verified tool loop transcript capture.",
            }
            raw = json.dumps(verdict)
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=raw),
                raw_content=raw,
                done_reason="stop",
                ttft_ms=5.0,
                total_latency_ms=10.0,
                prompt_tokens=40,
                completion_tokens=15,
            )

        async def generate_structured(self, req: StructuredRequest[Any]) -> StructuredResponse[Any]:
            del req
            raise NotImplementedError

    ctx = build_transition_context(
        {
            "id": str(uuid.uuid4()),
            "project_key": "KAN",
            "from_state": "In Progress",
            "to_state": "Done",
        },
        {"key": "KAN-580", "summary": "Test", "description_markdown": "Desc"},
        {"slug": "rc", "harness_kind": "in_app_sdk", "repo_access_mode": "none"},
    )
    harness = InAppSdkHarness(provider=_FullMockProvider())
    out = await harness.run(ctx, {"slug": "rc", "repo_access_mode": "none"})
    assert b"approve" in out
    tc = ctx.transcript_collector
    assert tc is not None
    assert tc.outcome_status == "approved"
    assert len(tc.tool_calls) == 1
    assert tc.tool_calls[0]["call_id"] == "call-1"
    assert tc.tool_calls[0]["tool_name"] == "read_ticket"
    assert tc.prompt_tokens == 190
    assert tc.completion_tokens == 45
