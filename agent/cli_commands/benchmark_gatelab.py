"""CLI subcommand benchmark-gatelab for GATELAB calibration and offline scoring."""

from __future__ import annotations

import argparse
import time
from typing import TYPE_CHECKING

from agent.benchmarks.gatelab.runner import run_gatelab_benchmark
from agent.cli_report import (
    ContextScrubber,
    ExitCode,
    ReportMetrics,
    SchemaStatus,
    ValidationReport,
    default_context_scrubber,
)

if TYPE_CHECKING:
    from agent.benchmarks.gatelab.fixture_repo import RepoSourceMode

__all__ = [
    "configure_benchmark_gatelab_parser",
    "handle_benchmark_gatelab",
]


def configure_benchmark_gatelab_parser(parser: argparse.ArgumentParser) -> None:
    """Configure CLI flags and arguments for benchmark-gatelab subcommand."""
    parser.add_argument(
        "--trials",
        type=int,
        default=1,
        help="Number of independent trials per ticket (default: 1; use 3 for powered calibration).",
    )
    parser.add_argument(
        "--tickets",
        type=str,
        default="all",
        help="Comma-separated ticket numbers/keys (e.g. '1,3,6,7,14') or 'all'.",
    )
    parser.add_argument(
        "--provider",
        choices=("fixture", "ollama", "gemini", "openai"),
        default="fixture",
        help="LLM provider backend (default: fixture).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Provider model identifier override.",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="Provider base URL override (e.g. http://192.168.1.101:11434).",
    )
    parser.add_argument(
        "--num-ctx",
        type=int,
        default=None,
        help="Ollama context window size (num_ctx).",
    )
    parser.add_argument(
        "--max-context-tokens",
        type=int,
        default=None,
        help="Optional upper context token cap.",
    )
    parser.add_argument(
        "--http-cassette",
        type=str,
        default=None,
        help="Optional HTTP cassette path for provider replay.",
    )
    parser.add_argument(
        "--air-gap",
        action="store_true",
        default=False,
        help="Enforce air-gap restrictions.",
    )
    parser.add_argument(
        "--repo-source",
        choices=("auto", "clone", "path", "synthetic"),
        default="auto",
        help="Fixture repo source mode: auto, clone, path, or synthetic.",
    )
    parser.add_argument(
        "--repo-path",
        type=str,
        default=None,
        help="Local checkout path when using --repo-source path or auto.",
    )
    parser.add_argument(
        "--allow-unpinned-sha",
        action="store_true",
        default=False,
        help="Allow running against a fixture checkout whose HEAD differs from pinned_commit_sha.",
    )
    parser.add_argument(
        "--verify-tool-delivery",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Verify outside-the-harness SHA-256/byte parity for repo tool calls (default: true).",
    )
    parser.add_argument(
        "--out-dir",
        type=str,
        default=None,
        help="Durable output directory for summary.jsonl, per-trial reports, and transcripts.",
    )
    parser.add_argument(
        "--score-only",
        type=str,
        default=None,
        help="Re-score an existing summary.jsonl offline without invoking any LLM or repo.",
    )
    parser.add_argument(
        "--markdown-summary",
        type=str,
        default=None,
        help="Optional output path to write the rendered GFM Markdown scorecard.",
    )
    parser.add_argument(
        "--require-pass",
        action="store_true",
        default=False,
        help="Exit with code 2 if sensitivity or specificity misses configured thresholds.",
    )
    parser.add_argument(
        "--min-sensitivity",
        type=float,
        default=0.85,
        help="Minimum trial sensitivity required when --require-pass is set (default: 0.85).",
    )
    parser.add_argument(
        "--min-specificity",
        type=float,
        default=1.0,
        help="Minimum trial specificity required when --require-pass is set (default: 1.0).",
    )
    parser.add_argument(
        "--verbose-tools",
        action="store_true",
        default=False,
        help="Accepted for common CLI parity.",
    )
    parser.add_argument(
        "--report",
        choices=("text", "json"),
        default="text",
        help="Output report serialization format (text or json).",
    )


def _error_report(
    *,
    t0: float,
    error_code: str,
    detail: str,
    exit_code: ExitCode,
) -> tuple[ValidationReport, ExitCode]:
    return (
        ValidationReport(
            schema_version="kb-cli-validation-report/v1",
            command="benchmark-gatelab",
            rendered_context=detail,
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=(time.perf_counter() - t0) * 1000.0),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code=error_code,
                detail=detail,
            ),
        ),
        exit_code,
    )


