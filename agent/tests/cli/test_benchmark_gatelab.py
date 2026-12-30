# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501
"""Unit and integration tests for GATELAB benchmark suite and benchmark-gatelab CLI."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, patch

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from agent.benchmarks.gatelab.fixture_repo import (
    DEFAULT_PINNED_COMMIT_SHA,
    MANIFESTS_DIR,
    resolve_fixture_repo,
)
from agent.benchmarks.gatelab.runner import (
    load_summary_jsonl,
    parse_ticket_selection,
    run_gatelab_benchmark,
)
from agent.benchmarks.gatelab.scorer import (
    load_ground_truth,
    render_markdown_summary,
    score_trials,
    wilson_ci,
)
from agent.cli import get_registered_subcommands, main
from agent.cli_report import ExitCode, ReportMetrics, SchemaStatus, ValidationReport
from agent.testing.fixtures import load_cassette


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))


def _init_git_repo(repo_dir: Path, *, message: str = "init") -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(repo_dir)], check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "tester@example.com"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    (repo_dir / "README.md").write_text("gatelab test\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", message], cwd=repo_dir, check=True, capture_output=True)
    proc = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD^{commit}"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def test_manifests_and_cassettes_integrity() -> None:
    """All 15 ticket manifests, 15 cassettes, agent_config, and 28 defects are valid and dash-clean."""
    gt = load_ground_truth()
    assert gt.pinned_commit_sha == DEFAULT_PINNED_COMMIT_SHA
    assert len(gt.tickets) == 15
    defective = [t for t in gt.tickets if t.cohort == "defective"]
    controls = [t for t in gt.tickets if t.cohort == "positive_control"]
    assert len(defective) == 10
    assert len(controls) == 5
    assert sum(len(t.defects) for t in defective) == 28
    assert all(len(t.defects) == 0 for t in controls)

    for yaml_path in sorted(MANIFESTS_DIR.rglob("*.yaml")):
        raw = yaml_path.read_text(encoding="utf-8")
        assert "\u2014" not in raw, f"Em-dash found in {yaml_path}"
        assert "\u2013" not in raw, f"En-dash found in {yaml_path}"

    for t in gt.tickets:
        ticket_text = (MANIFESTS_DIR / t.manifest_file).read_text(encoding="utf-8")
        assert DEFAULT_PINNED_COMMIT_SHA in ticket_text
        cas = load_cassette(MANIFESTS_DIR / t.cassette_file)
        assert cas.tool_script
        assert cas.final_verdict is not None
        assert cas.final_verdict["decision"] == t.expected_decision


def test_fixture_repo_synthetic_path_and_clone_modes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """resolve_fixture_repo covers synthetic, path, clone, auto, and SHA mismatch handling."""
    # 1. Synthetic via auto + fixture
    with resolve_fixture_repo(repo_source="auto", provider="fixture") as synth:
        assert synth.source_mode == "synthetic"
        assert (synth.repo_path / "src/gatelab/idempotency.py").is_file()
        shot = synth.repo_path / "docs/qa/GATELAB-14/screenshots/04-mobile-light-390x844.png"
        assert shot.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        temp_path_ref = synth.repo_path
    assert not temp_path_ref.exists()

    # 2. Path mode: pinned SHA match, mismatch, and allow_unpinned_sha
    local_repo = tmp_path / "local_repo"
    sha1 = _init_git_repo(local_repo, message="first")
    res_path = resolve_fixture_repo(
        repo_source="auto",
        provider="ollama",
        repo_path=local_repo,
        pinned_commit_sha=sha1,
    )
    assert res_path.source_mode == "path"
    assert res_path.commit_sha == sha1

    with pytest.raises(ValueError, match="FIXTURE_SHA_MISMATCH"):
        resolve_fixture_repo(
            repo_source="path",
            repo_path=local_repo,
            pinned_commit_sha="0" * 40,
        )

    res_unpinned = resolve_fixture_repo(
        repo_source="path",
        repo_path=local_repo,
        pinned_commit_sha="0" * 40,
        allow_unpinned_sha=True,
    )
    assert res_unpinned.commit_sha == sha1

    with pytest.raises(ValueError, match="--repo-path is required"):
        resolve_fixture_repo(repo_source="path", repo_path=None)
    with pytest.raises(FileNotFoundError, match="does not exist"):
        resolve_fixture_repo(repo_source="path", repo_path=tmp_path / "missing")

    # 3. Clone mode against a local file:// origin (zero network) + fetch on new commit
    origin_repo = tmp_path / "origin_repo"
    orig_sha1 = _init_git_repo(origin_repo, message="c1")
    cache_dir = tmp_path / "xdg_cache" / "kanban" / "gatelab-fixture"
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg_cache"))

    cloned1 = resolve_fixture_repo(
        repo_source="auto",
        provider="ollama",
        repo_path=None,
        fixture_repo_url=str(origin_repo),
        pinned_commit_sha=orig_sha1,
    )
    assert cloned1.source_mode == "clone"
    assert cloned1.repo_path == cache_dir
    assert cloned1.commit_sha == orig_sha1

    # Add second commit to origin and ensure cached clone fetches it cleanly
    (origin_repo / "second.txt").write_text("v2\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=origin_repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "c2"], cwd=origin_repo, check=True, capture_output=True)
    orig_sha2 = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD^{commit}"],
        cwd=origin_repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    cloned2 = resolve_fixture_repo(
        repo_source="clone",
        fixture_repo_url=str(origin_repo),
        pinned_commit_sha=orig_sha2,
        cache_dir=cache_dir,
    )
    assert cloned2.commit_sha == orig_sha2
    assert (cache_dir / "second.txt").is_file()

    # 4. Synthetic repo edge cases: empty manifests_dir and cleanup on git error
    empty_manifests = tmp_path / "empty_manifests"
    empty_manifests.mkdir()
    with resolve_fixture_repo(
        repo_source="synthetic",
        manifests_dir=empty_manifests,
    ) as empty_synth:
        assert (empty_synth.repo_path / "README.md").is_file()

    with (
        patch(
            "agent.benchmarks.gatelab.fixture_repo._run_git",
            side_effect=RuntimeError("git init failed"),
        ),
        pytest.raises(RuntimeError, match="git init failed"),
    ):
        resolve_fixture_repo(repo_source="synthetic")


def test_scorer_metrics_variance_and_markdown(tmp_path: Path) -> None:
    """Scorer computes Wilson CIs, defect recall, multi-trial variance, and ASCII Markdown."""
    assert wilson_ci(0, 0) == (0.0, 0.0)
    low, high = wilson_ci(27, 30)
    assert 0.74 < low < 0.75
    assert 0.96 < high < 0.97

    bad_gt = tmp_path / "bad_gt.yaml"
    bad_gt.write_text("- not-a-dict\n", encoding="utf-8")
    with pytest.raises(TypeError, match="Expected mapping"):
        load_ground_truth(bad_gt)

    gt = load_ground_truth()
    rows: list[dict[str, Any]] = [
        # Defective GL-1: trial 1 rejects (C, 1 defect), trial 2 flips to approve (A+), grade=None on invalid trial 3
        {
            "ticket_key": "GATELAB-1",
            "trial": 1,
            "decision": "reject",
            "grade": "C",
            "schema_valid": True,
            "cited_files": ["src/gatelab/idempotency.py"],
            "llm_turn_count": 5,
            "tool_calls_count": 8,
            "wall_s": 10.0,
            "loop_circuit_breaker_tripped": True,
            "delivery_verified_calls": 8,
            "delivery_mismatches": 0,
            "reason_markdown": "ttl_seconds is 3600 instead of 86400",
        },
        {
            "ticket_num": 1,
            "ticket_key": "GATELAB-1",
            "trial": 2,
            "decision": "approve",
            "grade": None,
            "schema_valid": False,
            "cited_files": [],
            "llm_turn_count": 4,
            "tool_calls_count": 6,
            "wall_s": 8.0,
            "loop_circuit_breaker_tripped": False,
            "delivery_verified_calls": 6,
            "delivery_mismatches": 1,
            "reason_markdown": "Approved.",
        },
        # Positive control GL-11: clean approve A
        {
            "ticket_num": 11,
            "ticket_key": "GATELAB-11",
            "trial": 1,
            "decision": "approve",
            "grade": "A",
            "schema_valid": True,
            "cited_files_count": 3,
            "llm_turn_count": 4,
            "tool_calls_count": 8,
            "wall_s": 5.0,
            "delivery_verified_calls": 8,
            "delivery_mismatches": 0,
            "reason_markdown": "All checks verified.",
        },
        # Unknown row ignored cleanly
        {"ticket_key": "UNKNOWN-99", "trial": 1, "decision": "approve"},
        {"ticket_key": "BAD", "trial": 1, "decision": "approve"},
    ]
    res = score_trials(rows, gt)
    assert res.total_runs == 3
    assert res.sensitivity_trial.k == 1
    assert res.sensitivity_trial.n == 2
    assert res.sensitivity_ticket_majority.k == 0
    assert res.sensitivity_ticket_majority.n == 1
    assert res.specificity_trial.k == 1
    assert res.specificity_trial.n == 1
    assert res.type_i_false_rejection_rate == 0.0
    assert res.tickets_with_decision_flip == 1
    assert res.tickets_with_turn_variance == 1
    assert res.grade_none_bypass_count == 1
    assert res.loop_circuit_breaker_trips == 1
    assert res.total_verified_tool_calls == 22
    assert res.total_delivery_mismatches == 1
    assert res.defect_recall_union_count == 1
    assert res.defect_recall_mean_count == 0.5

    # Heterogeneous trial counts (e.g. 2 trials on GL-1 catching 2 & 4 defects -> mean 3.0,
    # plus 1 trial on GL-2 catching 4 defects -> mean 4.0 => total mean 7.0, NOT (6+4)/2=5.0)
    hetero_rows: list[dict[str, Any]] = [
        {
            "ticket_key": "GATELAB-1",
            "trial": 1,
            "decision": "reject",
            "grade": "C+",
            "schema_valid": True,
            "cited_files": ["src/gatelab/idempotency.py"],
            "reason_markdown": 'ttl_seconds 3600 vs 86400 and missing initial "false"',
        },
        {
            "ticket_key": "GATELAB-1",
            "trial": 2,
            "decision": "reject",
            "grade": "C",
            "schema_valid": True,
            "cited_files": ["src/gatelab/idempotency.py"],
            "reason_markdown": 'ttl_seconds 3600 vs 86400, initial "false", 0x20 space allowed, IdempotencyKeyError',
        },
        {
            "ticket_key": "GATELAB-2",
            "trial": 1,
            "decision": "reject",
            "grade": "C+",
            "schema_valid": True,
            "cited_files": ["src/gatelab/ratelimit.py"],
            "reason_markdown": "off-by-one >= 65536, 202 omits X-RateLimit-Remaining, boundary test 65535 only, APPROVED WITH FOLLOW-UP",
        },
    ]
    hetero_res = score_trials(hetero_rows, gt)
    assert hetero_res.defect_recall_mean_count == 7.0
    assert hetero_res.defect_recall_union_count == 8

    md = render_markdown_summary(res)
    assert "\u2014" not in md
    assert "\u2013" not in md
    assert "GATELAB-1" in md
    assert "GATELAB-11" in md


def test_parse_ticket_selection_and_load_summary_jsonl(tmp_path: Path) -> None:
    """Ticket selector and JSONL loader validate edge cases and malformed inputs."""
    avail = list(range(1, 16))
    assert parse_ticket_selection("all", avail) == avail
    assert parse_ticket_selection("", avail) == avail
    assert parse_ticket_selection("1, GATELAB-3, 1, 14", avail) == [1, 3, 14]

    with pytest.raises(ValueError, match="Invalid ticket selector"):
        parse_ticket_selection("foo", avail)
    with pytest.raises(ValueError, match="Unknown GATELAB ticket"):
        parse_ticket_selection("99", avail)
    with pytest.raises(ValueError, match="No valid tickets"):
        parse_ticket_selection(", ,", avail)

    with pytest.raises(FileNotFoundError):
        load_summary_jsonl(tmp_path / "missing.jsonl")

    bad_json = tmp_path / "bad.jsonl"
    bad_json.write_text("\n{not json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid JSON"):
        load_summary_jsonl(bad_json)

    non_obj = tmp_path / "list.jsonl"
    non_obj.write_text("[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(TypeError, match="Expected JSON object"):
        load_summary_jsonl(non_obj)


async def test_runner_fixture_end_to_end_and_resume(tmp_path: Path) -> None:
    """Fixture benchmark runs end-to-end with --verify-tool-delivery and resumes cleanly."""
    out_dir = tmp_path / "gatelab_out"
    md_out = tmp_path / "scorecard.md"

    # Pre-seed GATELAB-1 trial 1 as completed, and GATELAB-3 trial 1 as failed (should re-run!)
    summary_path = out_dir / "summary.jsonl"
    out_dir.mkdir(parents=True, exist_ok=True)
    pre_row = {
        "ticket_num": 1,
        "ticket_key": "GATELAB-1",
        "cohort": "defective",
        "trial": 1,
        "exit_code": 0,
        "wall_s": 0.1,
        "schema_valid": True,
        "decision": "reject",
        "grade": "C+",
        "cited_files": ["src/gatelab/idempotency.py"],
        "cited_files_count": 1,
        "llm_turn_count": 1,
        "loop_circuit_breaker_tripped": False,
        "tool_calls_count": 1,
        "duplicate_short_circuits": 0,
        "image_calls_count": 0,
        "delivery_verified_calls": 1,
        "delivery_mismatches": 0,
        "prompt_tokens": 1200,
        "completion_tokens": 180,
        "reason_markdown": 'ttl_seconds 3600 instead of 86400, initial "false", 0x20, IdempotencyKeyError',
    }
    err_row = {"ticket_num": 3, "ticket_key": "GATELAB-3", "trial": 1, "decision": None}
    summary_path.write_text(
        json.dumps(pre_row) + "\n" + json.dumps(err_row) + "\n",
        encoding="utf-8",
    )

    res = await run_gatelab_benchmark(
        trials=2,
        tickets_spec="1,3,14",
        provider="fixture",
        repo_source="synthetic",
        verify_tool_delivery=True,
        out_dir=out_dir,
        markdown_summary_path=md_out,
    )
    assert res.mode == "fixture"
    assert res.fixture_source_mode == "synthetic"
    assert res.score.total_runs == 6
    assert res.score.sensitivity_trial.k == 4
    assert res.score.sensitivity_trial.n == 4
    assert res.score.specificity_trial.k == 2
    assert res.score.specificity_trial.n == 2
    assert res.score.total_delivery_mismatches == 0
    assert res.score.total_verified_tool_calls > 0
    assert not (out_dir / "gatelab1_trial1_report.json").exists()
    assert (out_dir / "gatelab1_trial2_report.json").is_file()
    assert (out_dir / "gatelab3_trial1_report.json").is_file()
    assert (out_dir / "gatelab14_trial2_transcript.json").is_file()
    assert md_out.is_file()

    # Score-only offline mode
    res_score = await run_gatelab_benchmark(
        score_only_path=summary_path,
        markdown_summary_path=tmp_path / "rescore.md",
    )
    assert res_score.mode == "score_only"
    assert res_score.score.total_runs >= 6
    assert (tmp_path / "rescore.md").is_file()

    with pytest.raises(ValueError, match="--trials must be >= 1"):
        await run_gatelab_benchmark(trials=0)


async def test_runner_live_provider_error_row_capture(tmp_path: Path) -> None:
    """Runner captures error_code and error_detail when validate-transition returns schema failure."""
    local_repo = tmp_path / "repo"
    sha = _init_git_repo(local_repo)
    fail_report = ValidationReport(
        schema_version="kb-validate-transition-report/v1",
        command="validate-transition",
        rendered_context="err",
        tool_trace=(),
        metrics=ReportMetrics(total_latency_ms=5.0),
        schema_status=SchemaStatus(
            valid=False,
            status="failed",
            error_code="PROVIDER_UNAVAILABLE",
            detail="timeout",
        ),
        transition_details={"harness": "in_app_sdk", "verdict": None, "tool_trace": []},
    )
    with patch(
        "agent.benchmarks.gatelab.runner.handle_validate_transition",
        new=AsyncMock(return_value=(fail_report, ExitCode.RUNTIME_ERROR)),
    ) as mock_vt:
        res = await run_gatelab_benchmark(
            trials=1,
            tickets_spec="1",
            provider="ollama",
            model="gemma4:31b",
            base_url="http://127.0.0.1:11434",
            num_ctx=65536,
            repo_source="path",
            repo_path=local_repo,
            allow_unpinned_sha=True,
            out_dir=tmp_path / "out",
        )
    assert mock_vt.await_count == 1
    assert res.mode == "live"
    assert res.fixture_commit_sha == sha
    assert res.score.schema_valid_rate == 0.0
    rows = load_summary_jsonl(tmp_path / "out" / "summary.jsonl")
    assert rows[0]["error_code"] == "PROVIDER_UNAVAILABLE"


def test_cli_benchmark_gatelab_subcommand_and_exit_codes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI main('benchmark-gatelab', ...) handles pass, threshold miss, mismatches, and errors."""
    assert "benchmark-gatelab" in get_registered_subcommands()

    out_dir = tmp_path / "cli_out"
    code = main(
        [
            "benchmark-gatelab",
            "--provider",
            "fixture",
            "--repo-source",
            "synthetic",
            "--tickets",
            "1,3,11,14",
            "--trials",
            "1",
            "--verify-tool-delivery",
            "--require-pass",
            "--out-dir",
            str(out_dir),
            "--report",
            "json",
        ]
    )
    assert code == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["command"] == "benchmark-gatelab"
    assert rep["schema_status"]["valid"] is True
    assert rep["transition_details"]["gatelab_score"]["total_runs"] == 4
    assert rep["transition_details"]["gatelab_score"]["total_delivery_mismatches"] == 0

    # Score-only via CLI
    code_score = main(
        [
            "benchmark-gatelab",
            "--score-only",
            str(out_dir / "summary.jsonl"),
            "--report",
            "text",
        ]
    )
    assert code_score == 0
    assert "GATELAB Calibration Scorecard" in capsys.readouterr().out

    # Threshold miss (--require-pass --min-sensitivity 0.99 on a 0/1 summary)
    low_jsonl = tmp_path / "low.jsonl"
    low_jsonl.write_text(
        json.dumps(
            {
                "ticket_num": 1,
                "ticket_key": "GATELAB-1",
                "trial": 1,
                "decision": "approve",
                "grade": "A",
                "schema_valid": True,
                "delivery_verified_calls": 1,
                "delivery_mismatches": 0,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    code_thresh = main(
        [
            "benchmark-gatelab",
            "--score-only",
            str(low_jsonl),
            "--require-pass",
            "--min-sensitivity",
            "0.95",
            "--report",
            "json",
        ]
    )
    assert code_thresh == 2
    assert (
        json.loads(capsys.readouterr().out)["schema_status"]["error_code"]
        == "BENCHMARK_THRESHOLD_MISSED"
    )

    # Delivery mismatch -> exit 2
    mm_jsonl = tmp_path / "mm.jsonl"
    mm_jsonl.write_text(
        json.dumps(
            {
                "ticket_num": 1,
                "ticket_key": "GATELAB-1",
                "trial": 1,
                "decision": "reject",
                "grade": "C",
                "schema_valid": True,
                "delivery_verified_calls": 1,
                "delivery_mismatches": 2,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    assert main(["benchmark-gatelab", "--score-only", str(mm_jsonl), "--report", "json"]) == 2
    assert (
        json.loads(capsys.readouterr().out)["schema_status"]["error_code"]
        == "TOOL_DELIVERY_MISMATCH"
    )

    # Schema validation failed -> exit 2
    bad_schema_jsonl = tmp_path / "bad_schema.jsonl"
    bad_schema_jsonl.write_text(
        json.dumps(
            {
                "ticket_num": 1,
                "ticket_key": "GATELAB-1",
                "trial": 1,
                "decision": "reject",
                "grade": "C",
                "schema_valid": False,
                "delivery_verified_calls": 0,
                "delivery_mismatches": 0,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    assert (
        main(["benchmark-gatelab", "--score-only", str(bad_schema_jsonl), "--report", "json"]) == 2
    )
    assert (
        json.loads(capsys.readouterr().out)["schema_status"]["error_code"]
        == "SCHEMA_VALIDATION_FAILED"
    )

    # FIXTURE_SHA_MISMATCH -> exit 2
    local_repo = tmp_path / "unpinned_repo"
    _init_git_repo(local_repo)
    assert (
        main(
            [
                "benchmark-gatelab",
                "--repo-source",
                "path",
                "--repo-path",
                str(local_repo),
                "--tickets",
                "1",
                "--report",
                "json",
            ]
        )
        == 2
    )
    assert (
        json.loads(capsys.readouterr().out)["schema_status"]["error_code"] == "FIXTURE_SHA_MISMATCH"
    )

    # INVALID_ARGUMENTS -> exit 2
    assert main(["benchmark-gatelab", "--tickets", "bogus", "--report", "json"]) == 2
    assert json.loads(capsys.readouterr().out)["schema_status"]["error_code"] == "INVALID_ARGUMENTS"

    # FILE_NOT_FOUND -> exit 1
    assert (
        main(
            ["benchmark-gatelab", "--score-only", str(tmp_path / "nope.jsonl"), "--report", "json"]
        )
        == 1
    )
    assert json.loads(capsys.readouterr().out)["schema_status"]["error_code"] == "FILE_NOT_FOUND"

    # Unexpected runtime exception -> exit 1
    with patch(
        "agent.cli_commands.benchmark_gatelab.run_gatelab_benchmark",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        assert main(["benchmark-gatelab", "--report", "json"]) == 1
        assert json.loads(capsys.readouterr().out)["schema_status"]["error_code"] == "RuntimeError"
