# API Specialist Review - KAN-631

- **Ticket:** `KAN-631` (`[KB-GATELAB-BENCHMARK-CLI-DOCS] Ship Reproducible kanban-agent benchmark-gatelab Suite, Pinned/Hermetic Fixture Resolver & GATELAB_EVALUATION.md`)
- **Commit Reviewed:** `0fd79071f68d383ed01a2f534fca86c5d8f59cd8`
- **Reviewer:** `backend-architect` (API/Backend Specialist)
- **Verdict:** APPROVED

## Scope Audited
- `agent/cli.py`
- `agent/cli_commands/benchmark_gatelab.py`
- `agent/benchmarks/gatelab/fixture_repo.py`
- `agent/benchmarks/gatelab/runner.py`
- `agent/benchmarks/gatelab/scorer.py`
- `agent/benchmarks/gatelab/manifests/ground_truth.yaml`
- `agent/benchmarks/gatelab/manifests/agent_config.yaml`
- `docs/GATELAB_EVALUATION.md`
- `agent/tests/cli/test_benchmark_gatelab.py`

## Security, Contract, and Architecture Verification

1. **Zero-Shell `subprocess` Execution (`agent/benchmarks/gatelab/fixture_repo.py`):**
   - Verified `_run_git` (lines 74-89) and `_resolve_clone_repo` `git cat-file -e` probe (lines 220-228) invoke `subprocess.run([_GIT_BIN, *args], ...)` strictly with list-based argv, explicit binary path resolution (`shutil.which("git") or "/usr/bin/git"`), `capture_output=True`, `text=True`, and zero `shell=True` usage.

2. **Fail-Closed `FIXTURE_SHA_MISMATCH` Pinning (`fixture_repo.py` & `benchmark_gatelab.py`):**
   - `DEFAULT_PINNED_COMMIT_SHA` in `fixture_repo.py` (line 30) and `pinned_commit_sha` in `manifests/ground_truth.yaml` (line 3) both pin `f431bf8af52ea80cf2bd2d589dc7ee7365f94a6d`.
   - `_verify_head_sha` (lines 92-103) resolves `HEAD^{commit}` via `git rev-parse --verify` and raises `ValueError("FIXTURE_SHA_MISMATCH: ...")` whenever `head_sha != pinned_commit_sha` unless `--allow-unpinned-sha` is explicitly set.
   - `handle_benchmark_gatelab` (lines 212-224) maps `FIXTURE_SHA_MISMATCH` to `ExitCode.SCHEMA_OR_POLICY_VIOLATION` (exit code `2`) with structured `SchemaStatus(valid=False, status="failed", error_code="FIXTURE_SHA_MISMATCH")` and `ContextScrubber` sanitization.

3. **Hermetic Offline `synthetic` Fixture Builder (`fixture_repo.py`):**
   - `_create_synthetic_repo` (lines 160-197) deterministically materializes all target files from `ground_truth.yaml` and verification proof artifacts from `manifests/tickets/*.yaml`, emits valid CRC-checked `1x1` RGBA PNGs (`_make_1x1_png`) for `.png` screenshot paths, pins `GIT_AUTHOR_DATE` and `GIT_COMMITTER_DATE` to `SYNTHETIC_GIT_DATE = "2026-12-06T12:00:00Z"`, and cleans up `TemporaryDirectory` cleanly via context manager exit and exception rollback.
   - `resolve_fixture_repo` (`repo_source="auto"`) automatically selects `synthetic` when `provider == "fixture"` or `air_gap=True`, guaranteeing zero network activity during offline smoke/CI runs.

4. **Statistical Scorer: Wilson 95% CI, `X/28` Planted Defect Recall, and Multi-Trial Variance (`scorer.py` & `ground_truth.yaml`):**
   - `ground_truth.yaml` defines all 15 scenarios (10 defective scenarios `GATELAB-1`..`GATELAB-10` totaling exactly 28 planted defects, plus 5 clean positive controls `GATELAB-11`..`GATELAB-15`) validated via strict `ConfigDict(frozen=True, extra="forbid")` Pydantic models.
   - `wilson_ci` (lines 172-182) accurately computes bounded `[0.0, 1.0]` 95% Wilson score intervals (`z = 1.959963984540054`) with safe `n <= 0` handling.
   - `score_trials` computes trial-level and strict-majority (`> 50%`) sensitivity and specificity, `type_i_false_rejection_rate`, case-insensitive regex defect recall across per-trial mean (`defect_recall_mean_count / 28`) and multi-trial union (`defect_recall_union_count / 28`), multi-trial variance (`tickets_with_grade_variance`, `tickets_with_decision_flip`, `tickets_with_turn_variance`, ordinal 13-grade `GRADE_GPA_MAP` mean/pstdev), and harness health invariants (`schema_valid_rate`, `cited_files_non_empty_rate`, `grade_none_bypass_count`, `loop_circuit_breaker_trips`, `total_verified_tool_calls`, `total_delivery_mismatches`).
   - `render_markdown_summary` outputs clean GFM tables using plain ASCII hyphens (`-`) only.

5. **Append-Only `summary.jsonl` Resume, Outside-Harness Delivery Verification, and `--score-only` (`runner.py` & `cli.py`):**
   - `benchmark-gatelab` is cleanly registered in `agent/cli.py` (lines 293-300) and returns a 4-section `ValidationReport` (`kb-cli-validation-report/v1`).
   - `run_gatelab_benchmark` indexes existing `summary.jsonl` rows via `_completed_keys` (skipping `(ticket_num, trial)` pairs whose `decision` is `"approve"` or `"reject"`, while re-running incomplete/errored trials) and appends each newly completed row atomically as sorted-key JSONL alongside per-trial `*_report.json` and `*_transcript.json` artifacts.
   - `--score-only` re-scores any existing `summary.jsonl` completely offline without invoking any LLM provider or Git repository checkout.
   - Delivery mismatches (`TOOL_DELIVERY_MISMATCH`), schema failures (`SCHEMA_VALIDATION_FAILED`), and `--require-pass` threshold misses (`BENCHMARK_THRESHOLD_MISSED`) all fail closed with exit code `2`.

6. **Documentation & Automated Test Coverage (`docs/GATELAB_EVALUATION.md` & `test_benchmark_gatelab.py`):**
   - `docs/GATELAB_EVALUATION.md` documents the 4 design principles, 1-command recipes (offline `<1s` synthetic smoke test, `15 x 3` live Ollama/Gemini/OpenAI calibration, subset runs, and `--score-only`), the complete 15-scenario catalog (Cohort A 28 defects + Cohort B 5 positive controls), Dual-Gate A/B comparison protocol, and statistical metric definitions using plain ASCII punctuation.
   - `agent/tests/cli/test_benchmark_gatelab.py` thoroughly tests manifest/cassette integrity (including zero em/en-dash enforcement), `synthetic`/`path`/`clone` modes, `FIXTURE_SHA_MISMATCH`, Wilson CIs, defect recall, variance, `summary.jsonl` resume skipping vs error retry, `--score-only`, and all CLI exit code paths (`0`, `1`, `2`).

## Blocking Issues
None. Ready for closure.
