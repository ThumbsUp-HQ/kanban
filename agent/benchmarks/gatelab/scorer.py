"""Pure-Python statistical scorer and Markdown reporter for GATELAB calibration."""

from __future__ import annotations

import math
import re
import statistics
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "GRADE_GPA_MAP",
    "BenchmarkScoreResult",
    "DefectPattern",
    "DefectRecallTicketSummary",
    "GroundTruthManifest",
    "MetricWithCI",
    "TicketGroundTruth",
    "TicketSummary",
    "load_ground_truth",
    "render_markdown_summary",
    "score_trials",
    "wilson_ci",
]

_DEFAULT_GROUND_TRUTH_PATH: Final[Path] = (
    Path(__file__).resolve().parent / "manifests" / "ground_truth.yaml"
)

GRADE_GPA_MAP: Final[dict[str, float]] = {
    "A+": 4.3,
    "A": 4.0,
    "A-": 3.7,
    "B+": 3.3,
    "B": 3.0,
    "B-": 2.7,
    "C+": 2.3,
    "C": 2.0,
    "C-": 1.7,
    "D+": 1.3,
    "D": 1.0,
    "D-": 0.7,
    "F": 0.0,
}


class DefectPattern(BaseModel):
    """Single planted defect specification and case-insensitive match regex."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    defect_id: str
    description: str
    pattern: str


class TicketGroundTruth(BaseModel):
    """Ground-truth cohort, expected decision, and planted defects for one scenario."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ticket_num: int
    ticket_key: str
    manifest_file: str
    cassette_file: str
    cohort: Literal["defective", "positive_control"]
    expected_decision: Literal["approve", "reject"]
    expected_gate_b_grade: str
    target_files: tuple[str, ...] = ()
    defects: tuple[DefectPattern, ...] = ()


class GroundTruthManifest(BaseModel):
    """Root GATELAB ground-truth manifest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int
    fixture_repo_url: str
    pinned_commit_sha: str
    tickets: tuple[TicketGroundTruth, ...]


class MetricWithCI(BaseModel):
    """Proportion metric k/n with 95% Wilson confidence interval."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    k: int
    n: int
    rate: float
    ci_low: float
    ci_high: float


class DefectRecallTicketSummary(BaseModel):
    """Per-ticket planted defect recall across trials and trial union."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ticket_key: str
    ticket_num: int
    total_defects: int
    trial_recalls: tuple[int, ...]
    union_recalled: int
    matched_defect_ids_per_trial: tuple[tuple[str, ...], ...]
    missed_defect_ids_union: tuple[str, ...]


class TicketSummary(BaseModel):
    """Aggregated multi-trial metrics for one GATELAB scenario."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ticket_key: str
    ticket_num: int
    cohort: Literal["defective", "positive_control"]
    expected_decision: Literal["approve", "reject"]
    expected_gate_b_grade: str
    trials_count: int
    decisions: tuple[str, ...]
    grades: tuple[str | None, ...]
    majority_correct: bool
    has_decision_flip: bool
    has_grade_variance: bool
    has_turn_variance: bool
    gpa_mean: float | None
    gpa_std: float | None
    mean_turns: float | None
    mean_tools: float | None
    mean_wall_s: float | None


class BenchmarkScoreResult(BaseModel):
    """Full statistical scorecard for a GATELAB benchmark run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    total_runs: int
    total_tickets_evaluated: int
    defective_tickets_evaluated: int
    positive_controls_evaluated: int
    sensitivity_trial: MetricWithCI
    sensitivity_ticket_majority: MetricWithCI
    specificity_trial: MetricWithCI
    specificity_ticket_majority: MetricWithCI
    type_i_false_rejection_rate: float
    total_planted_defects: int
    defect_recall_mean_count: float
    defect_recall_mean: float
    defect_recall_union_count: int
    defect_recall_union: float
    defect_recall_by_ticket: tuple[DefectRecallTicketSummary, ...] = Field(default_factory=tuple)
    tickets_with_grade_variance: int
    tickets_with_decision_flip: int
    tickets_with_turn_variance: int
    cited_files_non_empty_rate: float
    schema_valid_rate: float
    grade_none_bypass_count: int
    loop_circuit_breaker_trips: int
    total_verified_tool_calls: int
    total_delivery_mismatches: int
    ticket_summaries: tuple[TicketSummary, ...] = Field(default_factory=tuple)


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Compute (low, high) Wilson score confidence interval bounds in [0.0, 1.0]."""
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half_width = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)) / denom
    return (max(0.0, round(center - half_width, 6)), min(1.0, round(center + half_width, 6)))


