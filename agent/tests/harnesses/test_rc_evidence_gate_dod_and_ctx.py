# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: SLF001
"""Tests for _DOD_FAIL_MARKER_RE precision and num_ctx-bounded tool compression (KAN-832)."""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING, Any

import pytest

from agent.context.transition_context import RepoContext, build_transition_context
from agent.context.verdict import parse_verdict_output
from agent.harnesses.in_app_sdk import (
    _DOD_FAIL_MARKER_RE,
    MAX_TOTAL_TOOL_OUTPUT_BYTES,
    InAppSdkHarness,
    StrictRcVerdictSchema,
    ToolCallTrace,
    _evaluate_rc_evidence_gate,
    compute_effective_tool_output_budget,
)
from agent.testing.fixtures import (
    Cassette,
    CassetteMatcher,
    CassetteToolCall,
    CassetteToolInvocation,
    FixtureLLMProvider,
)
from agent.tools.mcp_read_tools import EphemeralMcpReadToolkit
from agent.tools.repo_tools import BareGitRepoToolkit
from agent.tools.schemas import REPO_TOOL_DEFINITIONS

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from agent.providers.base import (
        ChatTurnRequest,
        ChatTurnResponse,
        ModelContextProfile,
        TaskKind,
    )


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


def _create_bare_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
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
        target.write_text(content, encoding="utf-8")
    _git("add", ".")
    _git("commit", "-m", "seed repo")
    sha = _git("rev-parse", "HEAD")
    bare = tmp_path / "repo.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work), str(bare)],
        check=True,
        capture_output=True,
    )
    return bare, sha


def _make_rc_verdict(
    *,
    dod_checks: list[str],
    cited_files: list[str] | None = None,
) -> StrictRcVerdictSchema:
    return StrictRcVerdictSchema.model_validate(
        {
            "cited_files": cited_files or ["kanban/security/parser.py:L1-L40"],
            "dod_checks": dod_checks,
            "adversarial_checks": [
                (
                    "Probed missing auth header, oversized body, and invalid token; "
                    "all fail closed with 401/400."
                )
            ],
            "reason_markdown": (
                "Independently inspected kanban/security/parser.py and negative security tests; "
                "all DoD clauses and fail-closed invariants pass without unresolved gaps."
            ),
            "grade": "A",
            "decision": "approve",
            "add_labels": [],
        }
    )


def _ok_read_traces(paths: Sequence[str] = ("kanban/security/parser.py",)) -> list[ToolCallTrace]:
    return [
        ToolCallTrace(
            tool_name="repo_read_file",
            args_redacted={"path": path},
            duration_ms=1.0,
            status="ok",
            output_bytes=400,
        )
        for path in paths
    ]


@pytest.mark.parametrize(
    "failing_dod_entry",
    [
        "DoD 1: Header signature check: FAIL",
        "DoD 1: [FAIL] Header signature check",
        "DoD 1: Negative test coverage [FAILED]",
        "DoD 1: [FAILED] Negative test coverage",
        "DoD 1: Rate-limit boundary probe -> UNVERIFIED",
        "DoD 1: UNVERIFIED",
        "DoD 1: Unit test proof: NEEDS_WORK",
        "DoD 1: [NEEDS WORK] Unit test proof",
        "DoD 1: Negative test proof: MISSING",
        "DoD 1: Evidence status -> MISSING",
        "DoD 1: Status: MISSING",
        "DoD 1: Status: MISSING (artifact not committed)",
        "DoD 1: [MISSING] Negative exploit test",
        "DoD 1: Negative exploit test (MISSING)",
        "DoD 1: Negative exploit test: MISSING - no test file found",
        "MISSING: unit-test-results.txt",
    ],
)
def test_dod_fail_marker_blocks_true_negative_verdict_markers(failing_dod_entry: str) -> None:
    """True negative failure markers in dod_checks must still block approve under INV-RC-DOD-01."""
    violations = _evaluate_rc_evidence_gate(
        _make_rc_verdict(dod_checks=[failing_dod_entry]),
        _ok_read_traces(),
    )
    assert any("INV-RC-DOD-01" in v and "FAIL/UNVERIFIED" in v for v in violations), (
        f"Expected INV-RC-DOD-01 violation for {failing_dod_entry!r}, got {violations!r}"
    )