async def handle_benchmark_gatelab(
    args: argparse.Namespace,
    *,
    scrubber: ContextScrubber | None = None,
) -> tuple[ValidationReport, ExitCode]:
    """Execute benchmark-gatelab subcommand and return a 4-section ValidationReport."""
    t0 = time.perf_counter()
    active_scrubber = scrubber or default_context_scrubber
    repo_source: RepoSourceMode = getattr(args, "repo_source", "auto")

    try:
        result = await run_gatelab_benchmark(
            trials=int(getattr(args, "trials", 1)),
            tickets_spec=str(getattr(args, "tickets", "all")),
            provider=str(getattr(args, "provider", "fixture")),
            model=getattr(args, "model", None),
            base_url=getattr(args, "base_url", None),
            num_ctx=getattr(args, "num_ctx", None),
            max_context_tokens=getattr(args, "max_context_tokens", None),
            http_cassette=getattr(args, "http_cassette", None),
            air_gap=bool(getattr(args, "air_gap", False)),
            repo_source=repo_source,
            repo_path=getattr(args, "repo_path", None),
            allow_unpinned_sha=bool(getattr(args, "allow_unpinned_sha", False)),
            verify_tool_delivery=bool(getattr(args, "verify_tool_delivery", True)),
            out_dir=getattr(args, "out_dir", None),
            score_only_path=getattr(args, "score_only", None),
            markdown_summary_path=getattr(args, "markdown_summary", None),
        )
    except (ValueError, TypeError) as exc:
        msg = str(exc)
        err_code = (
            "FIXTURE_SHA_MISMATCH"
            if msg.startswith("FIXTURE_SHA_MISMATCH")
            else "INVALID_ARGUMENTS"
        )
        return _error_report(
            t0=t0,
            error_code=err_code,
            detail=active_scrubber(msg),
            exit_code=ExitCode.SCHEMA_OR_POLICY_VIOLATION,
        )
    except FileNotFoundError as exc:
        return _error_report(
            t0=t0,
            error_code="FILE_NOT_FOUND",
            detail=active_scrubber(str(exc)),
            exit_code=ExitCode.RUNTIME_ERROR,
        )
    except Exception as exc:  # noqa: BLE001
        return _error_report(
            t0=t0,
            error_code=type(exc).__name__,
            detail=active_scrubber(str(exc)),
            exit_code=ExitCode.RUNTIME_ERROR,
        )

    score = result.score
    total_ms = (time.perf_counter() - t0) * 1000.0
    min_sens = float(getattr(args, "min_sensitivity", 0.85))
    min_spec = float(getattr(args, "min_specificity", 1.0))
    require_pass = bool(getattr(args, "require_pass", False))

    valid = True
    status = "passed"
    error_code: str | None = None
    detail = (
        f"runs={score.total_runs}, "
        f"sensitivity={score.sensitivity_trial.k}/{score.sensitivity_trial.n}, "
        f"specificity={score.specificity_trial.k}/{score.specificity_trial.n}, "
        f"defect_recall_mean={score.defect_recall_mean_count:.2f}/{score.total_planted_defects}, "
        f"delivery_mismatches={score.total_delivery_mismatches}"
    )
    exit_code = ExitCode.OK

    if score.total_delivery_mismatches > 0:
        valid = False
        status = "failed"
        error_code = "TOOL_DELIVERY_MISMATCH"
        detail = (
            f"Outside-harness tool delivery verification failed with "
            f"{score.total_delivery_mismatches} mismatch(es)."
        )
        exit_code = ExitCode.SCHEMA_OR_POLICY_VIOLATION
    elif score.schema_valid_rate < 1.0:
        valid = False
        status = "failed"
        error_code = "SCHEMA_VALIDATION_FAILED"
        detail = (
            f"One or more benchmark runs failed schema validation "
            f"(schema_valid_rate={score.schema_valid_rate:.1%})."
        )
        exit_code = ExitCode.SCHEMA_OR_POLICY_VIOLATION
    elif require_pass and (
        (score.sensitivity_trial.n > 0 and score.sensitivity_trial.rate < min_sens)
        or (score.specificity_trial.n > 0 and score.specificity_trial.rate < min_spec)
    ):
        valid = False
        status = "failed"
        error_code = "BENCHMARK_THRESHOLD_MISSED"
        detail = (
            f"Threshold missed: sensitivity={score.sensitivity_trial.rate:.3f} "
            f"(min {min_sens:.3f}), specificity={score.specificity_trial.rate:.3f} "
            f"(min {min_spec:.3f})."
        )
        exit_code = ExitCode.SCHEMA_OR_POLICY_VIOLATION

    rendered = active_scrubber(result.markdown_summary)
    return (
        ValidationReport(
            schema_version="kb-cli-validation-report/v1",
            command="benchmark-gatelab",
            rendered_context=rendered,
            tool_trace=(),
            metrics=ReportMetrics(
                total_latency_ms=total_ms,
                prompt_tokens=result.total_prompt_tokens,
                completion_tokens=result.total_completion_tokens,
            ),
            schema_status=SchemaStatus(
                valid=valid,
                status=status,
                error_code=error_code,
                detail=active_scrubber(detail),
            ),
            transition_details={
                "mode": result.mode,
                "fixture_source_mode": result.fixture_source_mode,
                "fixture_commit_sha": result.fixture_commit_sha,
                "out_dir": result.out_dir,
                "summary_jsonl_path": result.summary_jsonl_path,
                "gatelab_score": score.model_dump(mode="json"),
            },
        ),
        exit_code,
    )