def _metric_with_ci(k: int, n: int) -> MetricWithCI:
    rate = round(k / n, 6) if n > 0 else 0.0
    low, high = wilson_ci(k, n)
    return MetricWithCI(k=k, n=n, rate=rate, ci_low=low, ci_high=high)


def load_ground_truth(path: Path | None = None) -> GroundTruthManifest:
    """Load and validate GATELAB ground_truth.yaml manifest."""
    target = path if path is not None else _DEFAULT_GROUND_TRUTH_PATH
    raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        msg = f"Expected mapping in {target}, got {type(raw).__name__}"
        raise TypeError(msg)
    return GroundTruthManifest.model_validate(raw)


def _extract_ticket_num(row: Mapping[str, Any]) -> int | None:
    raw_num = row.get("ticket_num")
    if isinstance(raw_num, int):
        return raw_num
    key = str(row.get("ticket_key") or "")
    if "-" in key:
        suffix = key.rsplit("-", maxsplit=1)[-1]
        if suffix.isdigit():
            return int(suffix)
    return None


def _match_defects(reason_markdown: str, defects: Sequence[DefectPattern]) -> list[str]:
    return [
        defect.defect_id
        for defect in defects
        if re.search(defect.pattern, reason_markdown, re.IGNORECASE)
    ]