@pytest.mark.parametrize(
    "passing_dod_entry",
    [
        "DoD 1: Fail-closed parser check: PASS",
        "DoD 2: Fast-fail schema guard rejects invalid input: PASS",
        "DoD 3: Enforces fail-safe fallback on timeout -> PASS",
        "DoD 4: Missing header rejected: PASS",
        "DoD 5: Missing-header rejection verified in parser tests: PASS",
        "DoD 6: Negative test: missing auth header returns 401 -> PASS",
        "DoD 7: Check fail-closed, fast-fail, and fail-safe boundaries -> PASS",
        "DoD 8: Status: missing header returns 401 -> PASS",
    ],
)
def test_dod_fail_marker_permits_passing_security_terminology(passing_dod_entry: str) -> None:
    """Passing dod_checks with fail-closed/fast-fail/missing prose must pass INV-RC-DOD-01."""
    violations = _evaluate_rc_evidence_gate(
        _make_rc_verdict(dod_checks=[passing_dod_entry]),
        _ok_read_traces(),
    )
    assert violations == [], f"Unexpected false downgrade for {passing_dod_entry!r}: {violations!r}"


@pytest.mark.parametrize(
    "passing_dod_entry",
    [
        (
            "DoD-2c (exact countdown warnings, never on timeouts): VERIFIED. "
            "kanban/workflows/gate_types.py:120-141 format_rework_countdown_warning emits "
            "the three exact spec strings ('This ticket is now locked and requires human "
            "intervention to clear', '...in 1 more failed attempt', '...in {remaining} more "
            "failed attempts') and None when max_attempts<=0. Timeout/system-error isolation "
            "proven by TestTimeoutAndSystemErrorNeverIncrementBreaker "
            "(unit-test-results.txt:70-73, all PASSED)."
        ),
        "PASS: 42 passed, 0 failed in unit-test-results.txt",
        "PASS: countdown warning says in 3 more failed attempts",
        "DoD 1: 0 failed tests",
        "DoD 1: 0 failed, 42 passed",
        "DoD 1: 00 failed",
        "DoD 1: 42 passed, 0 FAILED",
        "DoD 1: zero FAILED tests",
        "DoD 1: (0 FAILED)",
        "DoD 1: warnings on failed transitions -> PASS",
        "DoD 1: failed login returns 401 -> PASS",
        "DoD 1: Status: failed login returns 401 -> PASS",
        "DoD 1: unverified email rejected -> PASS",
        "DoD 1: needs work banner hidden -> PASS",
        "DoD 3: Rework breaker locks after 3 failed attempts -> PASS",
        "DoD 3: 5 failed logins -> PASS",
        "DoD 1: Error states: failed, expired tokens return 401 -> PASS",
        "DoD 1: Status: fail-closed -> PASS",
        "DoD 1: status='NEEDS_WORK' hidden -> PASS",
        "DoD 1: FAILURES=0 -> PASS",
    ],
)
def test_dod_fail_marker_permits_passing_prose_and_counts(passing_dod_entry: str) -> None:
    """Passing dod_checks prose (incl. KAN-983 DoD-2c and zero-fail counts) must not downgrade."""
    violations = _evaluate_rc_evidence_gate(
        _make_rc_verdict(dod_checks=[passing_dod_entry]),
        _ok_read_traces(),
    )
    assert violations == [], f"Unexpected false downgrade for {passing_dod_entry!r}: {violations!r}"


