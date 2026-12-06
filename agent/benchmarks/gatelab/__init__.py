"""GATELAB 15-scenario transition-gate calibration & regression suite."""

from __future__ import annotations

from agent.benchmarks.gatelab.fixture_repo import (
    DEFAULT_FIXTURE_REPO_URL,
    DEFAULT_PINNED_COMMIT_SHA,
    ResolvedFixtureRepo,
    resolve_fixture_repo,
)
from agent.benchmarks.gatelab.scorer import (
    GRADE_GPA_MAP,
    BenchmarkScoreResult,
    DefectPattern,
    TicketGroundTruth,
    load_ground_truth,
    render_markdown_summary,
    score_trials,
    wilson_ci,
)

__all__ = [
    "DEFAULT_FIXTURE_REPO_URL",
    "DEFAULT_PINNED_COMMIT_SHA",
    "GRADE_GPA_MAP",
    "BenchmarkScoreResult",
    "DefectPattern",
    "ResolvedFixtureRepo",
    "TicketGroundTruth",
    "load_ground_truth",
    "render_markdown_summary",
    "resolve_fixture_repo",
    "score_trials",
    "wilson_ci",
]