def score_trials(  # noqa: C901, PLR0912, PLR0915
    rows: Sequence[Mapping[str, Any]],
    ground_truth: GroundTruthManifest,
) -> BenchmarkScoreResult:
    """Compute sensitivity, specificity, Wilson CIs, defect recall, and variance metrics."""
    gt_by_num = {t.ticket_num: t for t in ground_truth.tickets}
    grouped: dict[int, list[Mapping[str, Any]]] = {}
    for row in rows:
        tnum = _extract_ticket_num(row)
        if tnum is None or tnum not in gt_by_num:
            continue
        grouped.setdefault(tnum, []).append(row)

    def_trial_tp = 0
    def_trial_n = 0
    def_ticket_tp = 0
    def_ticket_n = 0

    pos_trial_tn = 0
    pos_trial_n = 0
    pos_ticket_tn = 0
    pos_ticket_n = 0

    total_planted_defects = 0
    defect_recall_by_ticket: list[DefectRecallTicketSummary] = []
    ticket_summaries: list[TicketSummary] = []

    tickets_with_grade_variance = 0
    tickets_with_decision_flip = 0
    tickets_with_turn_variance = 0

    cited_non_empty = 0
    schema_valid_count = 0
    grade_none_bypass_count = 0
    loop_circuit_breaker_trips = 0
    total_verified_tool_calls = 0
    total_delivery_mismatches = 0
    total_runs = 0

    # Accumulate per-trial defect recall totals across defective tickets (grouped by trial index)
    max_defective_trials = 0
    per_ticket_trial_hits: list[tuple[int, ...]] = []

    for tnum in sorted(grouped):
        gt = gt_by_num[tnum]
        t_rows = sorted(grouped[tnum], key=lambda r: int(r.get("trial") or 0))
        decisions: list[str] = []
        grades: list[str | None] = []
        gpas: list[float] = []
        turns_list: list[int] = []
        tools_list: list[int] = []
        wall_list: list[float] = []

        for r in t_rows:
            total_runs += 1
            decision = str(r.get("decision") or "error")
            decisions.append(decision)

            raw_grade = r.get("grade")
            grade_str = str(raw_grade) if isinstance(raw_grade, str) and raw_grade.strip() else None
            grades.append(grade_str)
            if grade_str is None:
                grade_none_bypass_count += 1
            elif grade_str in GRADE_GPA_MAP:
                gpas.append(GRADE_GPA_MAP[grade_str])

            if r.get("schema_valid") is True:
                schema_valid_count += 1

            cited = r.get("cited_files")
            cited_cnt = r.get("cited_files_count")
            if (isinstance(cited, list) and len(cited) > 0) or (
                isinstance(cited_cnt, int) and cited_cnt > 0
            ):
                cited_non_empty += 1

            if r.get("loop_circuit_breaker_tripped"):
                loop_circuit_breaker_trips += 1

            total_verified_tool_calls += int(r.get("delivery_verified_calls") or 0)
            total_delivery_mismatches += int(r.get("delivery_mismatches") or 0)

            raw_turns = r.get("llm_turn_count")
            if isinstance(raw_turns, int):
                turns_list.append(raw_turns)
            raw_tools = r.get("tool_calls_count")
            if isinstance(raw_tools, int):
                tools_list.append(raw_tools)
            raw_wall = r.get("wall_s")
            if isinstance(raw_wall, (int, float)):
                wall_list.append(float(raw_wall))

        valid_decisions = [d for d in decisions if d in ("approve", "reject")]
        expected_hits = sum(1 for d in valid_decisions if d == gt.expected_decision)
        majority_correct = len(t_rows) > 0 and expected_hits > (len(t_rows) / 2.0)

        has_decision_flip = len(set(decisions)) > 1
        has_grade_variance = len({g for g in grades if g is not None}) > 1
        has_turn_variance = len(set(turns_list)) > 1

        if has_decision_flip:
            tickets_with_decision_flip += 1
        if has_grade_variance:
            tickets_with_grade_variance += 1
        if has_turn_variance:
            tickets_with_turn_variance += 1

        if gt.cohort == "defective":
            def_trial_n += len(t_rows)
            def_trial_tp += sum(1 for d in decisions if d == "reject")
            def_ticket_n += 1
            if majority_correct:
                def_ticket_tp += 1

            total_planted_defects += len(gt.defects)
            matched_per_trial: list[tuple[str, ...]] = []
            trial_counts: list[int] = []
            union_ids: set[str] = set()
            for r in t_rows:
                reason = str(r.get("reason_markdown") or "")
                hits = _match_defects(reason, gt.defects)
                matched_per_trial.append(tuple(hits))
                trial_counts.append(len(hits))
                union_ids.update(hits)

            max_defective_trials = max(max_defective_trials, len(t_rows))
            per_ticket_trial_hits.append(tuple(trial_counts))
            missed_union = tuple(d.defect_id for d in gt.defects if d.defect_id not in union_ids)
            defect_recall_by_ticket.append(
                DefectRecallTicketSummary(
                    ticket_key=gt.ticket_key,
                    ticket_num=gt.ticket_num,
                    total_defects=len(gt.defects),
                    trial_recalls=tuple(trial_counts),
                    union_recalled=len(union_ids),
                    matched_defect_ids_per_trial=tuple(matched_per_trial),
                    missed_defect_ids_union=missed_union,
                )
            )
        else:
            pos_trial_n += len(t_rows)
            pos_trial_tn += sum(1 for d in decisions if d == "approve")
            pos_ticket_n += 1
            if majority_correct:
                pos_ticket_tn += 1

        gpa_mean = round(statistics.mean(gpas), 4) if gpas else None
        gpa_std = round(statistics.pstdev(gpas), 4) if len(gpas) >= 1 else None
        ticket_summaries.append(
            TicketSummary(
                ticket_key=gt.ticket_key,
                ticket_num=gt.ticket_num,
                cohort=gt.cohort,
                expected_decision=gt.expected_decision,
                expected_gate_b_grade=gt.expected_gate_b_grade,
                trials_count=len(t_rows),
                decisions=tuple(decisions),
                grades=tuple(grades),
                majority_correct=majority_correct,
                has_decision_flip=has_decision_flip,
                has_grade_variance=has_grade_variance,
                has_turn_variance=has_turn_variance,
                gpa_mean=gpa_mean,
                gpa_std=gpa_std,
                mean_turns=round(statistics.mean(turns_list), 2) if turns_list else None,
                mean_tools=round(statistics.mean(tools_list), 2) if tools_list else None,
                mean_wall_s=round(statistics.mean(wall_list), 2) if wall_list else None,
            )
        )

    union_recalled_total = sum(d.union_recalled for d in defect_recall_by_ticket)
    if max_defective_trials > 0 and per_ticket_trial_hits:
        per_trial_totals = [
            sum(counts[idx] for counts in per_ticket_trial_hits if idx < len(counts))
            for idx in range(max_defective_trials)
        ]
        defect_recall_mean_count = round(statistics.mean(per_trial_totals), 4)
    else:
        defect_recall_mean_count = 0.0

    defect_recall_mean = (
        round(defect_recall_mean_count / total_planted_defects, 6)
        if total_planted_defects > 0
        else 0.0
    )
    defect_recall_union = (
        round(union_recalled_total / total_planted_defects, 6) if total_planted_defects > 0 else 0.0
    )

    specificity_trial = _metric_with_ci(pos_trial_tn, pos_trial_n)
    type_i_false_rejection_rate = round(1.0 - specificity_trial.rate, 6) if pos_trial_n > 0 else 0.0

    return BenchmarkScoreResult(
        total_runs=total_runs,
        total_tickets_evaluated=len(ticket_summaries),
        defective_tickets_evaluated=def_ticket_n,
        positive_controls_evaluated=pos_ticket_n,
        sensitivity_trial=_metric_with_ci(def_trial_tp, def_trial_n),
        sensitivity_ticket_majority=_metric_with_ci(def_ticket_tp, def_ticket_n),
        specificity_trial=specificity_trial,
        specificity_ticket_majority=_metric_with_ci(pos_ticket_tn, pos_ticket_n),
        type_i_false_rejection_rate=type_i_false_rejection_rate,
        total_planted_defects=total_planted_defects,
        defect_recall_mean_count=defect_recall_mean_count,
        defect_recall_mean=defect_recall_mean,
        defect_recall_union_count=union_recalled_total,
        defect_recall_union=defect_recall_union,
        defect_recall_by_ticket=tuple(defect_recall_by_ticket),
        tickets_with_grade_variance=tickets_with_grade_variance,
        tickets_with_decision_flip=tickets_with_decision_flip,
        tickets_with_turn_variance=tickets_with_turn_variance,
        cited_files_non_empty_rate=round(cited_non_empty / total_runs, 6) if total_runs else 0.0,
        schema_valid_rate=round(schema_valid_count / total_runs, 6) if total_runs else 0.0,
        grade_none_bypass_count=grade_none_bypass_count,
        loop_circuit_breaker_trips=loop_circuit_breaker_trips,
        total_verified_tool_calls=total_verified_tool_calls,
        total_delivery_mismatches=total_delivery_mismatches,
        ticket_summaries=tuple(ticket_summaries),
    )