@pytest.mark.parametrize(
    "failing_dod_entry",
    [
        "DoD 2: auth check: fail",
        "DoD 2: auth check: failed.",
        "DoD 2: auth check: fail - missing test",
        "DoD 2: auth check -> failed (timeout)",
        "DoD 2: auth check | fail | line 20",
        "DoD 2: Status: fail",
        "DoD 2: Status: failed (timeout)",
        "DoD 2: (failed)",
        "DoD 2: [fail]",
        "FAIL: auth broken",
        "FAILED - 2 assertions",
        "DoD 1: auth check FAILED",
        "DoD 2: 1 failed",
        "DoD 2: 1 failed test",
        "DoD 2: 10 failed",
        "DoD 2: 1 failed, 41 passed",
        "DoD 2: 1 failed in pytest",
        "DoD 2: 1 failed - see log",
        "DoD 2: 1 fail, 41 passed",
        "DoD 2: 2 FAILED",
        "DoD 2: 10 FAILED",
        "DoD 1: rate limit UNVERIFIED",
        "DoD 1: unit tests NEEDS_WORK",
        "DoD 1: unit tests NEEDS WORK",
        "DoD 2: auth check: needs_work",
    ],
)
def test_dod_fail_marker_blocks_expanded_true_negative_markers(failing_dod_entry: str) -> None:
    """Expanded true negative failure markers must trigger INV-RC-DOD-01 violation."""
    violations = _evaluate_rc_evidence_gate(
        _make_rc_verdict(dod_checks=[failing_dod_entry]),
        _ok_read_traces(),
    )
    assert any("INV-RC-DOD-01" in v and "FAIL/UNVERIFIED" in v for v in violations), (
        f"Expected INV-RC-DOD-01 violation for {failing_dod_entry!r}, got {violations!r}"
    )


@pytest.mark.parametrize(
    "payload",
    [
        "DoD 1: Status: FAIL" + " " * 20_000 + "x",
        "1" + "0" * 20_000 + " " * 20_000 + "failed",
    ],
)
def test_dod_fail_marker_regex_redos_smoke(payload: str) -> None:
    """_DOD_FAIL_MARKER_RE must complete adversarial whitespace/digit inputs in < 0.1s."""
    start = time.perf_counter()
    _DOD_FAIL_MARKER_RE.search(payload)
    elapsed = time.perf_counter() - start
    assert elapsed < 0.1, f"ReDoS risk: regex took {elapsed:.4f}s on len={len(payload)}"


@pytest.mark.asyncio
async def test_tool_loop_end_to_end_dod_security_terms_approve_and_true_fail_downgrades(
    tmp_path: Path,
) -> None:
    """End-to-end tool loop approves fail-closed/missing PASS checks and downgrades : MISSING."""
    bare, head_sha = _create_bare_repo(
        tmp_path,
        {"src/auth.py": "def verify_header(h: str | None) -> bool:\n    return bool(h)\n"},
    )
    tk = BareGitRepoToolkit(mirror_path=bare, head_commit=head_sha)

    def _build_fixture(dod_checks: list[str], anchor: str) -> FixtureLLMProvider:
        cas = Cassette(
            matcher=CassetteMatcher(
                agent_slug="reality-checker",
                prompt_contains=[anchor],
            ),
            tool_script=[
                CassetteToolCall(
                    call=CassetteToolInvocation(
                        tool="repo_read_file",
                        args={"path": "src/auth.py", "start_line": 1, "end_line": 20},
                    )
                )
            ],
            final_verdict={
                "cited_files": ["src/auth.py"],
                "dod_checks": dod_checks,
                "adversarial_checks": [
                    "Tested empty/None header path; verified fail-closed rejection without leaks."
                ],
                "reason_markdown": (
                    "Read src/auth.py directly and verified fail-closed missing-header "
                    "enforcement across all DoD clauses."
                ),
                "grade": "A",
                "decision": "approve",
                "add_labels": [],
            },
        )
        return FixtureLLMProvider([cas], default_ctx_tokens=32_768)

    # 1. Passing security terminology -> remains approve (Grade A)
    pass_anchor = "KAN-832-SECURITY-TERMS-PASS"
    ctx_pass = build_transition_context(
        {
            "id": "exec-dod-pass",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
        },
        {"key": "KAN-832", "summary": pass_anchor},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare),
    )
    parsed_pass, _raw_pass, _p1, _c1 = await InAppSdkHarness()._run_tool_loop(
        _build_fixture(
            [
                "DoD 1: Fail-closed parser check: PASS",
                "DoD 2: Fast-fail and fail-safe guard active: PASS",
                "DoD 3: Missing header rejected: PASS",
            ],
            pass_anchor,
        ),
        ctx_pass,
        model_name="qwen3:32b",
        system_prompt="Audit src/auth.py",
        user_message=ctx_pass.yaml_bytes.decode("utf-8"),
        agent_slug="reality-checker",
        cutoff_ms=30_000,
        tools=REPO_TOOL_DEFINITIONS,
        repo_toolkit=tk,
        mcp_toolkit=EphemeralMcpReadToolkit(None, None),
        num_ctx=32_768,
    )
    assert parsed_pass.decision == "approve"
    assert parsed_pass.grade == "A"

    # 2. True negative marker (Status: MISSING) -> deterministically downgraded to reject (Grade F)
    fail_anchor = "KAN-832-TRUE-MISSING-FAIL"
    ctx_fail = build_transition_context(
        {
            "id": "exec-dod-fail",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
        },
        {"key": "KAN-832", "summary": fail_anchor},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare),
    )
    parsed_fail, _raw_fail, _p2, _c2 = await InAppSdkHarness()._run_tool_loop(
        _build_fixture(
            ["DoD 1: Negative test coverage: Status: MISSING"],
            fail_anchor,
        ),
        ctx_fail,
        model_name="qwen3:32b",
        system_prompt="Audit src/auth.py",
        user_message=ctx_fail.yaml_bytes.decode("utf-8"),
        agent_slug="reality-checker",
        cutoff_ms=30_000,
        tools=REPO_TOOL_DEFINITIONS,
        repo_toolkit=tk,
        mcp_toolkit=EphemeralMcpReadToolkit(None, None),
        num_ctx=32_768,
    )
    assert parsed_fail.decision == "reject"
    assert parsed_fail.grade == "F"
    assert "INV-RC-DOD-01" in parsed_fail.reason_markdown


