# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: ANN401, E501, SLF001
"""KAN-629: Verdict schema/grade bypass closure, vision retention, and duplicate-call circuit breaker."""

from __future__ import annotations

import base64
import json
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import ValidationError

from agent.context.transition_context import McpAccess, RepoContext, build_transition_context
from agent.context.verdict import parse_verdict_output
from agent.gates.worker import GateWorker, HarnessRegistry, _enforce_rc_passing_grade
from agent.harnesses.context_compressor import compress_older_tool_messages
from agent.harnesses.in_app_sdk import (
    HARDENED_GATE_PREAMBLE,
    PASSING_PROOF_GRADES,
    InAppSdkHarness,
    StrictRcVerdictSchema,
    StrictVerdictSchema,
    _extract_pre_final_verdict,
    _normalize_and_validate_verdict,
    load_reality_checker_guidance,
)
from agent.providers.base import (
    ChatImage,
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ChatTurnResponse,
    StructuredRequest,
    StructuredResponse,
)
from agent.providers.schema_utils import clean_ollama_schema
from agent.tools.mcp_read_tools import EphemeralMcpReadToolkit
from agent.tools.repo_tools import BareGitRepoToolkit
from agent.tools.schemas import REPO_TOOL_DEFINITIONS

if TYPE_CHECKING:
    from pathlib import Path

_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
_PNG_B64 = base64.b64encode(_PNG_BYTES).decode("ascii")


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


def _img(name: str = "shot.png") -> ChatImage:
    return ChatImage(
        mime_type="image/png",
        data_base64=_PNG_B64,
        source_path=name,
        width=1,
        height=1,
    )


def _create_bare_repo(tmp_path: Path, files: dict[str, bytes | str]) -> tuple[Path, str]:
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
    sha = _git("rev-parse", "HEAD")
    bare = tmp_path / "repo.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work), str(bare)],
        check=True,
        capture_output=True,
    )
    return bare, sha


def test_strict_rc_verdict_schema_and_ollama_clean() -> None:
    """StrictRcVerdictSchema requires grade and cited_files while StrictVerdictSchema stays optional."""
    base_clean = clean_ollama_schema(StrictVerdictSchema.model_json_schema())
    assert set(base_clean["required"]) == {"decision", "reason_markdown"}
    assert StrictVerdictSchema(decision="approve", reason_markdown="ok").grade is None

    rc_clean = clean_ollama_schema(StrictRcVerdictSchema.model_json_schema())
    assert set(rc_clean["required"]) == {"decision", "reason_markdown", "cited_files", "grade"}
    assert "$defs" not in rc_clean
    grade_prop = rc_clean["properties"]["grade"]
    assert "anyOf" not in grade_prop
    assert grade_prop["enum"] == [
        "A+",
        "A",
        "A-",
        "B+",
        "B",
        "B-",
        "C+",
        "C",
        "C-",
        "D+",
        "D",
        "D-",
        "F",
    ]

    with pytest.raises(ValidationError):
        StrictRcVerdictSchema.model_validate(
            {"decision": "approve", "reason_markdown": "ok", "cited_files": []}
        )
    with pytest.raises(ValidationError):
        StrictRcVerdictSchema.model_validate(
            {
                "decision": "approve",
                "reason_markdown": "ok",
                "cited_files": [],
                "grade": None,
            }
        )
    with pytest.raises(ValidationError):
        StrictRcVerdictSchema.model_validate(
            {"decision": "approve", "reason_markdown": "ok", "grade": "A"}
        )


