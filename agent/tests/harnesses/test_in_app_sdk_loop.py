# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: ANN401, ARG002, SLF001
"""Tests for pre-loop proof git verification and final-verdict deadline reserve (KAN-593)."""

from __future__ import annotations

import json
import subprocess
import time
import uuid
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from agent.budget import Reservation
from agent.context.transition_context import (
    RepoContext,
    build_transition_context,
)
from agent.context.verdict import parse_verdict_output
from agent.harnesses import in_app_sdk
from agent.harnesses.context_compressor import (
    compress_older_tool_messages,
    compute_context_budgets,
)
from agent.harnesses.in_app_sdk import (
    FINAL_VERDICT_RESERVE_MS,
    InAppSdkHarness,
    compute_final_verdict_reserve_ms,
)
from agent.providers.base import (
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ChatTurnResponse,
)
from agent.providers.errors import (
    EgressDenied,
    ProviderHTTPError,
    ProviderPolicyError,
    ProviderProtocolError,
    ProviderSafetyBlock,
    ProviderSchemaError,
    ProviderTimeout,
    ProviderUnavailable,
)
from agent.tools.mcp_read_tools import EphemeralMcpReadToolkit
from agent.tools.repo_tools import BareGitRepoToolkit
from agent.tools.schemas import REPO_TOOL_DEFINITIONS


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


def _valid_report_markdown() -> str:
    return (
        "# Integration Agent Reality-Based Report\n\n"
        "## Reality Check Validation\n"
        "- Validated against committed repository tree.\n\n"
        "## Complete System Evidence\n"
        "- All unit and lint artifacts committed.\n\n"
        "## Integration Testing Results\n"
        "- 100% pass rate with zero failures.\n\n"
        "## Comprehensive Issue Assessment\n"
        "- Security invariants verified.\n\n"
        "## Realistic Quality Certification\n"
        "- Verdict: READY\n"
        "- Grade: A\n\n"
        "## Deployment Readiness Assessment\n"
        "- Status: READY for merge.\n"
    )


def _create_bare_repo(
    tmp_path: Path,
    files: dict[str, bytes | str],
) -> tuple[Path, str]:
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

    for rel, content in files.items():
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")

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
    def __init__(self) -> None:
        self.reserved: list[Reservation] = []
        self.settled: list[tuple[Reservation, int]] = []
        self.released: list[Reservation] = []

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


class _RecordingToolProvider:
    def __init__(
        self,
        *,
        on_chat_turn: Any = None,
        tool_turns: int = 1,
        verdict: dict[str, Any] | None = None,
    ) -> None:
        self.requests: list[ChatTurnRequest] = []
        self.on_chat_turn = on_chat_turn
        self.tool_turns = tool_turns
        self.verdict = verdict or {
            "decision": "approve",
            "reason_markdown": (
                "Forensically inspected src/app.py directly via repo_read_file alongside "
                "committed verification proof artifacts; all DoD clauses verified cleanly."
            ),
            "grade": "A",
            "cited_files": ["src/app.py"],
            "dod_checks": [
                "DoD 1: Verified primary implementation in src/app.py via repo_read_file -> PASS"
            ],
            "adversarial_checks": [
                "Cross-checked committed proof manifest against live HEAD src/app.py (zero drift)"
            ],
        }

    async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
        self.requests.append(req)
        turn_idx = len(self.requests) - 1
        if self.on_chat_turn is not None:
            await self.on_chat_turn(req, turn_idx)
        if req.response_model is not None:
            raw = json.dumps(self.verdict)
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=raw),
                raw_content=raw,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=20,
                completion_tokens=10,
            )
        if turn_idx < self.tool_turns:
            return ChatTurnResponse(
                message=ChatMessage(
                    role="assistant",
                    content="",
                    tool_calls=(
                        ChatToolCall(
                            id=f"call-{turn_idx}",
                            name="repo_read_file",
                            arguments={"path": "src/app.py"},
                        ),
                    ),
                ),
                raw_content="",
                done_reason="tool_calls",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=15,
                completion_tokens=5,
            )
        return ChatTurnResponse(
            message=ChatMessage(role="assistant", content="ready for verdict"),
            raw_content="ready for verdict",
            done_reason="stop",
            ttft_ms=1.0,
            total_latency_ms=2.0,
            prompt_tokens=10,
            completion_tokens=5,
        )


