# API & Security Specialist Review: KAN-983 (commit `efc5fe1cd343aed6d62568de348e923fd85b1149`)

## Verified Source Citations
- `database/migrations/sql/p6_72_customizable_rework_breaker_bounds.up.sql:1-26`:
  - `projects` (`:5-9`): adds `default_max_rework_attempts SMALLINT NOT NULL DEFAULT 3` with `chk_projects_default_max_rework_attempts CHECK (default_max_rework_attempts BETWEEN 0 AND 20)`.
  - `workflow_transition_hooks` (`:13-19`): drops `NOT NULL` and `DEFAULT`, drops legacy unnamed inline constraint `workflow_transition_hooks_max_rework_attempts_check` (`:16`) plus `ck_workflow_transition_hooks_max_rework` (`:17`), and adds `CHECK (max_rework_attempts IS NULL OR max_rework_attempts BETWEEN 0 AND 20)`.
  - `default_workflow_hooks` (`:22-26`): drops legacy unnamed inline constraint `default_workflow_hooks_max_rework_attempts_check` (`:23`) plus `chk_default_workflow_hooks_max_rework` (`:24`), and adds `CHECK (max_rework_attempts BETWEEN 0 AND 20)`.
- `database/migrations/sql/p6_72_customizable_rework_breaker_bounds.down.sql:1-23`:
  - Cleanly clamps `0 -> 1`, backfills `NULL -> 3`, restores `NOT NULL DEFAULT 3` and `BETWEEN 1 AND 20`, and drops `projects.default_max_rework_attempts` and its constraint.
- `database/tests/test_p1_17_models.py:754-790`:
  - `test_rework_breaker_bounds_model_constraints` asserts column nullability, Python/server defaults (`3`), and named `CHECK` constraints across `Project`, `WorkflowTransitionHook`, and `DefaultWorkflowHook`.
- `database/tests/test_p1_17_models.py:793-864`:
  - `test_rework_breaker_bounds_roundtrip_and_constraints` verifies live DB persistence of `0`, `20`, and `None` (on `WorkflowTransitionHook`) and `IntegrityError` rejection of `-1` and `21` across all 3 tables.

## Findings
- Dropping the legacy unnamed inline PostgreSQL CHECK constraints (`workflow_transition_hooks_max_rework_attempts_check` and `default_workflow_hooks_max_rework_attempts_check`) resolves the `0 = disabled` conflict cleanly on PostgreSQL 16.
- Migration upgrade/downgrade symmetry, ORM metadata parity, and live DB boundary enforcement tests all pass inspection.

**Verdict:** `APPROVED`

## Round-3 Security Re-Audit (04445c781)

Verdict: **APPROVED**

- Blocking #1 PASS: `test_record_failure_timeout_and_system_error_do_not_increment_or_warn` and `test_engine_handle_hook_failure_never_increments_or_warns` assert streak unchanged, `rework_tripped_at is None`, `rework_warning` absent/`None`.
- Blocking #2 PASS: `test_patch_hook_zero_vs_omitted_vs_explicit_null` verifies real `update_workflow_hook` -> `WorkflowHookService.update_hook` (`0` disabled, omitted unchanged, explicit `null` inherits `5`).
- Blocking #3 PASS: `test_detail_and_list_serialization_match_rework_fields_and_etag` verifies real `serialize_issue` and `serialize_issues_batch` match across all 4 `rework_*` fields and `detail.etag == item.etag`.
- Secondary PASS: `p6_72` constraint renames and `0 -> 1` downgrade clamp documented; `httpx.MockTransport` HTTP 409 client mapping test verified.