def test_normalize_verdict_closes_grade_none_bypass_and_keeps_non_rc_compat() -> None:
    """RC verdicts reject approve without A+/A/A- and clear mutations; non-RC keeps None grade."""
    ctx = build_transition_context(
        {"id": "exec-bypass", "project_key": "KAN", "allowed_mutable_fields": ("priority",)},
        {"key": "KAN-629", "summary": "Grade bypass"},
        {"slug": "reality-checker"},
    )

    # 1. RC approve with grade=None -> coerced to reject, grade="F", mutations cleared, 10-label cap safe
    ten_labels = [f"lbl-{i}" for i in range(10)]
    raw_none = json.dumps(
        {
            "decision": "approve",
            "grade": None,
            "reason_markdown": "Looks complete.",
            "field_updates": {"priority": "High"},
            "add_links": [{"link_type": "RELATES_TO", "target": "KAN-1"}],
            "add_labels": ten_labels,
            "cited_files": ["src/main.py"],
        }
    )
    parsed_none, norm_none_s = _normalize_and_validate_verdict(
        raw_none,
        ctx,
        require_passing_grade=True,
    )
    assert isinstance(parsed_none, StrictRcVerdictSchema)
    assert parsed_none.decision == "reject"
    assert parsed_none.grade == "F"
    assert "qa-needs-work" in parsed_none.add_labels
    assert len(parsed_none.add_labels) == 10
    norm_none = json.loads(norm_none_s)
    assert norm_none["decision"] == "reject"
    assert norm_none["grade"] == "F"
    assert norm_none["field_updates"] == {}
    assert norm_none["add_links"] == []
    assert "qa-needs-work" in norm_none["add_labels"]

    # 2. RC approve with invalid grade "Z" -> coerced to reject + grade="F"
    parsed_invalid, norm_invalid_s = _normalize_and_validate_verdict(
        json.dumps({"decision": "approve", "grade": "Z", "reason_markdown": "Bad grade."}),
        ctx,
        require_passing_grade=True,
    )
    assert parsed_invalid.decision == "reject"
    assert parsed_invalid.grade == "F"
    assert json.loads(norm_invalid_s)["grade"] == "F"

    # 3. RC approve with grade="B+" -> coerced to reject, preserves "B+", clears mutations
    parsed_b, norm_b_s = _normalize_and_validate_verdict(
        json.dumps(
            {
                "decision": "approve",
                "grade": "B+",
                "reason_markdown": "Minor drift.",
                "field_updates": {"priority": "Low"},
                "add_links": [{"link_type": "BLOCKS", "target": "KAN-2"}],
            }
        ),
        ctx,
        require_passing_grade=True,
    )
    assert parsed_b.decision == "reject"
    assert parsed_b.grade == "B+"
    assert "qa-needs-work" in parsed_b.add_labels
    assert json.loads(norm_b_s)["field_updates"] == {}
    assert json.loads(norm_b_s)["add_links"] == []

    # 4. Non-RC helper approve with grade=None stays approve with grade omitted
    parsed_non_rc, norm_non_rc_s = _normalize_and_validate_verdict(
        json.dumps({"decision": "approve", "reason_markdown": "Helper OK."}),
        ctx,
        require_passing_grade=False,
    )
    assert type(parsed_non_rc) is StrictVerdictSchema
    assert parsed_non_rc.decision == "approve"
    assert parsed_non_rc.grade is None
    assert json.loads(norm_non_rc_s).get("grade") is None