@pytest.mark.asyncio
async def test_preloop_forged_artifacts_fail_fast_without_tool_turns(tmp_path: Path) -> None:
    """Mandatory Case 2a: 9 forged artifact paths reject deterministically in <60s with 0 turns."""
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "src/app.py": "print('ok')\n",
            "docs/qa/KAN-593/reality-checker-report.md": _valid_report_markdown(),
        },
    )
    forged_artifacts = [f"docs/qa/KAN-593/forged-{idx}.txt" for idx in range(1, 10)]
    proof = {
        "qa_dir": "docs/qa/KAN-593",
        "artifacts": forged_artifacts,
        "reality_checker": {
            "verdict": "READY",
            "grade": "A",
            "report_path": "docs/qa/KAN-593/reality-checker-report.md",
        },
        "ci_run_url": "https://github.com/ThumbsUp-HQ/kanban/actions/runs/999",
    }

    provider = _RecordingToolProvider(tool_turns=5)
    budget = _SpyBudgetEnforcer()
    harness = InAppSdkHarness(
        provider=provider,
        budget_enforcer=budget,  # type: ignore[arg-type]
    )

    execution = {
        "id": str(uuid.uuid4()),
        "project_key": "KAN",
        "from_state": "In Review",
        "to_state": "Done",
        "actor": "@agent",
        "allowed_mutable_fields": ("labels",),
    }
    issue = {"key": "KAN-593", "summary": "Forged artifacts check", "description_markdown": "Test"}
    agent_def = {
        "slug": "reality-checker",
        "workspace_id": uuid.uuid4(),
        "provider_config_id": uuid.uuid4(),
        "repo_access_mode": "read-only",
        "timeout_ms": 600_000,
        "verification_proof": proof,
    }
    repo_ctx = RepoContext(head_commit=head_sha, mirror_path=bare_path)
    ctx = build_transition_context(execution, issue, agent_def, repo_ctx)

    t0 = time.perf_counter()
    raw_output = await harness.run(ctx, agent_def)
    elapsed_s = time.perf_counter() - t0

    assert elapsed_s < 30.0
    assert len(provider.requests) == 0  # Failed fast before any LLM tool turn!
    result = parse_verdict_output(raw_output, ctx)
    assert result.decision.decision == "reject"
    assert result.decision.grade == "F"
    for missing in forged_artifacts:
        assert missing in result.decision.reason_markdown

    assert len(budget.reserved) == 1
    assert budget.settled == [(budget.reserved[0], 0)]
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.outcome_status == "rejected"
    assert len(ctx.transcript_collector.tool_calls) == 1
    assert ctx.transcript_collector.tool_calls[0]["tool_name"] == "pre_loop_proof_verify"
    assert ctx.transcript_collector.tool_calls[0]["status"] == "error"


