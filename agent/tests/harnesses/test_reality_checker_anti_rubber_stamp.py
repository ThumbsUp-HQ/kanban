# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Adversarial anti-rubber-stamp tests for the hardened Reality Checker gate."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.context.transition_context import RepoContext, build_transition_context
from agent.context.verdict import parse_verdict_output
from agent.harnesses.in_app_sdk import (
    HARDENED_RC_GATE_PREAMBLE,
    InAppSdkHarness,
    StrictRcVerdictSchema,
    ToolCallTrace,
    _build_system_prompt_and_strip_meta,
    _evaluate_rc_evidence_gate,
    _normalize_repo_path_ref,
    load_reality_checker_guidance,
)
from agent.providers.base import ChatMessage, ChatToolCall, ChatTurnRequest, ChatTurnResponse
from agent.providers.schema_utils import clean_ollama_schema
from agent.qa_validator.auditor import load_reality_checker_system_prompt
from kanban.agents.reality_checker_persona import (
    AGENCY_REALITY_CHECKER_VERBATIM_MD,
    CANONICAL_REALITY_CHECKER_SUBAGENT_MD,
    CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD,
    strip_yaml_frontmatter,
)
from kanban.ops.llms_txt import _SKILL_REALITY_CHECKER_MD


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


def _create_bare_repo(tmp_path: Path, files: dict[str, str | bytes]) -> tuple[Path, str]:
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


def _make_trace(
    tool_name: str,
    *,
    path: str | None = None,
    output_bytes: int = 200,
    image_delivery_status: str | None = None,
) -> ToolCallTrace:
    args: dict[str, Any] = {}
    if path is not None:
        args["path"] = path
    return ToolCallTrace(
        tool_name=tool_name,
        args_redacted=args,
        duration_ms=1.0,
        status="ok",
        output_bytes=output_bytes,
        image_delivery_status=image_delivery_status,  # type: ignore[arg-type]
    )


def _valid_rc_parsed(**overrides: object) -> StrictRcVerdictSchema:
    base: dict[str, Any] = {
        "cited_files": ["kanban/security/guard.py:L10-L45"],
        "dod_checks": [
            "DoD 1: Rejects unauthorized principal in kanban/security/guard.py:L18 -> PASS"
        ],
        "adversarial_checks": [
            "Checked fail-open fallback and confirmed ValueError maps to 403 without leaking data"
        ],
        "reason_markdown": (
            "Independently verified kanban/security/guard.py and negative exploit tests; "
            "all DoD clauses and fail-closed boundaries hold with zero unresolved defects."
        ),
        "grade": "A",
        "decision": "approve",
        "add_labels": [],
    }
    base.update(overrides)
    return StrictRcVerdictSchema.model_validate(base)


def test_rc_schema_is_flat_defs_free_and_evidence_first() -> None:
    """StrictRcVerdictSchema must stay $defs-free for Ollama and emit evidence before decision."""
    raw_schema = StrictRcVerdictSchema.model_json_schema()
    assert "$defs" not in raw_schema
    cleaned = clean_ollama_schema(StrictRcVerdictSchema)
    assert "$defs" not in cleaned
    keys = list(cleaned["properties"].keys())
    assert keys.index("cited_files") < keys.index("grade")
    assert keys.index("dod_checks") < keys.index("grade")
    assert keys.index("adversarial_checks") < keys.index("decision")

    guidance = load_reality_checker_guidance()
    assert "DEFAULT TO REJECT (NEEDS WORK)" in guidance
    assert "A+ is EXCEPTIONAL & RARE" in guidance
    assert "Reading only docs/qa/ summaries is strictly insufficient" in guidance