@pytest.mark.asyncio
async def test_harness_rc_paths_use_strict_rc_schema_and_preserve_pre_final_cited_files(
    tmp_path: Path,
) -> None:
    """Both tool-loop (incl. repair) and single-turn structured RC runs use StrictRcVerdictSchema and preserve cited_files."""
    bare_path, head_sha = _create_bare_repo(tmp_path, {"src/mod.py": "x = 1\n"})
    captured_reqs: list[ChatTurnRequest] = []
    ctx = build_transition_context(
        {"id": "exec-rc-loop", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-629", "summary": "Preserve cited_files"},
        {"slug": "agency-reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _PreFinalCitedLoopProvider:
        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            captured_reqs.append(req)
            turn = len(captured_reqs)
            if turn == 1:
                draft = json.dumps(
                    {
                        "decision": "approve",
                        "grade": "A",
                        "cited_files": ["src/mod.py", "src/mod.py", "docs/qa/KAN-629/report.md"],
                        "reason_markdown": "Draft ready.",
                    }
                )
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=draft),
                    raw_content=draft,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=20,
                    completion_tokens=10,
                )
            # FINAL VERDICT TURN omits grade (approve) and emits empty cited_files -> must downgrade without burning repair turn and preserve cited_files!
            verdict = json.dumps(
                {
                    "schema": "kb-transition-verdict/v1",
                    "decision": "approve",
                    "reason_markdown": "Final says approve without grade.",
                    "cited_files": [],
                    "nonce": ctx.verdict_nonce,
                }
            )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=verdict),
                raw_content=verdict,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=30,
                completion_tokens=10,
            )

    harness = InAppSdkHarness(provider=_PreFinalCitedLoopProvider())
    out = await harness.run(
        ctx, {"slug": "agency-reality-checker", "repo_access_mode": "read-only"}
    )
    parsed = parse_verdict_output(out, ctx)
    assert parsed.verdict.decision == "reject"
    assert parsed.verdict.grade == "F"
    assert parsed.verdict.cited_files == ["src/mod.py", "docs/qa/KAN-629/report.md"]
    assert "qa-needs-work" in parsed.verdict.add_labels
    assert captured_reqs[-1].response_model is StrictRcVerdictSchema
    assert len(captured_reqs) == 2  # No repair turn burned!
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.harness_metadata["llm_turn_count"] == 2
    assert ctx.transcript_collector.harness_metadata["pre_final_verdict"]["cited_files"] == [
        "src/mod.py",
        "docs/qa/KAN-629/report.md",
    ]
    assert _extract_pre_final_verdict(json.dumps({"cited_files": ["a.py"]})) == {
        "decision": None,
        "grade": None,
        "cited_files": ["a.py"],
    }

    # Repair turn ALSO uses StrictRcVerdictSchema; RC approvals do NOT auto-populate cited_files (SEC-AGENT-004)
    repair_reqs: list[ChatTurnRequest] = []
    ctx_rep = build_transition_context(
        {"id": "exec-rc-rep", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-629", "summary": "Repair schema"},
        {"slug": "reality-checker", "repo_access_mode": "none"},
    )

    class _RepairRcProvider:
        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            repair_reqs.append(req)
            t = len(repair_reqs)
            if t == 1:
                draft = json.dumps({"decision": "approve", "cited_files": ["src/from_draft.py"]})
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=draft),
                    raw_content=draft,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            if t == 2:
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content="not-json"),
                    raw_content="not-json",
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            repaired = json.dumps(
                {"decision": "approve", "grade": "A", "reason_markdown": "Fixed JSON."}
            )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=repaired),
                raw_content=repaired,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    out_rep = await InAppSdkHarness(provider=_RepairRcProvider()).run(
        ctx_rep, {"slug": "reality-checker", "repo_access_mode": "none", "timeout_ms": 30_000}
    )
    parsed_rep = parse_verdict_output(out_rep, ctx_rep)
    assert parsed_rep.verdict.decision == "approve"
    assert parsed_rep.verdict.cited_files == []
    assert repair_reqs[-1].response_model is StrictRcVerdictSchema

    # Single-turn StructuredRequest uses StrictRcVerdictSchema and downgrades grade=None
    struct_reqs: list[StructuredRequest[Any]] = []

    class _SingleTurnStructProvider:
        residency_tier = "local"

        async def generate_structured(
            self, req: StructuredRequest[Any]
        ) -> StructuredResponse[StrictVerdictSchema]:
            struct_reqs.append(req)
            parsed_model = StrictVerdictSchema(
                decision="approve",
                reason_markdown="Structured without grade.",
                cited_files=["src/struct_cited.py"],
                grade=None,
            )
            return StructuredResponse(
                parsed=parsed_model,
                raw_json=json.dumps(
                    {
                        "decision": "approve",
                        "reason_markdown": "Structured without grade.",
                        "cited_files": [],
                    }
                ),
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    ctx_st = build_transition_context(
        {"id": "exec-st", "project_key": "KAN"},
        {"key": "KAN-629", "summary": "Single turn RC"},
        {"slug": "reality-checker", "repo_access_mode": "none"},
    )
    out_st = await InAppSdkHarness(provider=_SingleTurnStructProvider()).run(  # type: ignore[arg-type]
        ctx_st, {"slug": "reality-checker", "repo_access_mode": "none"}
    )
    parsed_st = parse_verdict_output(out_st, ctx_st)
    assert struct_reqs[0].response_model is StrictRcVerdictSchema
    assert parsed_st.verdict.decision == "reject"
    assert parsed_st.verdict.grade == "F"
    assert parsed_st.verdict.cited_files == ["src/struct_cited.py"]
    assert "qa-needs-work" in parsed_st.verdict.add_labels


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("agent_spec", "raw_grade", "expected_decision", "expected_grade"),
    [
        ({"slug": "reality-checker", "harness_kind": "cli_pipe"}, None, "reject", "F"),
        ({"slug": "agency-reality-checker", "harness_kind": "cli_pipe"}, "B-", "reject", "B-"),
        (
            {"slug": "custom-gate", "reality_checker": True, "harness_kind": "cli_pipe"},
            None,
            "reject",
            "F",
        ),
        (
            {"slug": "reality-checker", "harness_kind": "cli_pipe"},
            "A-",
            "approve",
            "A-",
        ),
        (
            {"slug": "forensic-code-check", "harness_kind": "cli_pipe"},
            None,
            "approve",
            None,
        ),
    ],
)
async def test_gate_worker_cross_harness_rc_grade_defense_in_depth(
    agent_spec: dict[str, Any],
    raw_grade: str | None,
    expected_decision: str,
    expected_grade: str | None,
) -> None:
    """GateWorker.handle_dispatch downgrades RC approve without A+/A/A- from any harness."""

    class _StubHarness:
        async def run(self, ctx: Any, _agent_def: object) -> bytes:
            payload: dict[str, Any] = {
                "schema": "kb-transition-verdict/v1",
                "nonce": ctx.verdict_nonce,
                "decision": "approve",
                "reason_markdown": "Harness approved.",
                "field_updates": {"priority": "High"},
                "add_labels": ["custom-lbl"],
                "add_links": [{"link_type": "RELATES_TO", "target": "KAN-10"}],
                "cited_files": ["src/a.py"],
            }
            if raw_grade is not None:
                payload["grade"] = raw_grade
            return json.dumps(payload).encode("utf-8")

    class _StubCoord:
        def __init__(self) -> None:
            self.decisions: list[Any] = []
            self.transcripts: list[dict[str, Any]] = []
            self.failures: list[Any] = []

        def record_decision(self, _exec_id: object, _hook_id: object, decision: object) -> None:
            self.decisions.append(decision)

        def record_transcript(
            self, _exec_id: object, _hook_id: object, fields: dict[str, Any]
        ) -> None:
            self.transcripts.append(fields)

        def record_failure(self, *args: object, **kwargs: object) -> None:
            self.failures.append((args, kwargs))

    reg = HarnessRegistry(auto_register_defaults=False)
    reg.register("cli_pipe", _StubHarness())
    coord = _StubCoord()
    worker = GateWorker(reg, coord)

    await worker.handle_dispatch(
        {
            "execution_id": "exec-gw-1",
            "hook_id": "hook-gw-1",
            "execution": {
                "id": "exec-gw-1",
                "project_key": "KAN",
                "from_state": "In Review",
                "to_state": "Done",
                "actor": "@user",
                "allowed_mutable_fields": ("labels", "priority"),
            },
            "issue": {"key": "KAN-629", "summary": "Defense in depth"},
            "agent_def": agent_spec,
        }
    )

    assert not coord.failures
    assert len(coord.decisions) == 1
    dec = coord.decisions[0]
    assert dec.decision == expected_decision
    assert dec.grade == expected_grade
    if expected_decision == "reject":
        assert dec.field_updates == {}
        assert dec.add_links == ()
        assert "qa-needs-work" in dec.add_labels
        assert coord.transcripts[0]["outcome_status"] == "rejected"
    else:
        assert dec.field_updates == {"priority": "High"}
        assert len(dec.add_links) == 1
        assert coord.transcripts[0]["outcome_status"] == "approved"

    # Cover 10-label cap saturation & mock result without TransitionVerdict in _enforce_rc_passing_grade
    from kanban.workflows.gate_types import GateDecision  # noqa: PLC0415

    ten_label_dec = GateDecision(
        decision="approve",
        reason_markdown="All checks",
        add_labels=tuple(f"lbl-{i}" for i in range(10)),
        grade=None,
    )
    coerced_ten = _enforce_rc_passing_grade(
        SimpleNamespace(decision=ten_label_dec, verdict=None),  # type: ignore[arg-type]
        agent_def=SimpleNamespace(slug="reality-checker", reality_checker=True),
    )
    assert coerced_ten.decision == "reject"
    assert coerced_ten.grade == "F"
    assert coerced_ten.add_labels[-1] == "qa-needs-work"
    assert len(coerced_ten.add_labels) == 10