@pytest.mark.asyncio
async def test_preloop_corrupt_report_template_rejects_fast(tmp_path: Path) -> None:
    """Mandatory Case 2b: Non-report markdown in committed report_path is rejected pre-loop."""
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "docs/qa/KAN-593/unit-test-results.txt": "10 passed\n",
            "docs/qa/KAN-593/reality-checker-report.md": "# Draft Notes\nTODO fill report\n",
        },
    )
    proof = {
        "qa_dir": "docs/qa/KAN-593",
        "artifacts": ["docs/qa/KAN-593/unit-test-results.txt"],
        "reality_checker": {
            "verdict": "READY",
            "grade": "A",
            "report_path": "docs/qa/KAN-593/reality-checker-report.md",
        },
        "ci_run_url": "https://github.com/ThumbsUp-HQ/kanban/actions/runs/999",
    }

    provider = _RecordingToolProvider(tool_turns=5)
    harness = InAppSdkHarness(provider=provider)
    ctx = build_transition_context(
        {"id": "exec-corrupt", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-593", "summary": "Corrupt report", "description_markdown": "Desc"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    raw_output = await harness.run(
        ctx,
        {
            "slug": "reality-checker",
            "repo_access_mode": "read-only",
            "verification_proof": proof,
        },
    )
    assert len(provider.requests) == 0
    result = parse_verdict_output(raw_output, ctx)
    assert result.decision.decision == "reject"
    assert result.decision.grade == "F"
    assert "failed validation" in result.decision.reason_markdown


@pytest.mark.asyncio
async def test_preloop_valid_committed_proof_passes_into_tool_loop(tmp_path: Path) -> None:
    """Valid committed artifacts and READY report pass pre-loop and inject verification note."""
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "src/app.py": "print('verified')\n",
            "docs/qa/KAN-593/unit-test-results.txt": "10 passed\n",
            "docs/qa/KAN-593/screenshots/board.png": b"\x89PNG\r\n\x1a\n",
            "docs/qa/KAN-593/reality-checker-report.md": _valid_report_markdown(),
        },
    )
    proof = {
        "qa_dir": "docs/qa/KAN-593",
        "artifacts": [
            "docs/qa/KAN-593/unit-test-results.txt",
            "docs/qa/KAN-593/screenshots/board.png",
        ],
        "reality_checker": {
            "verdict": "READY",
            "grade": "A",
            "report_path": "docs/qa/KAN-593/reality-checker-report.md",
        },
        "ci_run_url": "https://github.com/ThumbsUp-HQ/kanban/actions/runs/999",
    }

    provider = _RecordingToolProvider(tool_turns=1)
    harness = InAppSdkHarness(provider=provider)
    ctx = build_transition_context(
        {"id": "exec-valid", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-593", "summary": "Valid proof", "description_markdown": "Desc"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    raw_output = await harness.run(
        ctx,
        {
            "slug": "reality-checker",
            "repo_access_mode": "read-only",
            "verification_proof": proof,
        },
    )
    assert len(provider.requests) >= 2
    assert "PRE-LOOP PROOF VERIFICATION PASSED" in provider.requests[0].messages[1].content
    result = parse_verdict_output(raw_output, ctx)
    assert result.decision.decision == "approve"


@pytest.mark.asyncio
async def test_preloop_invalid_schema_mismatched_key_and_duck_toolkit(tmp_path: Path) -> None:
    """Pre-loop handles invalid schemas, ticket key mismatches, and duck-typed toolkits."""
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "docs/qa/KAN-593/unit-test-results.txt": "ok\n",
            "docs/qa/KAN-593/reality-checker-report.md": _valid_report_markdown(),
        },
    )
    # 1. Invalid proof schema (empty artifacts)
    provider1 = _RecordingToolProvider()
    h1 = InAppSdkHarness(provider=provider1)
    ctx1 = build_transition_context(
        {"id": "e1", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-593", "summary": "Bad schema"},
        {"slug": "rc", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )
    out1 = await h1.run(ctx1, {"verification_proof": {"artifacts": []}})
    assert parse_verdict_output(out1, ctx1).decision.decision == "reject"
    assert len(provider1.requests) == 0

    # 2. Mismatched ticket key & non-READY reality_checker block
    provider2 = _RecordingToolProvider()
    h2 = InAppSdkHarness(provider=provider2)
    ctx2 = build_transition_context(
        {"id": "e2", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-999", "summary": "Mismatch"},
        {"slug": "rc", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )
    bad_proof = {
        "qa_dir": "docs/qa/KAN-593",
        "artifacts": ["docs/qa/KAN-593/unit-test-results.txt"],
        "reality_checker": {
            "verdict": "NEEDS_WORK",
            "grade": "C",
            "report_path": "docs/qa/KAN-593/reality-checker-report.md",
        },
        "ci_run_url": "https://github.com/ThumbsUp-HQ/kanban/actions/runs/1",
    }
    out2 = await h2.run(ctx2, {"verification_proof": bad_proof})
    res2 = parse_verdict_output(out2, ctx2)
    assert res2.decision.decision == "reject"
    assert "does not match expected ticket key" in res2.decision.reason_markdown
    assert "NEEDS_WORK" in res2.decision.reason_markdown

    # 3. Duck-typed toolkit using repo_read_file with line prefixes
    class _DuckToolkit:
        head_commit = "b" * 40

        async def repo_tree(self, path: str = "", max_depth: int = 3) -> str:
            if path == "docs/qa/KAN-593" and max_depth == 6:
                return "[TRUNCATED]"
            if path in {
                "docs/qa/KAN-593/unit-test-results.txt",
                "docs/qa/KAN-593/reality-checker-report.md",
            }:
                return f"100644 blob {'b' * 40}\t{path}"
            return ""

        async def repo_read_file(self, path: str, start_line: int = 1, end_line: int = 200) -> str:
            del start_line, end_line
            lines = _valid_report_markdown().splitlines()
            return "\n".join(f"{idx:4d} | {ln}" for idx, ln in enumerate(lines, start=1))

    duck_proof = {
        "qa_dir": "docs/qa/KAN-593",
        "artifacts": ["docs/qa/KAN-593/unit-test-results.txt"],
        "reality_checker": {
            "verdict": "READY",
            "grade": "A",
            "report_path": "docs/qa/KAN-593/reality-checker-report.md",
        },
        "ci_run_url": "https://github.com/ThumbsUp-HQ/kanban/actions/runs/1",
    }
    duck_res = await in_app_sdk._verify_repo_proof(
        _DuckToolkit(),  # type: ignore[arg-type]
        duck_proof,
        expected_ticket_key="KAN-593",
    )
    assert duck_res.valid is True


def test_compute_final_verdict_reserve_ms_scaling() -> None:
    """FINAL_VERDICT_RESERVE_MS scales proportionally at 30% across cutoffs (>=90s at >=300s)."""
    assert FINAL_VERDICT_RESERVE_MS >= 90_000
    assert compute_final_verdict_reserve_ms(300_000) == FINAL_VERDICT_RESERVE_MS
    assert compute_final_verdict_reserve_ms(600_000) == 180_000
    assert compute_final_verdict_reserve_ms(30_000) == 9_000
    assert compute_final_verdict_reserve_ms(1_000) == 300
    assert compute_final_verdict_reserve_ms(0) == 0


@pytest.mark.asyncio
async def test_deadline_reserve_exits_tool_loop_for_final_verdict_turn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 3: Entering cutoff_ms - FINAL_VERDICT_RESERVE_MS exits loop into FINAL VERDICT TURN."""
    bare_path, head_sha = _create_bare_repo(tmp_path, {"src/main.py": "x = 1\n"})
    fake_clock = [1000.0]

    def _fake_perf_counter() -> float:
        return fake_clock[0]

    monkeypatch.setattr(time, "perf_counter", _fake_perf_counter)

    async def _advance_clock(req: ChatTurnRequest, turn_idx: int) -> None:
        if req.response_model is None and turn_idx == 0:
            # Advance elapsed time right to cutoff_ms - FINAL_VERDICT_RESERVE_MS (210s of 300s)
            fake_clock[0] += (300_000 - FINAL_VERDICT_RESERVE_MS) / 1000.0

    provider = _RecordingToolProvider(
        on_chat_turn=_advance_clock,
        tool_turns=7,
        verdict={
            "decision": "reject",
            "reason_markdown": "Grade: F - Deadline reserve reached before full proof read.",
            "grade": "F",
            "cited_files": ["src/main.py"],
        },
    )
    harness = InAppSdkHarness(provider=provider, max_turns=7)
    ctx = build_transition_context(
        {"id": "exec-reserve", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-593", "summary": "Deadline reserve", "description_markdown": "Desc"},
        {"slug": "reality-checker", "repo_access_mode": "read-only", "timeout_ms": 300_000},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    repo_toolkit = BareGitRepoToolkit(mirror_path=bare_path, head_commit=head_sha)
    mcp_toolkit = EphemeralMcpReadToolkit(None, None)

    parsed, raw_json, _p, _c = await harness._run_tool_loop(
        provider,
        ctx,
        model_name="test-model",
        system_prompt="Check",
        user_message=ctx.yaml_bytes.decode("utf-8"),
        agent_slug="reality-checker",
        cutoff_ms=300_000,
        tools=REPO_TOOL_DEFINITIONS,
        repo_toolkit=repo_toolkit,
        mcp_toolkit=mcp_toolkit,
    )

    # Exactly 1 tool turn + 1 FINAL VERDICT TURN (never reached turn 1..6!)
    assert len(provider.requests) == 2
    assert provider.requests[0].tools == REPO_TOOL_DEFINITIONS
    final_req = provider.requests[1]
    assert final_req.tools == ()
    assert final_req.response_model is not None
    assert final_req.ttft_deadline_ms == FINAL_VERDICT_RESERVE_MS
    assert any("Deadline reserve reached" in m.content for m in final_req.messages)
    assert "FINAL VERDICT TURN" in final_req.messages[-1].content
    assert parsed.decision == "reject"
    assert parsed.grade == "F"
    assert json.loads(raw_json)["decision"] == "reject"


@pytest.mark.asyncio
async def test_deadline_reserve_handles_provider_timeout_inside_and_before_reserve(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ProviderTimeout inside reserve falls back to FINAL VERDICT TURN; earlier timeout raises."""
    bare_path, head_sha = _create_bare_repo(tmp_path, {"src/main.py": "x = 1\n"})
    fake_clock = [0.0]
    monkeypatch.setattr(time, "perf_counter", lambda: fake_clock[0])

    class _TimeoutAtReserveProvider:
        def __init__(self, *, enter_reserve: bool) -> None:
            self.enter_reserve = enter_reserve
            self.calls = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            self.calls += 1
            if req.response_model is not None:
                raw = json.dumps(
                    {
                        "decision": "reject",
                        "reason_markdown": "Grade: F - fallback verdict after tool TTFT.",
                        "grade": "F",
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
                )
            if self.enter_reserve:
                fake_clock[0] = 220.0  # Inside [210s, 300s) reserve window
            else:
                fake_clock[0] = 10.0  # Well before reserve window
            msg = "Simulated tool-turn timeout"
            raise ProviderTimeout(msg)

    repo_toolkit = BareGitRepoToolkit(mirror_path=bare_path, head_commit=head_sha)
    mcp_toolkit = EphemeralMcpReadToolkit(None, None)
    ctx = build_transition_context(
        {"id": "exec-pt", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-593", "summary": "ProviderTimeout reserve", "description_markdown": "Desc"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    # 1. Inside reserve window -> degrades gracefully into FINAL VERDICT TURN
    harness_ok = InAppSdkHarness(max_turns=5)
    parsed, _raw, _p, _c = await harness_ok._run_tool_loop(
        _TimeoutAtReserveProvider(enter_reserve=True),
        ctx,
        model_name="test-model",
        system_prompt="Check",
        user_message=ctx.yaml_bytes.decode("utf-8"),
        agent_slug="reality-checker",
        cutoff_ms=300_000,
        tools=REPO_TOOL_DEFINITIONS,
        repo_toolkit=repo_toolkit,
        mcp_toolkit=mcp_toolkit,
    )
    assert parsed.decision == "reject"
    assert parsed.grade == "F"

    # 2. Before reserve window -> fails closed with ProviderTimeout
    fake_clock[0] = 0.0
    with pytest.raises(ProviderTimeout):
        await harness_ok._run_tool_loop(
            _TimeoutAtReserveProvider(enter_reserve=False),
            ctx,
            model_name="test-model",
            system_prompt="Check",
            user_message=ctx.yaml_bytes.decode("utf-8"),
            agent_slug="reality-checker",
            cutoff_ms=300_000,
            tools=REPO_TOOL_DEFINITIONS,
            repo_toolkit=repo_toolkit,
            mcp_toolkit=mcp_toolkit,
        )

    # 3. Already past reserve window at loop entry -> 0 tool turns, straight to FINAL VERDICT TURN
    fake_clock[0] = 250.0
    prov_zero = _RecordingToolProvider(tool_turns=3)
    parsed_z, _raw_z, _pz, _cz = await harness_ok._run_tool_loop(
        prov_zero,
        ctx,
        model_name="test-model",
        system_prompt="Check",
        user_message=ctx.yaml_bytes.decode("utf-8"),
        agent_slug="reality-checker",
        cutoff_ms=300_000,
        tools=REPO_TOOL_DEFINITIONS,
        repo_toolkit=repo_toolkit,
        mcp_toolkit=mcp_toolkit,
        started_at_s=0.0,
    )
    assert len(prov_zero.requests) == 1
    assert prov_zero.requests[0].tools == ()
    assert parsed_z.decision == "reject"
    assert parsed_z.grade == "F"


@pytest.mark.asyncio
async def test_preloop_helpers_and_proof_edge_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover pre-loop proof helper and repo blob edge branches."""
    from types import SimpleNamespace  # noqa: PLC0415

    from kanban.issues.proof import (  # noqa: PLC0415
        RealityCheckerProof,
        VerificationProof,
        validate_ci_run_url_live,
        verify_committed_verification_proof,
    )
    from kanban.workflows import attestation_gate  # noqa: PLC0415

    # 1. _strip_line_prefixes edge cases
    assert in_app_sdk._strip_line_prefixes("") == ""
    assert in_app_sdk._strip_line_prefixes("plain text\nno numbers") == "plain text\nno numbers"
    assert in_app_sdk._strip_line_prefixes("   1 | line1\n\n   2 | line2") == "line1\n\nline2"

    # 2. _extract_transition_proof_context invalid YAML and BaseModel proof
    ctx = build_transition_context(
        {"id": "e", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-593", "summary": "S"},
        {"slug": "rc"},
    )
    proof_model = VerificationProof(
        qa_dir="docs/qa/KAN-593",
        artifacts=["docs/qa/KAN-593/unit-test-results.txt"],
        reality_checker=RealityCheckerProof(
            verdict="READY",
            grade="A",
            report_path="docs/qa/KAN-593/reality-checker-report.md",
        ),
        ci_run_url="https://github.com/ThumbsUp-HQ/kanban/actions/runs/1",
    )
    is_done, ikey, pdict = in_app_sdk._extract_transition_proof_context(
        ctx, {"verification_proof": proof_model, "to_state": "Done"}, ": [invalid: yaml"
    )
    assert is_done is True
    assert ikey is None
    assert pdict is not None
    assert pdict["qa_dir"] == "docs/qa/KAN-593"

    # 3. _collect_qa_dir_blobs / _repo_blob_exists / _read_repo_blob_text edge cases
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "docs/qa/KAN-593/binary-report.md": b"bad\x00binary",
            "docs/qa/KAN-593/big-report.md": "x" * (in_app_sdk._MAX_RAW_PROOF_BLOB_BYTES + 10),
        },
    )
    tk = BareGitRepoToolkit(mirror_path=bare_path, head_commit=head_sha)
    assert await in_app_sdk._collect_qa_dir_blobs(tk, "") == set()
    assert await in_app_sdk._collect_qa_dir_blobs(tk, ".git/secret") == set()
    assert await in_app_sdk._collect_qa_dir_blobs(tk, "../escape") == set()
    assert await in_app_sdk._repo_blob_exists(tk, "../escape", set()) is False
    assert await in_app_sdk._repo_blob_exists(tk, ".env", set()) is False
    assert await in_app_sdk._repo_blob_exists(tk, "docs/qa/KAN-593/missing.txt", set()) is False

    with pytest.raises(ValueError, match="restricted"):
        await in_app_sdk._read_repo_blob_text(tk, ".env")
    with pytest.raises(ValueError, match="not found"):
        await in_app_sdk._read_repo_blob_text(tk, "docs/qa/KAN-593/nope.md")
    with pytest.raises(ValueError, match="binary"):
        await in_app_sdk._read_repo_blob_text(tk, "docs/qa/KAN-593/binary-report.md")
    with pytest.raises(ValueError, match="exceeds maximum size"):
        await in_app_sdk._read_repo_blob_text(tk, "docs/qa/KAN-593/big-report.md")

    # 4. verify_committed_verification_proof handles path_exists exception cleanly
    async def _boom_exists(_path: str) -> bool:
        msg = "git error"
        raise RuntimeError(msg)

    async def _never_read(_path: str) -> str:
        return ""

    res_err = await verify_committed_verification_proof(
        proof_model,
        expected_ticket_key="KAN-593",
        head_commit=head_sha,
        path_exists=_boom_exists,
        read_text=_never_read,
    )
    assert res_err.valid is False
    assert any("Error checking committed path" in f for f in res_err.invalid_findings)

    # 5. expected_ticket_key=None branch + validate_ci_run_url_live branches
    res_no_key = await verify_committed_verification_proof(
        proof_model,
        expected_ticket_key=None,
        head_commit=head_sha,
        path_exists=_boom_exists,
        read_text=_never_read,
    )
    assert res_no_key.valid is False

    async def _ok_ci(*_a: object, **_k: object) -> SimpleNamespace:
        return SimpleNamespace(verified=True, error_detail=None)

    monkeypatch.setattr(attestation_gate, "verify_live_ci_check_run", _ok_ci)
    assert (
        await validate_ci_run_url_live(
            "https://github.com/ThumbsUp-HQ/kanban/actions/runs/1", head_sha
        )
        == "https://github.com/ThumbsUp-HQ/kanban/actions/runs/1"
    )

    async def _fail_ci(*_a: object, **_k: object) -> SimpleNamespace:
        return SimpleNamespace(verified=False, error_detail="check failed")

    monkeypatch.setattr(attestation_gate, "verify_live_ci_check_run", _fail_ci)
    with pytest.raises(ValueError, match="Live CI check-run verification failed"):
        await validate_ci_run_url_live(
            "https://github.com/ThumbsUp-HQ/kanban/actions/runs/1", head_sha
        )


@pytest.mark.asyncio
async def test_final_verdict_turn_uses_full_watermark_and_scaled_digest_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify final verdict turn stops halving watermark and scales max_digest_bytes."""
    captured_calls: list[dict[str, Any]] = []
    real_compress = compress_older_tool_messages

    def _spy_compress(*args: Any, **kwargs: Any) -> Any:
        captured_calls.append(dict(kwargs))
        return real_compress(*args, **kwargs)

    monkeypatch.setattr(in_app_sdk, "compress_older_tool_messages", _spy_compress)

    bare_path, head_sha = _create_bare_repo(tmp_path, {"README.md": "hello\n"})
    ctx = build_transition_context(
        {"to_state": "Done"},
        {"key": "KAN-999", "summary": "Watermark test"},
        {"slug": "rc"},
        repo_context=RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _ImmediateVerdictProvider:
        def __init__(self) -> None:
            self.final_request: ChatTurnRequest | None = None

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            if not req.tools:
                self.final_request = req
                payload = json.dumps(
                    {
                        "schema": "kb-transition-verdict/v1",
                        "decision": "reject",
                        "grade": "F",
                        "reason_markdown": "Missing primary proof.",
                        "cited_files": ["README.md"],
                        "dod_checks": [],
                        "adversarial_checks": [],
                    }
                )
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=payload),
                    raw_content=payload,
                    prompt_tokens=100,
                    completion_tokens=40,
                    done_reason="stop",
                    ttft_ms=1,
                    total_latency_ms=1,
                )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="done"),
                raw_content="done",
                prompt_tokens=100,
                completion_tokens=10,
                done_reason="stop",
                ttft_ms=1,
                total_latency_ms=1,
            )

    harness = InAppSdkHarness(max_turns=1)

    for num_ctx, wm_arg, expected_digest_bytes in (
        (None, 20_000, 2_048),
        (16_384, 20_000, 1_024),
        (8_192, 20_000, 512),
    ):
        captured_calls.clear()
        provider = _ImmediateVerdictProvider()
        await harness._run_tool_loop(
            provider=provider,
            model_name="stub-model",
            system_prompt="sys",
            user_message="user",
            ctx=ctx,
            tools=REPO_TOOL_DEFINITIONS,
            repo_toolkit=None,
            mcp_toolkit=EphemeralMcpReadToolkit(None, None),
            cutoff_ms=30_000,
            max_output_tokens=2_048,
            num_ctx=num_ctx,
            watermark_tokens=wm_arg,
            agent_slug="reality-checker",
            is_rc_agent=True,
        )
        assert len(captured_calls) >= 2
        final_call = captured_calls[-1]
        mid_call = captured_calls[0]
        # Final verdict turn must NOT halve effective_watermark_tokens.
        assert final_call["watermark_tokens"] == mid_call["watermark_tokens"]
        assert final_call["keep_recent_turns"] == 3
        assert mid_call["max_digest_bytes"] == expected_digest_bytes
        assert final_call["max_digest_bytes"] == expected_digest_bytes
        if num_ctx is not None:
            budget = compute_context_budgets(num_ctx)
            # Final prompt + typical repair prompt (~70 tok) stay within prompt_budget_tokens.
            assert final_call["watermark_tokens"] + 250 < budget.prompt_budget_tokens
        assert provider.final_request is not None
        assert provider.final_request.tools == ()


def _valid_approve_payload() -> str:
    return json.dumps(
        {
            "schema": "kb-transition-verdict/v1",
            "decision": "approve",
            "grade": "A",
            "reason_markdown": (
                "Forensically inspected src/app.py directly via repo_read_file alongside "
                "committed verification proof artifacts; all DoD clauses verified cleanly."
            ),
            "cited_files": ["src/app.py"],
            "dod_checks": [
                "DoD 1: Verified primary implementation in src/app.py via repo_read_file -> PASS"
            ],
            "adversarial_checks": [
                "Cross-checked committed proof manifest against live HEAD src/app.py (zero drift)"
            ],
        }
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [
        ProviderHTTPError("Gateway Timeout", status=504, code="UPSTREAM_5XX"),
        ProviderUnavailable("Provider offline"),
        ProviderPolicyError("Policy violation"),
        EgressDenied("Egress blocked"),
        ProviderSafetyBlock("Safety filter triggered"),
        RuntimeError("unexpected runtime fault"),
        ProviderProtocolError("stream exceeded cap", code="STREAM_TOO_LARGE"),
        ProviderProtocolError("line exceeded cap", code="LINE_TOO_LARGE"),
        ProviderProtocolError("redirect refused", code="REDIRECT_REFUSED"),
    ],
    ids=[
        "http-504",
        "unavailable",
        "policy-error",
        "egress-denied",
        "safety-block",
        "runtime-error",
        "stream-too-large",
        "line-too-large",
        "redirect-refused",
    ],
)
async def test_final_verdict_turn_propagates_non_schema_faults(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
) -> None:
    """Non-schema provider/runtime and hard protocol faults propagate without repair or Grade F."""
    fail_closed_called = False
    real_fail_closed = in_app_sdk._build_fail_closed_verdict

    def _spy_fail_closed(*args: Any, **kwargs: Any) -> Any:
        nonlocal fail_closed_called
        fail_closed_called = True
        return real_fail_closed(*args, **kwargs)

    monkeypatch.setattr(in_app_sdk, "_build_fail_closed_verdict", _spy_fail_closed)

    bare_path, head_sha = _create_bare_repo(tmp_path, {"src/app.py": "ok = True\n"})
    ctx = build_transition_context(
        {
            "id": "exec-final-fault",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
        },
        {
            "key": "KAN-963",
            "summary": "Final verdict fault propagation",
            "description_markdown": "Desc",
        },
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _FaultOnFinalProvider:
        def __init__(self) -> None:
            self.verdict_calls = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            if req.response_model is not None:
                self.verdict_calls += 1
                raise exc
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="done"),
                raw_content="done",
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    provider = _FaultOnFinalProvider()
    harness = InAppSdkHarness(max_turns=1)
    with pytest.raises(type(exc)):
        await harness._run_tool_loop(
            provider,
            ctx,
            model_name="test-model",
            system_prompt="Check",
            user_message=ctx.yaml_bytes.decode("utf-8"),
            agent_slug="reality-checker",
            cutoff_ms=300_000,
            tools=REPO_TOOL_DEFINITIONS,
            repo_toolkit=None,
            mcp_toolkit=EphemeralMcpReadToolkit(None, None),
        )

    assert provider.verdict_calls == 1
    assert fail_closed_called is False
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.harness_metadata["llm_turn_count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "repair_exc",
    [
        ProviderHTTPError("Gateway Timeout", status=504, code="UPSTREAM_5XX"),
        ProviderUnavailable("Provider offline"),
        RuntimeError("unexpected repair fault"),
        ProviderProtocolError("redirect refused", code="REDIRECT_REFUSED"),
    ],
    ids=["http-504", "unavailable", "runtime-error", "redirect-refused"],
)
async def test_repair_turn_propagates_non_schema_faults(
    tmp_path: Path,
    repair_exc: Exception,
) -> None:
    """KAN-963 repro: invalid JSON on final turn + provider fault on repair raises, not Grade F."""
    bare_path, head_sha = _create_bare_repo(tmp_path, {"src/app.py": "ok = True\n"})
    ctx = build_transition_context(
        {
            "id": "exec-repair-fault",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
        },
        {
            "key": "KAN-963",
            "summary": "Repair turn fault propagation",
            "description_markdown": "Desc",
        },
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _InvalidThenFaultProvider:
        def __init__(self) -> None:
            self.verdict_calls = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            if req.response_model is not None:
                self.verdict_calls += 1
                if self.verdict_calls == 1:
                    return ChatTurnResponse(
                        message=ChatMessage(role="assistant", content="not valid json"),
                        raw_content="not valid json",
                        done_reason="stop",
                        ttft_ms=1.0,
                        total_latency_ms=1.0,
                        prompt_tokens=10,
                        completion_tokens=5,
                    )
                raise repair_exc
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="done"),
                raw_content="done",
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    provider = _InvalidThenFaultProvider()
    harness = InAppSdkHarness(max_turns=1)
    with pytest.raises(type(repair_exc)):
        await harness._run_tool_loop(
            provider,
            ctx,
            model_name="test-model",
            system_prompt="Check",
            user_message=ctx.yaml_bytes.decode("utf-8"),
            agent_slug="reality-checker",
            cutoff_ms=300_000,
            tools=REPO_TOOL_DEFINITIONS,
            repo_toolkit=None,
            mcp_toolkit=EphemeralMcpReadToolkit(None, None),
        )

    assert provider.verdict_calls == 2
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.harness_metadata["llm_turn_count"] == 2


@pytest.mark.asyncio
async def test_run_records_error_and_releases_budget_on_repair_http_504(tmp_path: Path) -> None:
    """InAppSdkHarness.run() records outcome=error, UPSTREAM_5XX, and releases budget."""
    bare_path, head_sha = _create_bare_repo(tmp_path, {"src/app.py": "ok = True\n"})
    budget = _SpyBudgetEnforcer()

    class _Kan963ReproProvider:
        def __init__(self) -> None:
            self.verdict_calls = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            if req.response_model is not None:
                self.verdict_calls += 1
                if self.verdict_calls == 1:
                    return ChatTurnResponse(
                        message=ChatMessage(role="assistant", content="{broken"),
                        raw_content="{broken",
                        done_reason="stop",
                        ttft_ms=1.0,
                        total_latency_ms=1.0,
                        prompt_tokens=10,
                        completion_tokens=5,
                    )
                msg = "Gateway Timeout"
                raise ProviderHTTPError(msg, status=504, code="UPSTREAM_5XX")
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="done"),
                raw_content="done",
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    provider = _Kan963ReproProvider()
    harness = InAppSdkHarness(
        provider=provider,
        budget_enforcer=budget,  # type: ignore[arg-type]
        max_turns=1,
    )
    agent_def = {
        "slug": "reality-checker",
        "workspace_id": uuid.uuid4(),
        "provider_config_id": uuid.uuid4(),
        "repo_access_mode": "read-only",
        "timeout_ms": 300_000,
    }
    ctx = build_transition_context(
        {
            "id": str(uuid.uuid4()),
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
        },
        {"key": "KAN-963", "summary": "KAN-963 repro", "description_markdown": "Desc"},
        agent_def,
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    with pytest.raises(ProviderHTTPError) as exc_info:
        await harness.run(ctx, agent_def)

    assert exc_info.value.status == 504
    assert exc_info.value.code == "UPSTREAM_5XX"
    assert provider.verdict_calls == 2
    assert len(budget.reserved) == 1
    assert budget.released == [budget.reserved[0]]
    assert budget.settled == []
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.outcome_status == "error"
    assert ctx.transcript_collector.error_code == "UPSTREAM_5XX"
    assert ctx.transcript_collector.harness_metadata["llm_turn_count"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "first_fault",
    [
        "not json at all",
        "[]",
        ProviderSchemaError("schema mismatch"),
        ProviderProtocolError("malformed chunk", code="MALFORMED_CHUNK"),
    ],
    ids=["invalid-json", "non-dict-json", "schema-error", "recoverable-protocol-error"],
)
async def test_genuine_output_errors_repair_once_and_succeed(
    tmp_path: Path,
    first_fault: str | Exception,
) -> None:
    """Genuine model output/schema errors trigger 1 repair turn and succeed when repaired."""
    bare_path, head_sha = _create_bare_repo(tmp_path, {"src/app.py": "ok = True\n"})
    ctx = build_transition_context(
        {
            "id": "exec-repair-ok",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
        },
        {"key": "KAN-963", "summary": "Repair succeeds", "description_markdown": "Desc"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _RepairSucceedsProvider:
        def __init__(self) -> None:
            self.verdict_calls = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            if req.response_model is not None:
                self.verdict_calls += 1
                if self.verdict_calls == 1:
                    if isinstance(first_fault, Exception):
                        raise first_fault
                    return ChatTurnResponse(
                        message=ChatMessage(role="assistant", content=first_fault),
                        raw_content=first_fault,
                        done_reason="stop",
                        ttft_ms=1.0,
                        total_latency_ms=1.0,
                        prompt_tokens=10,
                        completion_tokens=5,
                    )
                good = _valid_approve_payload()
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=good),
                    raw_content=good,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=12,
                    completion_tokens=8,
                )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="done"),
                raw_content="done",
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    provider = _RepairSucceedsProvider()
    harness = InAppSdkHarness(max_turns=1)
    parsed, _raw, _p, _c = await harness._run_tool_loop(
        provider,
        ctx,
        model_name="test-model",
        system_prompt="Check",
        user_message=ctx.yaml_bytes.decode("utf-8"),
        agent_slug="reality-checker",
        cutoff_ms=300_000,
        tools=REPO_TOOL_DEFINITIONS,
        repo_toolkit=None,
        mcp_toolkit=EphemeralMcpReadToolkit(None, None),
    )

    assert provider.verdict_calls == 2
    assert parsed.decision == "approve"
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.harness_metadata["final_verdict"]["repaired"] is True
    assert ctx.transcript_collector.harness_metadata["final_verdict"]["fail_closed"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault",
    [
        "not json at all",
        "[]",
        ProviderSchemaError("schema mismatch"),
        ProviderProtocolError("malformed chunk", code="MALFORMED_CHUNK"),
    ],
    ids=["invalid-json", "non-dict-json", "schema-error", "recoverable-protocol-error"],
)
async def test_double_output_errors_fail_closed_grade_f(
    tmp_path: Path,
    fault: str | Exception,
) -> None:
    """Two consecutive genuine output/schema errors fail closed with reject / Grade F."""
    bare_path, head_sha = _create_bare_repo(tmp_path, {"src/app.py": "ok = True\n"})
    ctx = build_transition_context(
        {
            "id": "exec-double-bad",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
        },
        {"key": "KAN-963", "summary": "Double bad output", "description_markdown": "Desc"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _AlwaysBadOutputProvider:
        def __init__(self) -> None:
            self.verdict_calls = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            if req.response_model is not None:
                self.verdict_calls += 1
                if isinstance(fault, Exception):
                    raise fault
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=fault),
                    raw_content=fault,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="done"),
                raw_content="done",
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    provider = _AlwaysBadOutputProvider()
    harness = InAppSdkHarness(max_turns=1)
    parsed, _raw, _p, _c = await harness._run_tool_loop(
        provider,
        ctx,
        model_name="test-model",
        system_prompt="Check",
        user_message=ctx.yaml_bytes.decode("utf-8"),
        agent_slug="reality-checker",
        cutoff_ms=300_000,
        tools=REPO_TOOL_DEFINITIONS,
        repo_toolkit=None,
        mcp_toolkit=EphemeralMcpReadToolkit(None, None),
    )

    assert provider.verdict_calls == 2
    assert parsed.decision == "reject"
    assert parsed.grade == "F"
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.harness_metadata["final_verdict"]["fail_closed"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [
        ProviderProtocolError("redirect refused", code="REDIRECT_REFUSED"),
        ProviderProtocolError("stream too large", code="STREAM_TOO_LARGE"),
        ProviderProtocolError("line too large", code="LINE_TOO_LARGE"),
        ProviderHTTPError("Gateway Timeout", status=504, code="UPSTREAM_5XX"),
    ],
    ids=["redirect-refused", "stream-too-large", "line-too-large", "http-504"],
)
async def test_non_tool_structured_verdict_reraises_hard_errors(exc: Exception) -> None:
    """Non-tool structured verdict path re-raises hard protocol errors and ProviderHTTPError."""
    budget = _SpyBudgetEnforcer()

    class _StructuredOnlyProvider:
        async def generate_structured(self, req: Any) -> Any:
            raise exc

    harness = InAppSdkHarness(
        provider=_StructuredOnlyProvider(),  # type: ignore[arg-type]
        budget_enforcer=budget,  # type: ignore[arg-type]
    )
    agent_def = {
        "slug": "reality-checker",
        "workspace_id": uuid.uuid4(),
        "provider_config_id": uuid.uuid4(),
        "repo_access_mode": "none",
        "timeout_ms": 60_000,
    }
    ctx = build_transition_context(
        {
            "id": str(uuid.uuid4()),
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
        },
        {"key": "KAN-963", "summary": "Structured hard error", "description_markdown": "Desc"},
        agent_def,
    )

    with pytest.raises(type(exc)):
        await harness.run(ctx, agent_def)

    assert len(budget.reserved) == 1
    assert budget.released == [budget.reserved[0]]
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.outcome_status == "error"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [
        ValueError("invalid json"),
        TypeError("expected dict"),
        ProviderSchemaError("schema mismatch"),
    ],
    ids=["value-error", "type-error", "schema-error"],
)
async def test_non_tool_structured_verdict_still_fails_closed_on_schema_errors(
    exc: Exception,
) -> None:
    """Non-tool structured verdict path still fails closed on ValueError/TypeError/SchemaError."""

    class _StructuredSchemaFailProvider:
        async def generate_structured(self, req: Any) -> Any:
            raise exc

    harness = InAppSdkHarness(
        provider=_StructuredSchemaFailProvider(),  # type: ignore[arg-type]
    )
    agent_def = {
        "slug": "reality-checker",
        "workspace_id": uuid.uuid4(),
        "provider_config_id": uuid.uuid4(),
        "repo_access_mode": "none",
        "timeout_ms": 60_000,
    }
    ctx = build_transition_context(
        {
            "id": str(uuid.uuid4()),
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
        },
        {"key": "KAN-963", "summary": "Structured schema error", "description_markdown": "Desc"},
        agent_def,
    )

    raw_output = await harness.run(ctx, agent_def)
    result = parse_verdict_output(raw_output, ctx)
    assert result.decision.decision == "reject"
    assert result.decision.grade == "F"
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.harness_metadata["final_verdict"]["fail_closed"] is True