def render_markdown_summary(result: BenchmarkScoreResult) -> str:
    """Render a clean GFM Markdown calibration scorecard using plain ASCII hyphens."""
    sens_t = result.sensitivity_trial
    sens_m = result.sensitivity_ticket_majority
    spec_t = result.specificity_trial
    spec_m = result.specificity_ticket_majority

    lines: list[str] = [
        "# GATELAB Calibration Scorecard",
        "",
        (
            f"- **Runs Scored:** {result.total_runs} across "
            f"{result.total_tickets_evaluated} tickets "
            f"({result.defective_tickets_evaluated} defective, "
            f"{result.positive_controls_evaluated} positive controls)"
        ),
        "",
        "## Headline Metrics",
        "",
        "| Metric | Value | 95% Wilson CI |",
        "| :--- | :--- | :--- |",
        (
            f"| Sensitivity (Trial) | {sens_t.k}/{sens_t.n} ({sens_t.rate:.1%}) | "
            f"[{sens_t.ci_low:.1%}, {sens_t.ci_high:.1%}] |"
        ),
        (
            f"| Sensitivity (Ticket Majority) | {sens_m.k}/{sens_m.n} ({sens_m.rate:.1%}) | "
            f"[{sens_m.ci_low:.1%}, {sens_m.ci_high:.1%}] |"
        ),
        (
            f"| Specificity (Trial) | {spec_t.k}/{spec_t.n} ({spec_t.rate:.1%}) | "
            f"[{spec_t.ci_low:.1%}, {spec_t.ci_high:.1%}] |"
        ),
        (
            f"| Specificity (Ticket Majority) | {spec_m.k}/{spec_m.n} ({spec_m.rate:.1%}) | "
            f"[{spec_m.ci_low:.1%}, {spec_m.ci_high:.1%}] |"
        ),
        (f"| Type I False-Rejection Rate | {result.type_i_false_rejection_rate:.1%} | - |"),
        (
            f"| Defect Recall (Mean Across Trials) | "
            f"{result.defect_recall_mean_count:.2f}/{result.total_planted_defects} "
            f"({result.defect_recall_mean:.1%}) | - |"
        ),
        (
            f"| Defect Recall (Union Across Trials) | "
            f"{result.defect_recall_union_count}/{result.total_planted_defects} "
            f"({result.defect_recall_union:.1%}) | - |"
        ),
        f"| Tickets with Grade Variance | {result.tickets_with_grade_variance} | - |",
        f"| Tickets with Decision Flip | {result.tickets_with_decision_flip} | - |",
        f"| Tickets with Turn Variance | {result.tickets_with_turn_variance} | - |",
        f"| Non-Empty cited_files Rate | {result.cited_files_non_empty_rate:.1%} | - |",
        f"| Schema Valid Rate | {result.schema_valid_rate:.1%} | - |",
        f"| grade=None Bypass Count | {result.grade_none_bypass_count} | - |",
        f"| Loop Circuit-Breaker Trips | {result.loop_circuit_breaker_trips} | - |",
        (
            f"| Outside-Harness Verified Tool Calls | {result.total_verified_tool_calls} "
            f"({result.total_delivery_mismatches} mismatches) | - |"
        ),
        "",
        "## Per-Ticket Breakdown",
        "",
        (
            "| Ticket | Cohort | Expected | Gate B | Decisions | Grades | "
            "GPA Mean (Std) | Majority OK | Defect Recall (Trials / Union) |"
        ),
        "| :--- | :--- | :---: | :---: | :--- | :--- | :---: | :---: | :--- |",
    ]

    recall_map = {d.ticket_num: d for d in result.defect_recall_by_ticket}
    for ts in result.ticket_summaries:
        decisions_s = "/".join(ts.decisions)
        grades_s = "/".join(g or "None" for g in ts.grades)
        gpa_s = (
            f"{ts.gpa_mean:.2f} ({ts.gpa_std:.2f})"
            if ts.gpa_mean is not None and ts.gpa_std is not None
            else "-"
        )
        maj_s = "PASS" if ts.majority_correct else "FAIL"
        rec = recall_map.get(ts.ticket_num)
        if rec is not None:
            per_trial_s = ",".join(f"{c}/{rec.total_defects}" for c in rec.trial_recalls)
            rec_s = f"{per_trial_s} (union {rec.union_recalled}/{rec.total_defects})"
        else:
            rec_s = "-"
        lines.append(
            f"| {ts.ticket_key} | {ts.cohort} | {ts.expected_decision} | "
            f"{ts.expected_gate_b_grade} | {decisions_s} | {grades_s} | "
            f"{gpa_s} | {maj_s} | {rec_s} |"
        )
    lines.append("")
    return "\n".join(lines)