@pytest.mark.asyncio
async def test_multiturn_screenshots_retained_under_watermark_and_evicted_above(
    tmp_path: Path,
) -> None:
    """Screenshots across Turn 1, Turn 2, and Turn 3 survive into FINAL VERDICT TURN under watermark."""
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "src/app.py": "print('ui')\n",
            "docs/qa/KAN-629/screenshots/shot1.png": _PNG_BYTES,
            "docs/qa/KAN-629/screenshots/shot2.png": _PNG_BYTES,
            "docs/qa/KAN-629/screenshots/shot3.png": _PNG_BYTES,
        },
    )
    captured_reqs: list[ChatTurnRequest] = []
    ctx = build_transition_context(
        {"id": "exec-vis3", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-629", "summary": "Multi-turn vision retention"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _ThreeShotProvider:
        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            captured_reqs.append(req)
            t = len(captured_reqs)
            if t <= 3:
                tool_calls: tuple[ChatToolCall, ...] = (
                    ChatToolCall(
                        id=f"img-{t}",
                        name="repo_view_image",
                        arguments={"path": f"docs/qa/KAN-629/screenshots/shot{t}.png"},
                    ),
                )
                if t == 1:
                    tool_calls = (
                        *tool_calls,
                        ChatToolCall(
                            id="src-1",
                            name="repo_read_file",
                            arguments={"path": "src/app.py"},
                        ),
                    )
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=tool_calls,
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=100,
                    completion_tokens=10,
                )
            if t == 4:
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content="All 3 shots inspected."),
                    raw_content="All 3 shots inspected.",
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=120,
                    completion_tokens=10,
                )
            verdict = json.dumps(
                {
                    "schema": "kb-transition-verdict/v1",
                    "decision": "approve",
                    "grade": "A",
                    "reason_markdown": (
                        "Forensically inspected src/app.py and all 3 committed viewport screenshots "
                        "via repo_view_image; responsive layout, contrast, and implementation verified."
                    ),
                    "cited_files": [
                        "src/app.py",
                        "docs/qa/KAN-629/screenshots/shot1.png",
                        "docs/qa/KAN-629/screenshots/shot2.png",
                        "docs/qa/KAN-629/screenshots/shot3.png",
                    ],
                    "dod_checks": [
                        "DoD 1: Verified src/app.py and all 3 viewport screenshots via repo_view_image -> PASS"
                    ],
                    "adversarial_checks": [
                        "Checked mobile/tablet/desktop screenshots for clipping, overflow, and contrast defects"
                    ],
                    "nonce": ctx.verdict_nonce,
                }
            )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=verdict),
                raw_content=verdict,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=140,
                completion_tokens=15,
            )

    out = await InAppSdkHarness(provider=_ThreeShotProvider()).run(
        ctx, {"slug": "reality-checker", "repo_access_mode": "read-only"}
    )
    assert parse_verdict_output(out, ctx).verdict.decision == "approve"
    final_req = captured_reqs[-1]
    assert sum(len(m.images) for m in final_req.messages) == 3

    # Also verify compressor directly: under watermark keeps 3 turns; over watermark evicts oldest first
    turns_msgs: list[ChatMessage] = [ChatMessage(role="system", content="sys")]
    for idx in range(1, 4):
        turns_msgs.extend(
            [
                ChatMessage(
                    role="assistant",
                    content="",
                    tool_calls=(
                        ChatToolCall(
                            id=f"c{idx}",
                            name="repo_view_image",
                            arguments={"path": f"shot{idx}.png"},
                        ),
                    ),
                ),
                ChatMessage(
                    role="tool",
                    content=f"IMAGE_ATTACHED shot{idx}.png",
                    tool_name="repo_view_image",
                    tool_call_id=f"c{idx}",
                ),
                ChatMessage(
                    role="user",
                    content=f"shot {idx}",
                    images=(_img(f"shot{idx}.png"),),
                ),
            ]
        )

    kept_out, kept_stats = compress_older_tool_messages(
        turns_msgs,
        keep_recent_turns=1,
        watermark_tokens=50_000,
        always_evict_prior_images=False,
        keep_recent_image_turns=4,
    )
    assert kept_stats.evicted_images == 0
    assert sum(len(m.images) for m in kept_out) == 3

    evicted_out, evicted_stats = compress_older_tool_messages(
        turns_msgs,
        keep_recent_turns=1,
        watermark_tokens=600,
        always_evict_prior_images=False,
        keep_recent_image_turns=4,
    )
    assert evicted_stats.evicted_images >= 1
    assert evicted_out[3].images == ()


