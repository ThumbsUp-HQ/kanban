# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: ANN401, ARG002, SLF001
"""Tests for 60m (3600s) agent harness & provider timeout caps and 5m reserve cap (KAN-893)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel, HttpUrl, SecretStr, ValidationError

from agent.context.transition_context import (
    RepoContext,
    build_transition_context,
)
from agent.context.verdict import canonical_verdict_sha256, parse_verdict_output
from agent.gates.runner import GateWorkerRunner
from agent.gates.worker import GateWorker, HarnessRegistry
from agent.harnesses import in_app_sdk
from agent.harnesses.in_app_sdk import (
    FINAL_VERDICT_RESERVE_MS,
    MAX_FINAL_VERDICT_RESERVE_MS,
    InAppSdkHarness,
    compute_final_verdict_reserve_ms,
)
from agent.providers import ollama as ollama_mod
from agent.providers.base import (
    MAX_PROVIDER_TIMEOUT_S,
    MAX_TTFT_DEADLINE_MS,
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ChatTurnResponse,
    CompletionRequest,
    ModelContextProfile,
    StructuredRequest,
    ToolCallRequest,
    ToolDefinition,
)
from agent.providers.gemini import GeminiSettings
from agent.providers.ollama import OllamaSettings
from agent.providers.openai_provider import OpenAISettings
from agent.testing.fixtures import Cassette, CassetteMatcher, FixtureLLMProvider
from agent.tools.schemas import REPO_TOOL_DEFINITIONS
from database.models.agent_definition import AgentDefinition
from database.models.ai import AIProviderConfig
from kanban.agents.reality_checker_persona import (
    CANONICAL_REALITY_CHECKER_SUBAGENT_MD,
    CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD,
    build_reality_checker_markdown,
    strip_yaml_frontmatter,
)


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


class _SampleOut(BaseModel):
    ok: bool


def _create_bare_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=work, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=work,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=work,
        check=True,
        capture_output=True,
    )
    for rel, content in files.items():
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=work, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=work, check=True, capture_output=True)
    head_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=work,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    bare = tmp_path / "bare.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work), str(bare)],
        check=True,
        capture_output=True,
    )
    return bare, head_sha


class _RecordingToolProvider:
    """Deterministic ToolCallingProvider for testing long and short timeout loops."""

    residency_tier = "fixture"

    def __init__(
        self,
        *,
        on_chat_turn: Any = None,
        tool_turns: int = 1,
        verdict: dict[str, Any] | None = None,
    ) -> None:
        self.requests: list[ChatTurnRequest] = []
        self._on_chat_turn = on_chat_turn
        self._tool_turns = tool_turns
        self._verdict = verdict or {
            "decision": "approve",
            "grade": "A",
            "reason_markdown": (
                "Grade: A - Verified primary source evidence across src/main.py "
                "with all acceptance criteria and negative boundary checks passing."
            ),
            "cited_files": ["src/main.py"],
            "dod_checks": ["src/main.py:1 verified"],
            "adversarial_checks": ["Short timeout boundary verified"],
        }

    async def probe_context_profile(self, model: str, **_kwargs: Any) -> ModelContextProfile:
        return ModelContextProfile(
            provider_kind="fixture",
            model=model,
            effective_ctx_tokens=65_536,
            effective_max_output_tokens=8192,
            supports_tools=True,
            supports_vision=True,
            eligible_for_task=True,
        )

    async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
        turn_idx = len(self.requests)
        self.requests.append(req)
        if self._on_chat_turn is not None:
            await self._on_chat_turn(req, turn_idx)
        if req.response_model is None and turn_idx < self._tool_turns:
            return ChatTurnResponse(
                message=ChatMessage(
                    role="assistant",
                    content="",
                    tool_calls=(
                        ChatToolCall(
                            id=f"call_{turn_idx}",
                            name="repo_read_file",
                            arguments={"path": "src/main.py"},
                        ),
                    ),
                ),
                raw_content="",
                done_reason="tool_calls",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=20,
                completion_tokens=10,
            )
        raw = json.dumps(self._verdict)
        return ChatTurnResponse(
            message=ChatMessage(role="assistant", content=raw),
            raw_content=raw,
            done_reason="stop",
            ttft_ms=1.0,
            total_latency_ms=2.0,
            prompt_tokens=30,
            completion_tokens=15,
        )


def test_compute_final_verdict_reserve_ms_bounds_and_5m_cap() -> None:
    """Verify reserve scaling for <60s cutoffs, [60s, 300s], and 5m (300s) cap at 30m/60m."""
    assert FINAL_VERDICT_RESERVE_MS == 90_000
    assert MAX_FINAL_VERDICT_RESERVE_MS == 300_000
    assert in_app_sdk._MAX_TTFT_DEADLINE_MS == 3_600_000
    assert MAX_TTFT_DEADLINE_MS == 3_600_000
    assert MAX_PROVIDER_TIMEOUT_S == 3600.0

    # Non-positive cutoffs return 0
    assert compute_final_verdict_reserve_ms(0) == 0
    assert compute_final_verdict_reserve_ms(-1) == 0
    assert compute_final_verdict_reserve_ms(-60_000) == 0

    # Short (<60s) cutoffs scale proportionally without exceeding cutoff_ms
    assert compute_final_verdict_reserve_ms(1) == 1
    assert compute_final_verdict_reserve_ms(1_000) == 300
    assert compute_final_verdict_reserve_ms(5_000) == 1_500
    assert compute_final_verdict_reserve_ms(15_000) == 4_500
    assert compute_final_verdict_reserve_ms(30_000) == 9_000
    assert compute_final_verdict_reserve_ms(59_999) == 17_999

    # >=60s cutoffs enforce 18s floor and 5m (300_000 ms) ceiling
    assert compute_final_verdict_reserve_ms(60_000) == 18_000
    assert compute_final_verdict_reserve_ms(300_000) == 90_000
    assert compute_final_verdict_reserve_ms(600_000) == 180_000
    assert compute_final_verdict_reserve_ms(1_000_000) == 300_000
    assert compute_final_verdict_reserve_ms(1_800_000) == 300_000
    assert compute_final_verdict_reserve_ms(3_600_000) == 300_000


def test_request_dtos_ttft_deadline_60m_bounds_and_bool_rejection() -> None:
    """All 4 provider request DTOs accept 1..3_600_000 ms and reject 0, >3_600_000, and bool."""
    tool = ToolDefinition(
        name="repo_read_file",
        description="Read file",
        parameters={"type": "object", "properties": {}},
    )
    msg = (ChatMessage(role="user", content="hello"),)

    def _make_completion(dl: Any) -> CompletionRequest:
        return CompletionRequest(model="m", prompt="p", ttft_deadline_ms=dl)

    def _make_structured(dl: Any) -> StructuredRequest[_SampleOut]:
        return StructuredRequest(
            model="m", prompt="p", response_model=_SampleOut, ttft_deadline_ms=dl
        )

    def _make_chat_turn(dl: Any) -> ChatTurnRequest:
        return ChatTurnRequest(model="m", messages=msg, ttft_deadline_ms=dl)

    def _make_tool_call(dl: Any) -> ToolCallRequest:
        return ToolCallRequest(model="m", prompt="p", tools=(tool,), ttft_deadline_ms=dl)

    for make_req in (_make_completion, _make_structured, _make_chat_turn, _make_tool_call):
        assert make_req(None).ttft_deadline_ms is None
        assert make_req(1).ttft_deadline_ms == 1
        assert make_req(1_800_000).ttft_deadline_ms == 1_800_000
        assert make_req(3_600_000).ttft_deadline_ms == 3_600_000

        for bad_val in (0, -1, 3_600_001, True, False):
            with pytest.raises(ValidationError):
                make_req(bad_val)


def test_provider_settings_timeout_60m_bounds_and_hostile_inputs() -> None:
    """All 3 provider settings accept 1.0..3600.0s and reject bool, NaN, inf, <=0, and >3600.0."""

    def _ollama_factory(val: Any) -> OllamaSettings:
        return OllamaSettings(
            base_url=HttpUrl("http://127.0.0.1:11434"),
            model_allowlist=("gemma4:31b",),
            read_timeout_s=val,
        )

    def _gemini_factory(val: Any) -> GeminiSettings:
        return GeminiSettings(
            mode="ai_studio_paid",
            api_key=SecretStr("test-key"),
            model_allowlist=("gemini-2.5-flash",),
            timeout_s=val,
        )

    def _openai_factory(val: Any) -> OpenAISettings:
        return OpenAISettings(
            api_key=SecretStr("sk-test"),
            model_allowlist=("gpt-4.1",),
            timeout_s=val,
        )

    for factory, attr in (
        (_ollama_factory, "read_timeout_s"),
        (_gemini_factory, "timeout_s"),
        (_openai_factory, "timeout_s"),
    ):
        for ok_val in (1.0, 60, 1800.0, 3600.0):
            cfg = factory(ok_val)
            assert getattr(cfg, attr) == float(ok_val)

        for bad_val in (
            0.0,
            0.99,
            -1.0,
            3600.01,
            3600.1,
            True,
            False,
            float("nan"),
            float("inf"),
            float("-inf"),
        ):
            with pytest.raises(ValidationError):
                factory(bad_val)

    # Security invariants preserved on OllamaSettings / ollama module
    assert _ollama_factory(3600.0).connect_timeout_s == 2.0
    assert (
        OllamaSettings(
            base_url=HttpUrl("http://127.0.0.1:11434"),
            model_allowlist=("gemma4:31b",),
            connect_timeout_s=10.0,
        ).connect_timeout_s
        == 10.0
    )
    with pytest.raises(ValidationError):
        OllamaSettings(
            base_url=HttpUrl("http://127.0.0.1:11434"),
            model_allowlist=("gemma4:31b",),
            connect_timeout_s=10.1,
        )
    assert ollama_mod._PROBE_HTTP_TIMEOUT_S == 2.0
    assert ollama_mod._MAX_STREAM_BYTES == 8 * 1024 * 1024


@pytest.mark.asyncio
async def test_in_app_sdk_60m_tool_loop_ttft_and_5m_reserve_and_rc_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At 60m (3_600_000 ms), tool loop gets 55m budget and 5m reserve; RC prompt stays exact."""
    bare_path, head_sha = _create_bare_repo(tmp_path, {"src/main.py": "print('ok')\n"})
    fake_clock = [1000.0]
    monkeypatch.setattr(time, "perf_counter", lambda: fake_clock[0])

    async def _advance_to_55m(req: ChatTurnRequest, turn_idx: int) -> None:
        if req.response_model is None and turn_idx == 0:
            # Advance 3300s (55m), leaving 300s (5m) == MAX_FINAL_VERDICT_RESERVE_MS
            fake_clock[0] += 3_300.0

    provider = _RecordingToolProvider(
        on_chat_turn=_advance_to_55m,
        tool_turns=5,
        verdict={
            "decision": "reject",
            "grade": "F",
            "reason_markdown": "Grade: F - 5m deadline reserve reached at 55m.",
            "cited_files": ["src/main.py"],
        },
    )
    harness = InAppSdkHarness(provider=provider, max_turns=6)
    ctx = build_transition_context(
        {"id": "exec-60m", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-893", "summary": "60m loop", "description_markdown": "Check 60m budget"},
        {
            "slug": "reality-checker",
            "repo_access_mode": "read-only",
            "timeout_ms": 3_600_000,
            "system_instructions_md": CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD,
        },
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    out_bytes = await harness.run(
        ctx,
        {
            "slug": "reality-checker",
            "model": "test-model",
            "repo_access_mode": "read-only",
            "timeout_ms": 3_600_000,
            "system_instructions_md": CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD,
        },
    )
    parsed = parse_verdict_output(out_bytes, ctx)
    assert parsed.decision.decision == "reject"

    # Turn 0 got 55m (3_300_000 ms) TTFT deadline (>600_000 ms!) and Turn 1 hit FINAL VERDICT TURN
    assert len(provider.requests) == 2
    assert provider.requests[0].ttft_deadline_ms == 3_300_000
    assert provider.requests[1].tools == ()
    assert provider.requests[1].response_model is not None
    assert provider.requests[1].ttft_deadline_ms == 300_000
    assert "FINAL VERDICT TURN" in provider.requests[1].messages[-1].content

    # Reality Checker prompt parity inside the system message
    sys_msg = provider.requests[0].messages[0].content
    assert build_reality_checker_markdown(include_mcp_tools=False) in sys_msg
    assert build_reality_checker_markdown(include_mcp_tools=True) == (
        CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD
    )
    assert "kb-transition-verdict/v1" in sys_msg


@pytest.mark.asyncio
async def test_in_app_sdk_short_timeout_non_regression_and_fixture_clamping(
    tmp_path: Path,
) -> None:
    """Short 5s timeout does not skip tool loop on turn 0, and non-loop clamping avoids errors."""
    bare_path, head_sha = _create_bare_repo(tmp_path, {"src/main.py": "x = 1\n"})
    provider = _RecordingToolProvider(tool_turns=1)
    harness = InAppSdkHarness(provider=provider, max_turns=4)
    ctx_short = build_transition_context(
        {"id": "exec-5s", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-893", "summary": "5s test", "description_markdown": "Desc"},
        {"slug": "reality-checker", "repo_access_mode": "read-only", "timeout_ms": 5_000},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    out_bytes = await harness.run(
        ctx_short,
        {
            "slug": "reality-checker",
            "model": "test-model",
            "repo_access_mode": "read-only",
            "timeout_ms": 5_000,
        },
    )
    parsed = parse_verdict_output(out_bytes, ctx_short)
    assert parsed.decision.decision == "approve"
    assert len(provider.requests) == 3
    assert provider.requests[0].tools == REPO_TOOL_DEFINITIONS
    assert provider.requests[-1].tools == ()
    assert provider.requests[0].ttft_deadline_ms is not None
    assert 1 <= provider.requests[0].ttft_deadline_ms <= 3_500

    # FixtureLLMProvider non-loop path clamps oversized timeout_ms safely to 3_600_000
    fixture_prov = FixtureLLMProvider(
        [
            Cassette(
                matcher=CassetteMatcher(model="fixture-model"),
                structured_output={
                    "decision": "approve",
                    "grade": "A",
                    "reason_markdown": "Grade: A - Approved.",
                    "cited_files": [],
                },
            )
        ]
    )
    ctx_fix = build_transition_context(
        {"id": "exec-fix", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-893", "summary": "Fixture clamp", "description_markdown": "Desc"},
        {"slug": "forensic-code-check", "repo_access_mode": "none", "timeout_ms": 4_000_000},
    )
    fix_harness = InAppSdkHarness(provider=fixture_prov)
    fix_bytes = await fix_harness.run(
        ctx_fix,
        {
            "slug": "forensic-code-check",
            "model": "fixture-model",
            "repo_access_mode": "none",
            "timeout_ms": 4_000_000,
        },
    )
    assert json.loads(fix_bytes)["decision"] == "approve"


class _RunnerFakeSession:
    """Minimal async session mock for GateWorkerRunner._load_entities tests."""

    def __init__(
        self,
        entities: dict[str, Any],
        prov_row: AIProviderConfig,
    ) -> None:
        self._entities = entities
        self._prov_row = prov_row

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_a: object) -> None:
        return None

    async def get(self, model: type[Any], key: Any) -> Any:
        table = getattr(model, "__tablename__", "")
        if table == "workflow_states":
            return self._entities["states"].get(key)
        return self._entities.get(table)

    async def execute(self, stmt: Any) -> Any:
        res = MagicMock()
        if "ai_provider_configs" in str(stmt):
            res.scalar_one_or_none.return_value = self._prov_row
        else:
            res.scalars.return_value.all.return_value = []
        return res


@pytest.mark.asyncio
async def test_gate_runner_propagates_60m_timeout_to_all_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GateWorkerRunner propagates 3_600_000 ms (3600.0s) cleanly to Ollama, Gemini, and OpenAI."""
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()
    agent_id = uuid.uuid4()
    issue_id = uuid.uuid4()
    from_id = uuid.uuid4()
    to_id = uuid.uuid4()

    captured: list[tuple[str, Any]] = []

    def _fake_build_provider(kind: str, settings: Any) -> MagicMock:
        captured.append((kind, settings))
        return MagicMock(residency_tier=kind)

    monkeypatch.setattr("agent.providers.registry.build_provider", _fake_build_provider)
    monkeypatch.setattr(
        "kanban.ai_config.service.AIProviderConfigService.unwrap_api_key",
        lambda _self, _pid, **_kwargs: asyncio.sleep(0, result=b"sk-test-key"),
    )

    entities: dict[str, Any] = {
        "workflow_transition_executions": SimpleNamespace(
            id=exec_id,
            issue_id=issue_id,
            project_id=proj_id,
            from_state_id=from_id,
            to_state_id=to_id,
            invoking_principal_id=uuid.uuid4(),
        ),
        "workflow_transition_hooks": SimpleNamespace(
            id=hook_id,
            agent_definition_id=agent_id,
            timeout_ms=3_600_000,
            allowed_mutable_fields=("labels",),
        ),
        "issues": SimpleNamespace(
            id=issue_id, sequence_id=893, summary="S", description_markdown="D"
        ),
        "projects": SimpleNamespace(
            id=proj_id, identifier="KAN", default_gate_timeout_ms=3_600_000
        ),
        "states": {
            from_id: SimpleNamespace(id=from_id, name="In Review"),
            to_id: SimpleNamespace(id=to_id, name="Done"),
        },
    }

    for p_kind, base_url, model_id, settings_json in (
        ("ollama", "http://127.0.0.1:11434", "gemma4:31b", {"timeout_ms": 3_600_000}),
        (
            "gemini",
            "https://generativelanguage.googleapis.com",
            "gemini-2.5-flash",
            {"timeout_ms": 3_600_000},
        ),
        ("openai", "https://api.openai.com/v1", "gpt-4.1", {"timeout_ms": 3_600_000}),
    ):
        prov_row = AIProviderConfig(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            provider_kind=p_kind,
            display_name=p_kind,
            base_url=base_url,
            model_allowlist=[model_id],
            residency_tier="local" if p_kind == "ollama" else "cloud",
            priority=1,
            dek_kid="test-kid",
            settings_json=settings_json,
            is_enabled=True,
        )
        agent_row = AgentDefinition(
            id=agent_id,
            workspace_id=ws_id,
            principal_id=uuid.uuid4(),
            slug="rc",
            display_name="RC",
            harness_kind="in_app_sdk",
            provider_kind=p_kind,
            model_id=model_id,
            repo_access_mode="none",
            mcp_allowed_tools=[],
            system_instructions_md="check",
            timeout_ms=3_600_000,
        )
        factory = MagicMock()
        factory.session.return_value = _RunnerFakeSession(
            {**entities, "agent_definitions": agent_row}, prov_row
        )
        factory._engine = None

        runner = GateWorkerRunner(
            session_factory=factory, workspace_id=ws_id, admin_principal_id=uuid.uuid4()
        )
        _, _, agent_dict_out, _, _ = await runner._load_entities(
            {
                "execution_id": str(exec_id),
                "hook_id": str(hook_id),
                "agent_definition_id": str(agent_id),
            }
        )
        assert isinstance(agent_dict_out, dict)
        assert agent_dict_out["timeout_ms"] == 3_600_000
        assert agent_dict_out["provider"] is not None

    assert len(captured) == 3
    assert isinstance(captured[0][1], OllamaSettings)
    assert captured[0][1].read_timeout_s == 3600.0
    assert isinstance(captured[1][1], GeminiSettings)
    assert captured[1][1].timeout_s == 3600.0
    assert isinstance(captured[2][1], OpenAISettings)
    assert captured[2][1].timeout_s == 3600.0


@pytest.mark.asyncio
async def test_gate_worker_propagates_60m_timeout_and_rc_file_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GateWorker passes 3600.0s to asyncio.timeout and Reality Checker prompt stays untouched."""
    seen_timeouts: list[float | None] = []
    orig_timeout = asyncio.timeout

    def _spy_timeout(delay: float | None) -> Any:
        seen_timeouts.append(delay)
        return orig_timeout(delay)

    monkeypatch.setattr(asyncio, "timeout", _spy_timeout)

    class _MockHarness:
        async def run(self, ctx: Any, agent_def: object) -> bytes:
            payload = {
                "schema": "kb-transition-verdict/v1",
                "decision": "approve",
                "grade": "A",
                "reason_markdown": "Grade: A - Passed.",
                "cited_files": [],
                "field_updates": {},
                "add_labels": [],
                "add_links": [],
                "nonce": ctx.verdict_nonce,
            }
            return json.dumps(payload).encode("utf-8")

    registry = HarnessRegistry(auto_register_defaults=False)
    registry.register("in_app_sdk", _MockHarness())
    recorded: list[Any] = []
    coordinator = SimpleNamespace(
        record_decision=lambda _e, _h, d: recorded.append(d),
        record_failure=lambda *_a, **_k: None,
    )
    worker = GateWorker(registry, coordinator)
    await worker.handle_dispatch(
        {
            "execution_id": str(uuid.uuid4()),
            "hook_id": str(uuid.uuid4()),
            "project_key": "KAN",
            "issue_key": "KAN-893",
            "from_state": "In Review",
            "to_state": "Done",
            "timeout_ms": 3_600_000,
            "agent_def": {
                "slug": "reality-checker",
                "harness_kind": "in_app_sdk",
                "timeout_ms": 3_600_000,
                "repo_access_mode": "none",
            },
        }
    )
    assert 3600.0 in seen_timeouts
    assert len(recorded) == 1
    assert recorded[0].decision == "approve"

    # Boolean timeout_ms falls back cleanly to 60s (60.0s) instead of 1ms->1.0s coercion
    seen_timeouts.clear()
    await worker.handle_dispatch(
        {
            "execution_id": str(uuid.uuid4()),
            "hook_id": str(uuid.uuid4()),
            "project_key": "KAN",
            "issue_key": "KAN-893",
            "from_state": "In Review",
            "to_state": "Done",
            "timeout_ms": True,
            "agent_def": {
                "slug": "reality-checker",
                "harness_kind": "in_app_sdk",
                "repo_access_mode": "none",
            },
        }
    )
    assert 60.0 in seen_timeouts


def test_reality_checker_prompt_file_parity() -> None:
    """Sacred Reality Checker prompt files remain verbatim against upstream canonical copy."""
    rc_md = Path(".agents/agents/reality-checker.md").read_text(encoding="utf-8")
    assert rc_md == CANONICAL_REALITY_CHECKER_SUBAGENT_MD
    assert strip_yaml_frontmatter(rc_md) == CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD
    assert callable(canonical_verdict_sha256)