def test_evaluate_rc_evidence_gate_rejects_every_rubber_stamp_pattern() -> None:
    """Pure unit tests covering all 5 deterministic anti-rubber-stamp invariants."""
    # 1. Valid grounded primary source read + substantive checks -> 0 violations
    ok_traces = [_make_trace("repo_read_file", path="./kanban/security/guard.py")]
    assert _evaluate_rc_evidence_gate(_valid_rc_parsed(), ok_traces) == []
    assert _normalize_repo_path_ref("./kanban/foo.py:L10-L25") == "kanban/foo.py"

    # 2. Bare repo_tree only + hallucinated cited_files -> fails INV-RC-CITED-01 & INV-RC-SOURCE-01
    tree_only = [_make_trace("repo_tree", path="")]
    v_tree = _evaluate_rc_evidence_gate(_valid_rc_parsed(), tree_only)
    assert any("INV-RC-CITED-01" in v for v in v_tree)
    assert any("INV-RC-SOURCE-01" in v for v in v_tree)

    # 3. Reading ONLY docs/qa/ summary -> fails INV-RC-SOURCE-01 (and ungrounded non-QA cite)
    qa_only = [_make_trace("repo_read_file", path="docs/qa/KAN-1/message-to-reality-checker.md")]
    v_qa = _evaluate_rc_evidence_gate(
        _valid_rc_parsed(cited_files=["docs/qa/KAN-1/message-to-reality-checker.md"]),
        qa_only,
    )
    assert any("INV-RC-SOURCE-01" in v for v in v_qa)

    # 4. Reading src/other.py but hallucinating src/fake.py in cited_files -> fails INV-RC-CITED-01
    other_read = [_make_trace("repo_read_file", path="src/other.py")]
    v_halluc = _evaluate_rc_evidence_gate(
        _valid_rc_parsed(cited_files=["src/fake.py"]),
        other_read,
    )
    assert any("INV-RC-CITED-01" in v and "actually read" in v for v in v_halluc)

    # 5. Unfiltered repo_git_diff with non-empty output satisfies grounding & non-QA read
    diff_trace = [_make_trace("repo_git_diff", path=None, output_bytes=512)]
    assert _evaluate_rc_evidence_gate(_valid_rc_parsed(), diff_trace) == []

    # 6. Targeted repo_git_diff on non-QA path satisfies grounding
    targeted_diff = [
        _make_trace("repo_git_diff", path="kanban/security/guard.py", output_bytes=120)
    ]
    assert _evaluate_rc_evidence_gate(_valid_rc_parsed(), targeted_diff) == []

    # 7. Empty dod_checks or failing dod_checks or empty adversarial_checks -> fails INV-RC-DOD-01
    v_empty_dod = _evaluate_rc_evidence_gate(
        _valid_rc_parsed(dod_checks=[], adversarial_checks=["short"]),
        ok_traces,
    )
    assert sum(1 for v in v_empty_dod if "INV-RC-DOD-01" in v) == 2

    v_fail_dod = _evaluate_rc_evidence_gate(
        _valid_rc_parsed(
            dod_checks=["DoD 2: Missing negative test for 403 bypass -> FAILED"],
        ),
        ok_traces,
    )
    assert any("INV-RC-DOD-01" in v and "FAIL/UNVERIFIED" in v for v in v_fail_dod)

    # 8. Citing raster screenshot without attached repo_view_image -> fails INV-RC-VISION-01
    v_vis = _evaluate_rc_evidence_gate(
        _valid_rc_parsed(
            cited_files=[
                "kanban/security/guard.py",
                "docs/qa/KAN-1/screenshots/mobile-390x844.png",
            ]
        ),
        ok_traces,
    )
    assert any("INV-RC-VISION-01" in v for v in v_vis)

    # With attached repo_view_image -> passes
    ok_with_img = [
        *ok_traces,
        _make_trace(
            "repo_view_image",
            path="docs/qa/KAN-1/screenshots/mobile-390x844.png",
            image_delivery_status="attached",
        ),
    ]
    assert (
        _evaluate_rc_evidence_gate(
            _valid_rc_parsed(
                cited_files=[
                    "kanban/security/guard.py",
                    "docs/qa/KAN-1/screenshots/mobile-390x844.png",
                ]
            ),
            ok_with_img,
        )
        == []
    )

    # 9. Terse rubber-stamp rationale (< 100 chars) -> fails INV-RC-SUBSTANCE-01
    v_terse = _evaluate_rc_evidence_gate(
        _valid_rc_parsed(reason_markdown="Looks good, all tests pass."),
        ok_traces,
    )
    assert any("INV-RC-SUBSTANCE-01" in v for v in v_terse)

    # 10. Security terms like fail-closed / fail-safe / missing header rejected in passing checks
    assert (
        _evaluate_rc_evidence_gate(
            _valid_rc_parsed(
                dod_checks=[
                    (
                        "DoD 1: Enforces fail-closed and fail-safe auth boundary "
                        "on missing header -> PASS"
                    )
                ]
            ),
            ok_traces,
        )
        == []
    )
    v_status_missing = _evaluate_rc_evidence_gate(
        _valid_rc_parsed(dod_checks=["DoD 2: Negative exploit test -> MISSING"]),
        ok_traces,
    )
    assert any("INV-RC-DOD-01" in v for v in v_status_missing)