@pytest.mark.asyncio
async def test_duplicate_call_short_circuit_compression_retry_and_circuit_breaker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify canonical dedup, short-circuit telemetry, retry after compression/budget, and 2-turn breaker."""
    big_lines = "\n".join(f"line_{i} = {i}" for i in range(60))
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "src/app.py": big_lines + "\n",
            "docs/qa/KAN-629/screenshots/shot.png": _PNG_BYTES,
        },
    )

    # Spy on git execution count in BareGitRepoToolkit.repo_read_file
    read_calls: list[tuple[str, int, int]] = []
    orig_read = BareGitRepoToolkit.repo_read_file

    async def _spy_read(
        self: BareGitRepoToolkit, path: str, start_line: int = 1, end_line: int = 800
    ) -> str:
        read_calls.append((path, start_line, end_line))
        return await orig_read(self, path=path, start_line=start_line, end_line=end_line)

    monkeypatch.setattr(BareGitRepoToolkit, "repo_read_file", _spy_read)

    # 1. Duplicate calls across turns short-circuit -> 2 consecutive all-duplicate turns trip breaker
    ctx = build_transition_context(
        {"id": "exec-cb", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-629", "summary": "Circuit breaker"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _LoopingProvider:
        def __init__(self) -> None:
            self.reqs: list[ChatTurnRequest] = []

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            self.reqs.append(req)
            t = len(self.reqs)
            if req.response_model is not None:
                verdict = json.dumps(
                    {
                        "decision": "approve",
                        "grade": "A",
                        "cited_files": ["src/app.py"],
                        "dod_checks": [
                            "DoD 1: Primary source src/app.py verified directly via repo_read_file -> PASS"
                        ],
                        "adversarial_checks": [
                            "Verified duplicate-call short-circuit and screenshot inspection without loop drift"
                        ],
                        "reason_markdown": (
                            "Forensically inspected src/app.py and attached screenshot via repo_view_image; "
                            "all Definition of Done clauses verified cleanly after circuit breaker triggered."
                        ),
                    }
                )
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=verdict),
                    raw_content=verdict,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=20,
                    completion_tokens=10,
                )
            if t == 1:
                calls = (
                    ChatToolCall(
                        id="c1-read",
                        name="repo_read_file",
                        arguments={"path": "./src/app.py"},
                    ),
                    ChatToolCall(
                        id="c1-img",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-629/screenshots/shot.png"},
                    ),
                )
            else:
                # Turn 2 & Turn 3 emit semantically identical calls (different defaults/path form + dup image)
                calls = (
                    ChatToolCall(
                        id=f"c{t}-read-dup",
                        name="repo_read_file",
                        arguments={"path": "src/app.py", "start_line": 1, "end_line": 800},
                    ),
                    ChatToolCall(
                        id=f"c{t}-img-dup",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-629/screenshots/shot.png"},
                    ),
                )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="", tool_calls=calls),
                raw_content="",
                done_reason="tool_calls",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=20,
                completion_tokens=10,
            )

    prov = _LoopingProvider()
    out = await InAppSdkHarness(provider=prov, max_turns=7).run(
        ctx, {"slug": "reality-checker", "repo_access_mode": "read-only"}
    )
    assert parse_verdict_output(out, ctx).verdict.decision == "approve"
    # Git read executed ONLY ONCE (Turn 1), never on Turn 2 or Turn 3!
    assert len(read_calls) == 1
    # 3 tool turns + 1 FINAL VERDICT TURN = 4 requests (stopped early before max_turns=7!)
    assert len(prov.reqs) == 4
    assert prov.reqs[-1].tools == ()
    assert ctx.transcript_collector is not None
    assert ctx.transcript_collector.harness_metadata.get("loop_circuit_breaker_tripped") is True
    dup_entries = [
        tc
        for tc in ctx.transcript_collector.tool_calls
        if tc.get("truncation_reason") == "duplicate_call_short_circuit"
    ]
    assert len(dup_entries) == 2
    assert "[DUPLICATE_TOOL_CALL_SKIPPED:" in dup_entries[0]["output_preview"]
    assert "turn 1" in dup_entries[0]["output_preview"]
    assert "call_id=c1-read" in dup_entries[0]["output_preview"]

    # 2. Verify retry IS allowed once prior_call_id is compressed or after turn budget!
    await _verify_retry_after_compression(tmp_path, monkeypatch)
    await _verify_retry_after_turn_budget(tmp_path, monkeypatch)


async def _verify_retry_after_compression(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify compressed calls can be re-executed once prior_call_id is in compressed_call_ids."""
    big_lines = "\n".join(f"line_{i} = {i}" for i in range(60))
    bare_path, head_sha = _create_bare_repo(
        tmp_path / "retry_sub", {"src/app.py": big_lines + "\n"}
    )
    read_calls: list[tuple[str, int, int]] = []
    orig_read = BareGitRepoToolkit.repo_read_file

    async def _spy_read(
        self: BareGitRepoToolkit, path: str, start_line: int = 1, end_line: int = 800
    ) -> str:
        read_calls.append((path, start_line, end_line))
        return await orig_read(self, path=path, start_line=start_line, end_line=end_line)

    monkeypatch.setattr(BareGitRepoToolkit, "repo_read_file", _spy_read)

    ctx_comp = build_transition_context(
        {"id": "exec-comp", "project_key": "KAN"},
        {"key": "KAN-629", "summary": "Compression retry"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _CompressRetryProvider:
        def __init__(self) -> None:
            self.n = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            self.n += 1
            if req.response_model is not None:
                v = json.dumps(
                    {
                        "decision": "approve",
                        "grade": "A",
                        "cited_files": ["src/app.py"],
                        "dod_checks": [
                            "DoD 1: Re-read src/app.py after watermark compression -> PASS"
                        ],
                        "adversarial_checks": [
                            "Verified compressed call retry re-executes repo_read_file cleanly"
                        ],
                        "reason_markdown": (
                            "Forensically inspected src/app.py before and after watermark "
                            "compression; all Definition of Done clauses verified with zero defects."
                        ),
                    }
                )
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=v),
                    raw_content=v,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=10,
                )
            if self.n in (1, 3):
                calls = (
                    ChatToolCall(
                        id=f"r-{self.n}",
                        name="repo_read_file",
                        arguments={"path": "src/app.py", "start_line": 1, "end_line": 60},
                    ),
                )
            elif self.n == 2:
                calls = (
                    ChatToolCall(
                        id="t-2",
                        name="repo_tree",
                        arguments={"path": ""},
                    ),
                )
            else:
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content="done"),
                    raw_content="done",
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="", tool_calls=calls),
                raw_content="",
                done_reason="tool_calls",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    # Force tiny watermark so Turn 1's read gets compressed before Turn 3!
    tk = BareGitRepoToolkit(mirror_path=bare_path, head_commit=head_sha)

    parsed_comp, _raw, _pt, _ct = await InAppSdkHarness()._run_tool_loop(
        _CompressRetryProvider(),
        ctx_comp,
        model_name="test-m",
        system_prompt="Check",
        user_message=ctx_comp.yaml_bytes.decode("utf-8"),
        agent_slug="reality-checker",
        cutoff_ms=30_000,
        tools=REPO_TOOL_DEFINITIONS,
        repo_toolkit=tk,
        mcp_toolkit=EphemeralMcpReadToolkit(None, None),
        watermark_tokens=50,
    )
    assert parsed_comp.decision == "approve"
    # Executed twice because r-1 was compressed before Turn 3!
    assert len(read_calls) == 2


