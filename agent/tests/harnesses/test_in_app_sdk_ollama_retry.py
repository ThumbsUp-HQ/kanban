# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: ANN401, ARG002, SLF001
"""Tests for InAppSdkHarness + Ollama malformed 500 retry, escalation, and budget release."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import subprocess
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic import HttpUrl

from agent.budget import Reservation
from agent.context.transition_context import RepoContext, build_transition_context
from agent.context.verdict import parse_verdict_output
from agent.harnesses.in_app_sdk import InAppSdkHarness, _record_provider_malformed_retries
from agent.providers.base import (
    ChatMessage,
    ChatTurnRequest,
    ChatTurnResponse,
)
from agent.providers.errors import ProviderProtocolError
from agent.providers.ollama import OllamaProvider, OllamaSettings
from agent.tools.mcp_read_tools import EphemeralMcpReadToolkit
from agent.tools.schemas import REPO_TOOL_DEFINITIONS

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


def _create_bare_repo(tmp_path: Path) -> tuple[Path, str]:
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)

    def _git(*args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=work,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    _git("init")
    _git("config", "user.name", "Tester")
    _git("config", "user.email", "tester@example.com")
    _git("config", "commit.gpgsign", "false")
    (work / "src").mkdir()
    (work / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    _git("add", ".")
    _git("commit", "-m", "seed repo")
    head_sha = _git("rev-parse", "HEAD")
    bare = tmp_path / "repo.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work), str(bare)],
        check=True,
        capture_output=True,
    )
    return bare, head_sha


class _SpyBudgetEnforcer:
    def __init__(self, *, fail_release_once: bool = False) -> None:
        self.reserved: list[Reservation] = []
        self.settled: list[tuple[Reservation, int]] = []
        self.released: list[Reservation] = []
        self._fail_release_once = fail_release_once

    async def reserve(
        self,
        ws: uuid.UUID,
        proj: uuid.UUID | None,
        cfg: uuid.UUID,
        estimate_tokens: int,
        session: Any = None,
    ) -> Reservation:
        res = Reservation(
            id=uuid.uuid4(),
            workspace_id=ws,
            project_id=proj,
            provider_config_id=cfg,
            estimate_tokens=estimate_tokens,
            reserved_ledger_ids=(uuid.uuid4(),),
        )
        self.reserved.append(res)
        return res

    async def settle(self, res: Reservation, actual_tokens: int, session: Any = None) -> None:
        self.settled.append((res, actual_tokens))

    async def release(self, res: Reservation, session: Any = None) -> None:
        self.released.append(res)
        if self._fail_release_once:
            self._fail_release_once = False
            msg = "simulated db release failure"
            raise RuntimeError(msg)


def _make_ollama_provider(
    responses: list[httpx.Response],
    seen_chat_requests: list[httpx.Request],
) -> OllamaProvider:
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/api/ps"):
            return httpx.Response(200, json={"models": []})
        if request.url.path.endswith("/api/show"):
            return httpx.Response(
                200,
                json={
                    "capabilities": ["tools"],
                    "model_info": {"general.context_length": 32_768},
                },
            )
        seen_chat_requests.append(request)
        return queue.pop(0)

    settings = OllamaSettings(
        base_url=HttpUrl("http://127.0.0.1:11434"),
        allowed_ollama_cidrs=(ipaddress.ip_network("127.0.0.0/8"),),
        model_allowlist=("qwen3:30b",),
        num_ctx=32_768,
    )
    return OllamaProvider(settings, transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fast_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)


@pytest.mark.asyncio
async def test_in_app_sdk_ollama_single_retry_recovers_and_records_telemetry(
    tmp_path: Path,
) -> None:
    """KAN-845: Ollama transient 500 recovers in-place; harness logs retry telemetry."""
    bare_path, head_sha = _create_bare_repo(tmp_path)
    seen: list[httpx.Request] = []
    verdict_json = json.dumps(
        {
            "schema": "kb-transition-verdict/v1",
            "decision": "approve",
            "grade": "A",
            "cited_files": ["src/app.py"],
            "dod_checks": ["DoD 1: Verified src/app.py via repo_read_file -> PASS"],
            "adversarial_checks": ["Verified malformed 500 recovery under read-only gate"],
            "reason_markdown": (
                "Inspected src/app.py via repo_read_file after transient Ollama 500 retry; "
                "all Definition of Done checks passed."
            ),
        }
    )
    provider = _make_ollama_provider(
        [
            # Turn 1 attempt 1 -> transient 500 malformed tool-call JSON
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
            # Turn 1 attempt 2 (in-place Ollama retry) -> tool call
            httpx.Response(
                200,
                json={
                    "model": "qwen3:30b",
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "type": "function",
                                "function": {
                                    "name": "repo_read_file",
                                    "arguments": {"path": "src/app.py"},
                                },
                            }
                        ],
                    },
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 20,
                    "eval_count": 10,
                },
            ),
            # Turn 2 -> ready for final verdict
            httpx.Response(
                200,
                json={
                    "model": "qwen3:30b",
                    "message": {"role": "assistant", "content": "ready"},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 25,
                    "eval_count": 5,
                },
            ),
            # Final verdict turn
            httpx.Response(
                200,
                json={
                    "model": "qwen3:30b",
                    "message": {"role": "assistant", "content": verdict_json},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 30,
                    "eval_count": 15,
                },
            ),
        ],
        seen,
    )

    budget = _SpyBudgetEnforcer()
    harness = InAppSdkHarness(
        provider=provider,
        budget_enforcer=budget,  # type: ignore[arg-type]
    )
    agent_def = {
        "slug": "reality-checker",
        "workspace_id": uuid.uuid4(),
        "provider_config_id": uuid.uuid4(),
        "repo_access_mode": "read-only",
        "provider_kind": "ollama",
        "model": "qwen3:30b",
        "timeout_ms": 60_000,
    }
    ctx = build_transition_context(
        {"id": "exec-845-ok", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-845", "summary": "Ollama retry recovery"},
        agent_def,
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    out = await harness.run(ctx, agent_def)
    parsed = parse_verdict_output(out, ctx)
    assert parsed.verdict.decision == "approve"
    assert parsed.verdict.grade == "A"
    assert len(seen) == 4
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.harness_metadata["provider_malformed_retries"] == 1
    assert len(budget.reserved) == 1
    assert len(budget.settled) == 1
    assert budget.released == []


@pytest.mark.asyncio
async def test_in_app_sdk_persistent_malformed_500_raises_and_releases_once(
    tmp_path: Path,
) -> None:
    """KAN-845: Persistent MALFORMED_PROVIDER_OUTPUT raises (not Grade F) and releases once."""
    bare_path, head_sha = _create_bare_repo(tmp_path)
    seen: list[httpx.Request] = []
    # Turn 1: 500 x2 (Ollama exhausts its 1 retry and raises MALFORMED_PROVIDER_OUTPUT)
    # Turn 2 (harness malformed_provider_retry): 500 x2 (exhausts again -> harness must raise!)
    provider = _make_ollama_provider(
        [
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
        ],
        seen,
    )
    budget = _SpyBudgetEnforcer()
    harness = InAppSdkHarness(
        provider=provider,
        budget_enforcer=budget,  # type: ignore[arg-type]
    )
    agent_def = {
        "slug": "reality-checker",
        "workspace_id": uuid.uuid4(),
        "provider_config_id": uuid.uuid4(),
        "repo_access_mode": "read-only",
        "provider_kind": "ollama",
        "model": "qwen3:30b",
        "timeout_ms": 60_000,
    }
    ctx = build_transition_context(
        {
            "id": "exec-845-fail",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
        },
        {"key": "KAN-845", "summary": "Persistent 500"},
        agent_def,
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    with pytest.raises(ProviderProtocolError) as ei:
        await harness.run(ctx, agent_def)
    assert ei.value.code == "MALFORMED_PROVIDER_OUTPUT"
    assert len(seen) == 4
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.outcome_status == "error"
    assert ctx.transcript_collector.error_code == "MALFORMED_PROVIDER_OUTPUT"
    assert len(budget.reserved) == 1
    assert len(budget.released) == 1
    assert budget.released[0] == budget.reserved[0]
    assert budget.settled == []


@pytest.mark.asyncio
async def test_in_app_sdk_metadata_read_only_gate_and_retry_accumulation(
    tmp_path: Path,
) -> None:
    """KAN-845: Verify read_only_gate flag, retry accumulation, and single-shot release."""
    bare_path, head_sha = _create_bare_repo(tmp_path)

    class _CountingRetryProvider:
        def __init__(self) -> None:
            self.requests: list[ChatTurnRequest] = []

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            self.requests.append(req)
            if req.response_model is not None:
                raw = json.dumps(
                    {
                        "decision": "approve",
                        "grade": "A",
                        "reason_markdown": "Approved cleanly.",
                    }
                )
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=raw),
                    raw_content=raw,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                    malformed_retries=1,
                )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="done"),
                raw_content="done",
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=10,
                completion_tokens=5,
                malformed_retries=1,
            )

    provider = _CountingRetryProvider()
    harness = InAppSdkHarness(provider=provider)
    ctx = build_transition_context(
        {"id": "exec-845-acc", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-845", "summary": "Accumulate retries"},
        {"slug": "custom-gate", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    # 1. read_only_gate=True sets metadata flag when repo_access_mode is read-only/none
    await harness.run(ctx, {"slug": "custom-gate", "repo_access_mode": "none"})
    assert provider.requests[0].metadata.get("read_only_gate") is True
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.harness_metadata["provider_malformed_retries"] == 2

    # 2. read_only_gate=False suppresses read_only_gate metadata flag
    provider.requests.clear()
    await harness._run_tool_loop(
        provider,
        ctx,
        model_name="qwen3:30b",
        system_prompt="Check",
        user_message="Check",
        agent_slug="custom-gate",
        cutoff_ms=30_000,
        tools=REPO_TOOL_DEFINITIONS,
        repo_toolkit=None,
        mcp_toolkit=EphemeralMcpReadToolkit(None, None),
        read_only_gate=False,
    )
    assert "read_only_gate" not in provider.requests[0].metadata
    assert ctx.transcript_collector.harness_metadata["provider_malformed_retries"] == 4
    _record_provider_malformed_retries(None, object())

    # 3. If budget_enforcer.release raises once, reservation was cleared before await (single-shot)
    class _FailingProvider:
        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            if req.tools:
                msg = "bad wire"
                raise ProviderProtocolError(msg, code="MALFORMED_PROVIDER_OUTPUT")
            msg = "final failed"
            raise ProviderProtocolError(msg, code="MALFORMED_PROVIDER_OUTPUT")

    budget = _SpyBudgetEnforcer(fail_release_once=True)
    harness2 = InAppSdkHarness(
        provider=_FailingProvider(),
        budget_enforcer=budget,  # type: ignore[arg-type]
    )
    ctx2 = build_transition_context(
        {"id": "exec-845-rel", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-845", "summary": "Single release guard"},
        {"slug": "custom-gate", "repo_access_mode": "none"},
    )
    with pytest.raises(RuntimeError, match="simulated db release failure"):
        await harness2.run(
            ctx2,
            {
                "slug": "custom-gate",
                "workspace_id": uuid.uuid4(),
                "provider_config_id": uuid.uuid4(),
                "repo_access_mode": "none",
                "timeout_ms": 60_000,
            },
        )
    assert len(budget.released) == 1