def test_compute_effective_tool_output_budget_scales_with_num_ctx() -> None:
    """Threshold equals min(MAX_TOTAL_TOOL_OUTPUT_BYTES, int(num_ctx * 2.2)) when bounded."""
    assert MAX_TOTAL_TOOL_OUTPUT_BYTES == 262_144
    assert compute_effective_tool_output_budget(None) == 262_144
    assert compute_effective_tool_output_budget(0) == 262_144
    assert compute_effective_tool_output_budget(-32_768) == 262_144
    bool_ctx: Any = True
    assert compute_effective_tool_output_budget(bool_ctx) == 262_144
    assert compute_effective_tool_output_budget(32_768) == 72_089
    assert compute_effective_tool_output_budget(65_536) == 144_179
    assert compute_effective_tool_output_budget(131_072) == 262_144


@pytest.mark.asyncio
async def test_32k_num_ctx_compresses_cumulative_repo_reads_and_preserves_ticket_prompt(
    tmp_path: Path,
) -> None:
    """FixtureLLMProvider with num_ctx=32768 compresses >72KB reads while preserving prompt."""
    # Create 3 primary files ~30KB each (~90KB total > 72,089B 32K threshold)
    file_a = "\n".join(
        f"def search_fn_{i}(): return {i}  # padding payload alpha" for i in range(460)
    )
    file_b = "\n".join(f"def feed_fn_{i}(): return {i}  # padding payload beta" for i in range(460))
    file_c = "\n".join(
        f"def audit_fn_{i}(): return {i}  # padding payload gamma" for i in range(460)
    )

    bare, head_sha = _create_bare_repo(
        tmp_path,
        {
            "src/search.py": file_a + "\n",
            "src/activity_feed.py": file_b + "\n",
            "src/audit_log.py": file_c + "\n",
        },
    )
    tk = BareGitRepoToolkit(mirror_path=bare, head_commit=head_sha)

    prompt_anchor = "KAN-832-PINNED-INITIAL-TICKET-PROMPT-ANCHOR"
    ctx = build_transition_context(
        {"id": "exec-32k-ctx", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {
            "key": "KAN-832",
            "summary": prompt_anchor,
            "description_markdown": "Verify multi-file reads compress before 32K num_ctx overflow.",
        },
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare),
    )
    collector = ctx.transcript_collector
    assert collector is not None

    cas = Cassette(
        matcher=CassetteMatcher(
            agent_slug="reality-checker",
            prompt_contains=[prompt_anchor],
        ),
        tool_script=[
            CassetteToolCall(
                call=CassetteToolInvocation(
                    tool="repo_read_file",
                    args={"path": "src/search.py", "start_line": 1, "end_line": 500},
                )
            ),
            CassetteToolCall(
                call=CassetteToolInvocation(
                    tool="repo_read_file",
                    args={"path": "src/activity_feed.py", "start_line": 1, "end_line": 500},
                )
            ),
            CassetteToolCall(
                call=CassetteToolInvocation(
                    tool="repo_read_file",
                    args={"path": "src/audit_log.py", "start_line": 1, "end_line": 500},
                )
            ),
        ],
        final_verdict={
            "cited_files": ["src/search.py", "src/activity_feed.py", "src/audit_log.py"],
            "dod_checks": [
                "DoD 1: Fail-closed compression threshold bounded to 32K num_ctx: PASS",
                "DoD 2: Missing header rejected in audit_log path: PASS",
            ],
            "adversarial_checks": [
                (
                    "Verified >72KB multi-file repo_read_file burst compresses older tool turns "
                    "without dropping ticket prompt."
                )
            ],
            "reason_markdown": (
                "Inspected src/search.py, src/activity_feed.py, and src/audit_log.py; "
                "sliding-window compression kept initial ticket prompt intact under 32K num_ctx."
            ),
            "grade": "A",
            "decision": "approve",
            "add_labels": [],
        },
    )

    class _SpyFixtureProvider(FixtureLLMProvider):
        def __init__(self, cassettes: Sequence[Cassette]) -> None:
            super().__init__(cassettes, default_ctx_tokens=32_768)
            self.observed_requests: list[ChatTurnRequest] = []

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            self.observed_requests.append(req)
            return await super().chat_turn(req)

    fixture_provider = _SpyFixtureProvider([cas])
    harness = InAppSdkHarness()

    # Pass oversized watermark_tokens=60_000 intentionally to verify num_ctx=32_768 clamps it.
    parsed, _raw, _p, _c = await harness._run_tool_loop(
        fixture_provider,
        ctx,
        model_name="qwen3:32b",
        system_prompt="Reality Checker gate system prompt.",
        user_message=ctx.yaml_bytes.decode("utf-8"),
        agent_slug="reality-checker",
        cutoff_ms=30_000,
        tools=REPO_TOOL_DEFINITIONS,
        repo_toolkit=tk,
        mcp_toolkit=EphemeralMcpReadToolkit(None, None),
        num_ctx=32_768,
        watermark_tokens=60_000,
    )

    assert parsed.decision == "approve"
    assert parsed.grade == "A"

    # Cumulative raw tool output exceeded 72,089 bytes (~90KB total)
    total_raw_tool_bytes = sum(t.output_bytes for t in harness.last_tool_traces)
    assert total_raw_tool_bytes > 72_089

    # Compression events fired and compressed older tool outputs before final verdict turn
    comp_events = collector.harness_metadata.get("compression_events", [])
    assert comp_events, (
        "Expected sliding-window compression_events to trigger for >72KB under 32K num_ctx"
    )
    assert any(ev["compressed_messages"] >= 1 for ev in comp_events)

    final_req = fixture_provider.observed_requests[-1]
    assert final_req.num_ctx == 32_768
    # Initial system prompt and initial user ticket prompt remain intact at index 0 and 1
    assert final_req.messages[0].role == "system"
    assert final_req.messages[1].role == "user"
    assert prompt_anchor in final_req.messages[1].content

    # Prior tool turns were compressed into digests; total payload stays below 32K (~115KB)
    tool_contents = [m.content for m in final_req.messages if m.role == "tool"]
    assert any("[COMPRESSED_PRIOR_TOOL_OUTPUT " in c for c in tool_contents)
    final_payload_bytes = sum(len(m.content.encode("utf-8")) for m in final_req.messages)
    assert final_payload_bytes < 72_089