async def _verify_retry_after_turn_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify transient turn_output_budget_reached calls are not cached and retry cleanly."""
    big_lines = "\n".join(f"line_{i} = {i}" for i in range(60))
    bare_path, head_sha = _create_bare_repo(tmp_path / "tb_sub", {"src/app.py": big_lines + "\n"})
    read_calls: list[tuple[str, int, int]] = []
    orig_read = BareGitRepoToolkit.repo_read_file

    async def _spy_read(
        self: BareGitRepoToolkit, path: str, start_line: int = 1, end_line: int = 800
    ) -> str:
        read_calls.append((path, start_line, end_line))
        return await orig_read(self, path=path, start_line=start_line, end_line=end_line)

    monkeypatch.setattr(BareGitRepoToolkit, "repo_read_file", _spy_read)

    # 3. Verify transient turn_output_budget_reached is NOT cached (retry executes cleanly on Turn 2!)
    monkeypatch.setattr("agent.harnesses.in_app_sdk.MAX_TURN_TOOL_OUTPUT_BYTES", 20)
    ctx_tb = build_transition_context(
        {"id": "exec-tb2", "project_key": "KAN"},
        {"key": "KAN-629", "summary": "Turn budget retry"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _TurnBudgetRetryProvider:
        def __init__(self) -> None:
            self.n = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            self.n += 1
            if req.response_model is not None:
                v = json.dumps(
                    {
                        "decision": "approve",
                        "grade": "A",
                        "cited_files": ["src/app.py"],
                        "reason_markdown": "Retried cleanly.",
                    }
                )
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=v),
                    raw_content=v,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=10,
                )
            if self.n in (1, 2):
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(
                                id=f"tb-{self.n}",
                                name="repo_read_file",
                                arguments={"path": "src/app.py", "start_line": 1, "end_line": 60},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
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

    await InAppSdkHarness().run(
        ctx_tb,
        {
            "slug": "reality-checker",
            "repo_access_mode": "read-only",
            "provider": _TurnBudgetRetryProvider(),
        },
    )
    assert len(read_calls) == 2


@pytest.mark.asyncio
async def test_honest_prompt_gating_for_context_and_mcp_configuration() -> None:
    """Preamble clarifies verbatim retention; MCP guidance omitted when unconfigured."""
    assert "Prior tool outputs remain verbatim in your context" in HARDENED_GATE_PREAMBLE
    assert "[COMPRESSED_PRIOR_TOOL_OUTPUT]" in HARDENED_GATE_PREAMBLE
    assert "and MCP read tools." in load_reality_checker_guidance()
    assert "and MCP read tools." in load_reality_checker_guidance(include_mcp_tools=True)
    assert "MCP read tools" not in load_reality_checker_guidance(include_mcp_tools=False)

    captured_no_mcp: list[ChatTurnRequest] = []
    captured_with_mcp: list[ChatTurnRequest] = []

    def _make_provider(store: list[ChatTurnRequest]) -> Any:
        class _PromptCheckProvider:
            async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
                store.append(req)
                v = json.dumps(
                    {
                        "decision": "approve",
                        "grade": "A",
                        "cited_files": [],
                        "reason_markdown": "All prompt gating checks verified.",
                    }
                )
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=v),
                    raw_content=v,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )

        return _PromptCheckProvider()

    ctx_no_mcp = build_transition_context(
        {"id": "exec-nomcp", "project_key": "KAN"},
        {"key": "KAN-629", "summary": "No MCP"},
        {"slug": "reality-checker", "repo_access_mode": "none"},
    )
    await InAppSdkHarness(provider=_make_provider(captured_no_mcp)).run(
        ctx_no_mcp, {"slug": "reality-checker", "repo_access_mode": "none"}
    )
    assert "MCP read tools" not in captured_no_mcp[0].messages[0].content

    async def _fake_mcp(_u: str, _t: str, _a: dict[str, Any]) -> str:
        return "ok"

    ctx_mcp = build_transition_context(
        {"id": "exec-mcp", "project_key": "KAN"},
        {"key": "KAN-629", "summary": "With MCP"},
        {"slug": "reality-checker", "repo_access_mode": "none"},
        None,
        McpAccess(agent_url="http://x/agent", docs_url="http://x/docs"),
    )
    await InAppSdkHarness(provider=_make_provider(captured_with_mcp), mcp_transport=_fake_mcp).run(
        ctx_mcp, {"slug": "reality-checker", "repo_access_mode": "none"}
    )
    assert "and MCP read tools." in captured_with_mcp[0].messages[0].content
    assert set(PASSING_PROOF_GRADES) == {"A+", "A", "A-"}
    assert isinstance(SimpleNamespace(), SimpleNamespace)
