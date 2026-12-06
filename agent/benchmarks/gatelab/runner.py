# ruff: noqa: ASYNC240
"""Reproducible GATELAB 15-scenario multi-trial benchmark runner."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

from agent.benchmarks.gatelab.fixture_repo import (
    MANIFESTS_DIR,
    RepoSourceMode,
    resolve_fixture_repo,
)
from agent.benchmarks.gatelab.scorer import (
    BenchmarkScoreResult,
    GroundTruthManifest,
    load_ground_truth,
    render_markdown_summary,
    score_trials,
)
from agent.cli_commands.validate_transition import handle_validate_transition

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "GatelabRunResult",
    "load_summary_jsonl",
    "parse_ticket_selection",
    "run_gatelab_benchmark",
]


class GatelabRunResult(BaseModel):
    """Complete result from a live, fixture, or score-only GATELAB run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: str
    fixture_source_mode: str | None = None
    fixture_commit_sha: str | None = None
    out_dir: str | None = None
    summary_jsonl_path: str | None = None
    total_wall_s: float
    total_prompt_tokens: int
    total_completion_tokens: int
    score: BenchmarkScoreResult
    markdown_summary: str


def parse_ticket_selection(spec: str, available_nums: Sequence[int]) -> list[int]:
    """Parse '--tickets' CSV or 'all' into sorted unique ticket numbers."""
    available_set = set(available_nums)
    cleaned = spec.strip()
    if not cleaned or cleaned.lower() == "all":
        return sorted(available_set)

    selected: list[int] = []
    seen: set[int] = set()
    for raw_part in cleaned.split(","):
        token = raw_part.strip().upper()
        if not token:
            continue
        token = token.removeprefix("GATELAB-")
        if not token.isdigit():
            msg = f"Invalid ticket selector token: '{raw_part.strip()}'"
            raise ValueError(msg)
        num = int(token)
        if num not in available_set:
            msg = f"Unknown GATELAB ticket number: {num} (valid: {sorted(available_set)})"
            raise ValueError(msg)
        if num not in seen:
            seen.add(num)
            selected.append(num)
    if not selected:
        msg = "No valid tickets selected"
        raise ValueError(msg)
    return selected


def load_summary_jsonl(path: Path) -> list[dict[str, Any]]:
    """Load JSONL summary rows from an existing GATELAB run ledger."""
    if not path.is_file():
        msg = f"Summary JSONL file not found: {path}"
        raise FileNotFoundError(msg)
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            msg = f"Invalid JSON in {path}:{line_no}: {exc}"
            raise ValueError(msg) from exc
        if not isinstance(obj, dict):
            msg = f"Expected JSON object in {path}:{line_no}"
            raise TypeError(msg)
        rows.append(obj)
    return rows


def _completed_keys(rows: Sequence[dict[str, Any]]) -> dict[tuple[int, int], dict[str, Any]]:
    """Index completed (ticket_num, trial) rows eligible for resume skipping."""
    completed: dict[tuple[int, int], dict[str, Any]] = {}
    for row in rows:
        tnum = row.get("ticket_num")
        trial = row.get("trial")
        decision = row.get("decision")
        if isinstance(tnum, int) and isinstance(trial, int) and decision in ("approve", "reject"):
            completed[(tnum, trial)] = row
    return completed