@pytest.mark.asyncio
async def test_run_inner_32k_num_ctx_records_effective_tool_output_bytes_and_preserves_prompt(
    tmp_path: Path,
) -> None:
    """InAppSdkHarness.run propagates num_ctx=32768 budget and triggers compression."""
    big_a = "\n".join(f"alpha_{i} = {i}  # large module line" for i in range(850))
    big_b = "\n".join(f"beta_{i} = {i}  # large module line" for i in range(850))
    big_c = "\n".join(f"gamma_{i} = {i}  # large module line" for i in range(850))
    bare, head_sha = _create_bare_repo(
        tmp_path,
        {"src/a.py": big_a + "\n", "src/b.py": big_b + "\n", "src/c.py": big_c + "\n"},
    )
    anchor = "KAN-832-RUN-INNER-32K-ANCHOR"
    cas = Cassette(
        matcher=CassetteMatcher(agent_slug="reality-checker", prompt_contains=[anchor]),
        tool_script=[
            CassetteToolCall(
                call=CassetteToolInvocation(
                    tool="repo_read_file",
                    args={"path": "src/a.py", "start_line": 1, "end_line": 800},
                )
            ),
            CassetteToolCall(
                call=CassetteToolInvocation(
                    tool="repo_read_file",
                    args={"path": "src/b.py", "start_line": 1, "end_line": 800},
                )
            ),
            CassetteToolCall(
                call=CassetteToolInvocation(
                    tool="repo_read_file",
                    args={"path": "src/c.py", "start_line": 1, "end_line": 800},
                )
            ),
        ],
        final_verdict={
            "cited_files": ["src/a.py", "src/b.py", "src/c.py"],
            "dod_checks": ["DoD 1: Fail-closed 32K num_ctx tool compression verified: PASS"],
            "adversarial_checks": [
                "Verified initial ticket prompt preserved across >72KB reads under 32K num_ctx."
            ],
            "reason_markdown": (
                "Inspected src/a.py, src/b.py, and src/c.py end-to-end; cumulative >72KB reads "
                "compressed cleanly while preserving the initial ticket prompt."
            ),
            "grade": "A",
            "decision": "approve",
            "add_labels": [],
        },
    )
    inner_fixture = FixtureLLMProvider([cas], default_ctx_tokens=32_768)

    class _FixtureToolAdapter:
        """Adapter implementing ToolCallingProvider protocol backed by FixtureLLMProvider."""

        provider_kind = "ollama"
        residency_tier = "local"

        def __init__(self, delegate: FixtureLLMProvider) -> None:
            self._delegate = delegate
            self.requests: list[ChatTurnRequest] = []

        async def resolve_context_profile(
            self,
            model: str,
            *,
            user_cap: int | None = None,
            task_kind: TaskKind = "agent_gate",
        ) -> ModelContextProfile:
            prof = await self._delegate.resolve_context_profile(
                model, user_cap=user_cap, task_kind=task_kind
            )
            return prof.model_copy(update={"send_explicit_num_ctx": True})

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            self.requests.append(req)
            return await self._delegate.chat_turn(req)

    adapter = _FixtureToolAdapter(inner_fixture)
    ctx = build_transition_context(
        {"id": "exec-run-32k", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-832", "summary": anchor},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare),
    )
    collector = ctx.transcript_collector
    assert collector is not None
    raw_out = await InAppSdkHarness(provider=adapter).run(
        ctx,
        {"slug": "reality-checker", "repo_access_mode": "read-only", "num_ctx": 32_768},
    )
    verdict = parse_verdict_output(raw_out, ctx)
    assert verdict.decision.decision == "approve"
    assert collector.harness_metadata["context_budget"]["effective_num_ctx"] == 32_768
    assert collector.harness_metadata["context_budget"]["effective_tool_output_bytes"] == 72_089
    assert collector.harness_metadata.get("compression_events")
    assert anchor in adapter.requests[-1].messages[1].content
    assert any(
        "[COMPRESSED_PRIOR_TOOL_OUTPUT " in m.content
        for m in adapter.requests[-1].messages
        if m.role == "tool"
    )
