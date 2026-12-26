# API and Backend Specialist Gate Review - KAN-889 (`[KB-ACHIEVEMENTS-ZERO-DEFECT-STREAK-GATE-GUARD]`)

- **Ticket:** `KAN-889` (`[KB-ACHIEVEMENTS-ZERO-DEFECT-STREAK-GATE-GUARD] Enforce Real-Gate-Only Increment & Fix Cumulative Value Inflation on Zero-Defect Streak`)
- **Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Reviewed Commit:** `fd2a6bc74ce6715ec5de82933abc91f2fe5dfb83`
- **Worktree Inspected:** `swarm-b-889-24f6e110`

---

## 1. Trophy Yard API Contract and Cumulative `raw_val` Inflation Fix (`kanban/api/v1/achievements.py`)

- **Inspected Lines:** `kanban/api/v1/achievements.py:101-116`, `199-218`, `315-356`, `398-401`, `459-470`.
- **Findings:**
  - In `_compute_series_counter()` (`L213-216`), `current_value` for `metric_key == "quality.zero_defect_streak"` now resolves directly to `best_streak` instead of `max(raw_val, best_streak)`. Because `kb_infra.apply_metric_signal` increments `value` monotonically and never resets `value` on `streak_mode = 'reset'`, binding `current_value = best_streak` eliminates post-rejection cumulative inflation on `belly_up_bliss_streak` tier progress.
  - `AchievementsSummary` (`ConfigDict(extra="forbid")`) exposes `current_zero_defect_streak: int = 0` alongside `best_zero_defect_streak: int`, populated in `_load_counter_stats()` across `quality.zero_defect_streak` counter rows in a single `FORCE RLS`-scoped SQL query with zero extra database round-trips.
  - `kanban/web/src/features/achievements/achievementsApi.ts` types `current_zero_defect_streak?: number` with `(summary.current_zero_defect_streak ?? 0)` fallback in `TrophyYardPanel.tsx`, preserving backward compatibility with older cached payloads.

## 2. Two-Layer Real-Gate-Only Increment Guard and Timeout Reset (`kanban/achievements/{rules,evaluator}.py`)

- **Inspected Lines:** `kanban/achievements/rules.py:428-440`, `613-638` and `kanban/achievements/evaluator.py:473-535`, `926-996`.
- **Findings:**
  - **Layer 1 - Pure Payload Validation (`rules.py`):** `is_valid_gate_approved_payload()` rejects missing, boolean, or non-UUID `execution_id` values, rejects `fail_open_warn` or `gate_bypassed` markers, and requires `gate_evaluated is not False` before emitting `MetricSignalSpec(metric_key="quality.zero_defect_streak", delta=1, streak_mode="increment")`. `derive_simple_signals_for_activity()` also emits `streak_mode="reset"` (`delta=0`) on `GATE_REJECTED`, `GATE_ABORTED_STALE`, `GATE_TIMED_OUT`, and `SYNC_HOOK_REJECTED`.
  - **Layer 2 - Database Execution and Enabled-Hook Verification (`evaluator.py`):** `_verify_real_gate_execution_pass()` queries `WorkflowTransitionExecution` and `WorkflowHookInvocation` (outer-joined to `WorkflowTransitionHook`) inside `workspace_id`, verifying that `execution.status == "approved"`, `verdict_json` carries no `fail_open_warn` or `gate_bypassed` degradation, zero hook invocations ended in `{"error", "timed_out", "rejected", "skipped"}`, and at least one invocation ran on an enabled hook (`is_enabled is True`) with status in `{"allowed", "mutated"}`. Transitions with `0` active hooks (`complete_work`, `transition_ticket`, `PATCH /issues/{key}`, `POST /issues/{key}/move`), disabled hooks, `fail_open_warn` passes, and forged `GATE_APPROVED` events never increment `quality.zero_defect_streak`.

## 3. Background Worker `actor_channel` Attribution and Ephemeral Agent RLS Scope (`kanban/workflows/async_gate.py` & `evaluator.py`)

- **Inspected Lines:** `kanban/workflows/async_gate.py:303-357`, `518-532`, `563`, `628-631`, `694`, `798-831`, `937-987`, `1077`, `1128-1140`, `1249-1257`, `1330-1333`, `1397-1400`, `1568-1664`, `1760`, and `kanban/achievements/evaluator.py:354-470`.
- **Findings:**
  - `AgentGateDispatcher` persists the invoking caller's `actor_channel` (`"human"` or `"agent_delegated"`) into `WorkflowHookInvocation.output_json` and `GATE_PENDING` activity payloads. `GateCoordinator._resolve_execution_actor_channel()` and `evaluator._resolve_gate_execution_actor_channel()` resolve that original channel across background `GateWorkerRunner` sessions (where `session.info` runs under an admin worker context), ensuring `GATE_APPROVED`, `GATE_REJECTED`, `GATE_ABORTED_STALE`, `GATE_TIMED_OUT`, and `SYNC_HOOK_REJECTED` all update and reset the identical `(principal_id, actor_channel)` `user_metric_counters` row.
  - `_ephemeral_agent_write_scope()` marks `session.info["_in_ephemeral_agent_scope"] = True` while `app.principal_id` is temporarily switched to the `AGENT` principal and replays deferred `GATE_APPROVED` envelopes immediately after restoring `app.principal_id`, preventing `FORCE ROW LEVEL SECURITY` visibility mismatches during execution verification.

## 4. Test Coverage and Static Verification

- **Backend and Frontend Suites (`docs/qa/KAN-889/unit-test-results.txt`):**
  - `66 passed` in backend Pytest across `test_zero_defect_streak_gate_guard.py`, `test_achievements_api.py`, `test_metric_evaluator.py`, `test_async_gate.py`, and security suites (`100%` coverage on `kanban/achievements/rules.py`, `99%` on `kanban/api/v1/achievements.py`, `94%` on `kanban/achievements/evaluator.py`).
  - `14 passed` in Vitest (`TrophyYardPanel.test.tsx`) with `99.44%` line coverage across touched frontend files.
- **Static Checks (`docs/qa/KAN-889/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy`, `lint-imports` (`2 kept, 0 broken`), `scripts.check_no_dashes --all`, `pnpm typecheck`, `eslint --max-warnings 0`, and `vite build` all exited `0`.

Verdict: APPROVED