def _build_row_from_report(  # noqa: PLR0913
    *,
    ticket_num: int,
    ticket_key: str,
    cohort: str,
    trial: int,
    exit_code: int,
    wall_s: float,
    report_dict: dict[str, Any],
    report_path: Path,
    transcript_path: Path,
) -> dict[str, Any]:
    td = report_dict.get("transition_details") or {}
    verdict = td.get("verdict") or {}
    meta = td.get("harness_metadata") or {}
    delivery_obj = td.get("delivery_verification") or {}
    mismatches = delivery_obj.get("mismatches") or []
    verified_calls = int(delivery_obj.get("verified_calls") or 0)
    tool_traces = td.get("tool_trace") or report_dict.get("tool_trace") or []
    metrics = report_dict.get("metrics") or {}
    schema_status = report_dict.get("schema_status") or {}

    duplicate_blocked = [
        t
        for t in tool_traces
        if isinstance(t, dict) and t.get("truncation_reason") == "duplicate_call_short_circuit"
    ]
    image_calls = [
        t
        for t in tool_traces
        if isinstance(t, dict) and (t.get("tool") or t.get("tool_name")) == "repo_view_image"
    ]

    cited_files = verdict.get("cited_files") or []
    row: dict[str, Any] = {
        "ticket_num": ticket_num,
        "ticket_key": ticket_key,
        "cohort": cohort,
        "trial": trial,
        "exit_code": exit_code,
        "wall_s": round(wall_s, 3),
        "schema_valid": bool(schema_status.get("valid", False)),
        "decision": verdict.get("decision"),
        "grade": verdict.get("grade"),
        "cited_files": cited_files,
        "cited_files_count": len(cited_files),
        "llm_turn_count": meta.get("llm_turn_count"),
        "loop_circuit_breaker_tripped": bool(meta.get("loop_circuit_breaker_tripped", False)),
        "pre_final_verdict": meta.get("pre_final_verdict"),
        "final_verdict_meta": meta.get("final_verdict"),
        "tool_calls_count": len(tool_traces),
        "duplicate_short_circuits": len(duplicate_blocked),
        "image_calls_count": len(image_calls),
        "delivery_verified_calls": verified_calls,
        "delivery_mismatches": len(mismatches),
        "prompt_tokens": int(metrics.get("prompt_tokens") or 0),
        "completion_tokens": int(metrics.get("completion_tokens") or 0),
        "reason_markdown": verdict.get("reason_markdown") or "",
        "report_path": str(report_path),
        "transcript_path": str(transcript_path),
    }
    if row["decision"] not in ("approve", "reject"):
        row["error_code"] = schema_status.get("error_code")
        row["error_detail"] = schema_status.get("detail")
    return row


def _default_out_dir() -> Path:
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    return Path("reports/gatelab") / f"run_{stamp}"