def test_verbatim_agency_agents_reality_checker_parity_everywhere() -> None:
    """Enforce single-source verbatim Agency Agents Reality Checker parity across all surfaces."""
    repo_root = Path(__file__).resolve().parents[3]

    # 1. Core upstream Agency Agents identity & anti-fantasy triggers intact verbatim
    assert AGENCY_REALITY_CHECKER_VERBATIM_MD.startswith("# Integration Agent Personality\n")
    assert "You are **TestingRealityChecker**" in AGENCY_REALITY_CHECKER_VERBATIM_MD
    assert 'Any claim of "zero issues found" from previous agents' in (
        AGENCY_REALITY_CHECKER_VERBATIM_MD
    )
    assert (
        "First implementations typically need 2-3 revision cycles - treat a first pass as "
        "automatically incomplete"
    ) in AGENCY_REALITY_CHECKER_VERBATIM_MD

    # 2. Byte-for-byte parity across repo files, llms_txt, in_app_sdk, auditor, gatelab, and p6_52
    rc_agent_md = (repo_root / ".agents" / "agents" / "reality-checker.md").read_text("utf-8")
    rc_ref_md = (
        repo_root
        / ".agents"
        / "skills"
        / "kanban-agent-manager"
        / "references"
        / "reality-checker.md"
    ).read_text("utf-8")
    assert rc_agent_md == CANONICAL_REALITY_CHECKER_SUBAGENT_MD
    assert rc_ref_md == CANONICAL_REALITY_CHECKER_SUBAGENT_MD
    assert _SKILL_REALITY_CHECKER_MD == CANONICAL_REALITY_CHECKER_SUBAGENT_MD
    assert strip_yaml_frontmatter(rc_agent_md) == CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD
    assert load_reality_checker_guidance(include_mcp_tools=True) == (
        CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD
    )
    auditor_prompt = load_reality_checker_system_prompt(repo_root)
    assert auditor_prompt.startswith(CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD)

    gatelab_cfg = yaml.safe_load(
        (
            repo_root / "agent" / "benchmarks" / "gatelab" / "manifests" / "agent_config.yaml"
        ).read_text("utf-8")
    )
    assert gatelab_cfg["system_instructions_md"].strip() == (
        CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD
    )

    p6_52_sql = (
        repo_root
        / "database"
        / "migrations"
        / "sql"
        / "p6_52_restore_agency_agents_reality_checker.up.sql"
    ).read_text("utf-8")
    assert CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD in p6_52_sql

    # 3. RC & default system prompt puts verbatim persona FIRST, never compliant 'return approve',
    #    and strips frontmatter + stale gutted TestingRealityChecker DB blocks.
    rc_preamble = HARDENED_RC_GATE_PREAMBLE.format(delimiter="<<<D>>>", nonce="nonce-1")
    assert "return 'approve' when required criteria" not in rc_preamble
    stale_gutted_db = (
        "---\nname: reality-checker\ntools:\n  - read_file\n---\n"
        "# TestingRealityChecker (Agency Agents Reality Checker)\nGutted summary."
    )
    built_prompt, _ = _build_system_prompt_and_strip_meta(
        rc_preamble,
        stale_gutted_db,
        use_rc=True,
    )
    assert built_prompt.startswith("# Integration Agent Personality\n")
    assert "tools:\n  - read_file" not in built_prompt
    assert "Gutted summary." not in built_prompt
    assert "AGENT ROLE INSTRUCTIONS" not in built_prompt


@pytest.mark.asyncio
async def test_in_app_sdk_downgrades_docs_qa_only_rubber_stamp_to_grade_f_reject(
    tmp_path: Path,
) -> None:
    """End-to-end: RC reading only docs/qa/ and emitting A+ approve is forced to Grade F reject."""
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "src/real_code.py": "def guard(): return True\n",
            "docs/qa/KAN-999/message-to-reality-checker.md": "Everything is A+ ready!\n",
        },
    )
    ctx = build_transition_context(
        {
            "id": "exec-rubber",
            "project_key": "KAN",
            "from_state": "In Progress",
            "to_state": "Done",
        },
        {"key": "KAN-999", "summary": "Rubber stamp test"},
        {"slug": "agency-reality-checker-done-gate", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _RubberStampProvider:
        def __init__(self) -> None:
            self.turn = 0

        async def chat_turn(self, _req: ChatTurnRequest) -> ChatTurnResponse:
            self.turn += 1
            if self.turn == 1:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(
                                id="c1",
                                name="repo_read_file",
                                arguments={"path": "docs/qa/KAN-999/message-to-reality-checker.md"},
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
            if self.turn == 2:
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content="Looks A+!"),
                    raw_content="Looks A+!",
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            verdict = json.dumps(
                {
                    "schema": "kb-transition-verdict/v1",
                    "nonce": ctx.verdict_nonce,
                    "decision": "approve",
                    "grade": "A+",
                    "cited_files": ["docs/qa/KAN-999/message-to-reality-checker.md"],
                    "dod_checks": [],
                    "adversarial_checks": [],
                    "reason_markdown": "Grade A+ looks great.",
                }
            )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=verdict),
                raw_content=verdict,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    harness = InAppSdkHarness(provider=_RubberStampProvider())
    out = await harness.run(
        ctx,
        {"slug": "agency-reality-checker-done-gate", "repo_access_mode": "read-only"},
    )
    parsed = parse_verdict_output(out, ctx)
    assert parsed.verdict.decision == "reject"
    assert parsed.verdict.grade == "F"
    assert "qa-needs-work" in parsed.verdict.add_labels
    assert "INV-RC-SOURCE-01" in parsed.verdict.reason_markdown
    assert "INV-RC-DOD-01" in parsed.verdict.reason_markdown
    assert "INV-RC-SUBSTANCE-01" in parsed.verdict.reason_markdown
    assert ctx.transcript_collector is not None
    rc_meta = ctx.transcript_collector.harness_metadata["rc_evidence_gate"]
    assert len(rc_meta["violations"]) >= 3