async def run_gatelab_benchmark(  # noqa: PLR0913
    *,
    trials: int = 1,
    tickets_spec: str = "all",
    provider: str = "fixture",
    model: str | None = None,
    base_url: str | None = None,
    num_ctx: int | None = None,
    max_context_tokens: int | None = None,
    http_cassette: str | None = None,
    air_gap: bool = False,
    repo_source: RepoSourceMode = "auto",
    repo_path: str | Path | None = None,
    allow_unpinned_sha: bool = False,
    verify_tool_delivery: bool = True,
    out_dir: str | Path | None = None,
    score_only_path: str | Path | None = None,
    markdown_summary_path: str | Path | None = None,
    manifests_dir: Path = MANIFESTS_DIR,
) -> GatelabRunResult:
    """Run GATELAB calibration suite or re-score an existing summary.jsonl offline."""
    t_start = time.perf_counter()
    ground_truth: GroundTruthManifest = load_ground_truth(manifests_dir / "ground_truth.yaml")

    if score_only_path is not None:
        jsonl_path = Path(score_only_path)
        rows = load_summary_jsonl(jsonl_path)
        score = score_trials(rows, ground_truth)
        md = render_markdown_summary(score)
        if markdown_summary_path is not None:
            md_path = Path(markdown_summary_path)
            md_path.parent.mkdir(parents=True, exist_ok=True)
            md_path.write_text(md, encoding="utf-8")
        return GatelabRunResult(
            mode="score_only",
            summary_jsonl_path=str(jsonl_path),
            total_wall_s=round(time.perf_counter() - t_start, 3),
            total_prompt_tokens=sum(int(r.get("prompt_tokens") or 0) for r in rows),
            total_completion_tokens=sum(int(r.get("completion_tokens") or 0) for r in rows),
            score=score,
            markdown_summary=md,
        )

    if trials < 1:
        msg = f"--trials must be >= 1, got {trials}"
        raise ValueError(msg)

    available_nums = [t.ticket_num for t in ground_truth.tickets]
    selected_nums = parse_ticket_selection(tickets_spec, available_nums)
    gt_by_num = {t.ticket_num: t for t in ground_truth.tickets}

    resolved_out_dir = Path(out_dir) if out_dir is not None else _default_out_dir()
    resolved_out_dir.mkdir(parents=True, exist_ok=True)
    summary_jsonl = resolved_out_dir / "summary.jsonl"

    existing_rows = load_summary_jsonl(summary_jsonl) if summary_jsonl.is_file() else []
    completed_map = _completed_keys(existing_rows)

    agent_cfg_path = manifests_dir / "agent_config.yaml"
    all_rows: list[dict[str, Any]] = []

    with resolve_fixture_repo(
        repo_source=repo_source,
        repo_path=repo_path,
        provider=provider,
        air_gap=air_gap,
        allow_unpinned_sha=allow_unpinned_sha,
        fixture_repo_url=ground_truth.fixture_repo_url,
        pinned_commit_sha=ground_truth.pinned_commit_sha,
        manifests_dir=manifests_dir,
    ) as resolved_repo:
        for trial in range(1, trials + 1):
            for tnum in selected_nums:
                ticket_gt = gt_by_num[tnum]
                if (tnum, trial) in completed_map:
                    all_rows.append(completed_map[(tnum, trial)])
                    continue

                report_path = resolved_out_dir / f"gatelab{tnum}_trial{trial}_report.json"
                transcript_path = resolved_out_dir / f"gatelab{tnum}_trial{trial}_transcript.json"
                cassette_path = (
                    str(manifests_dir / ticket_gt.cassette_file) if provider == "fixture" else None
                )

                vt_args = argparse.Namespace(
                    agent_config=str(agent_cfg_path),
                    ticket_file=str(manifests_dir / ticket_gt.manifest_file),
                    repo_path=str(resolved_repo.repo_path),
                    head_ref="HEAD",
                    from_state="In Progress",
                    to_state="Done",
                    provider=provider,
                    model=model,
                    base_url=base_url,
                    num_ctx=num_ctx,
                    max_context_tokens=max_context_tokens,
                    cassette=cassette_path,
                    http_cassette=http_cassette,
                    air_gap=air_gap,
                    verbose_tools=False,
                    dump_transcript=str(transcript_path),
                    verify_tool_delivery=verify_tool_delivery,
                    require_approve=False,
                    report="json",
                    direct_tool=None,
                    print_stdin_context=False,
                    mcp_fixture=None,
                    remote_loopback=False,
                    record_http_cassette=None,
                )

                t0 = time.perf_counter()
                report_obj, exit_code = await handle_validate_transition(vt_args)
                wall_s = time.perf_counter() - t0
                report_json = report_obj.model_dump_json(indent=2)
                report_path.write_text(report_json + "\n", encoding="utf-8")
                report_dict = json.loads(report_json)

                row = _build_row_from_report(
                    ticket_num=tnum,
                    ticket_key=ticket_gt.ticket_key,
                    cohort=ticket_gt.cohort,
                    trial=trial,
                    exit_code=int(exit_code.value),
                    wall_s=wall_s,
                    report_dict=report_dict,
                    report_path=report_path,
                    transcript_path=transcript_path,
                )
                with summary_jsonl.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, sort_keys=True) + "\n")
                all_rows.append(row)

        score = score_trials(all_rows, ground_truth)
        md = render_markdown_summary(score)
        if markdown_summary_path is not None:
            md_path = Path(markdown_summary_path)
            md_path.parent.mkdir(parents=True, exist_ok=True)
            md_path.write_text(md, encoding="utf-8")

        return GatelabRunResult(
            mode="live" if provider != "fixture" else "fixture",
            fixture_source_mode=resolved_repo.source_mode,
            fixture_commit_sha=resolved_repo.commit_sha,
            out_dir=str(resolved_out_dir),
            summary_jsonl_path=str(summary_jsonl),
            total_wall_s=round(time.perf_counter() - t_start, 3),
            total_prompt_tokens=sum(int(r.get("prompt_tokens") or 0) for r in all_rows),
            total_completion_tokens=sum(int(r.get("completion_tokens") or 0) for r in all_rows),
            score=score,
            markdown_summary=md,
        )
