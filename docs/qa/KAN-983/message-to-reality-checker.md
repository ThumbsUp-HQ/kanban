# KAN-983 Verification Packet Summary (Round 3)

Branch: `fix/kan983-r3` (branched from `be6abf55e3e469d78d36d5827c6c9cf8e79289f7`; original feature base `5317eec29f`, merged at `b98ec1be17` with CI layer-split follow-up `016eb37ef` and Round-2 remediation).
Scope: Backend-only database migration, `IssueResponse` serialization, customizable `0..20` rework breaker bounds, countdown warnings, optional reset note, and MCP error/receipt mapping. Zero frontend UI edits.

## Round-3 Remediation Addressing Reality Checker Verdict (`#c4`)

### Blocking #1: "never on timeouts" and non-timeout `system_error` clause
Primary-source code verification:
- `kanban/workflows/async_gate.py`:
  - `GateCoordinator.record_failure` (`lines 1755-2114`) handles both `GATE_TIMEOUT` / `TIMED_OUT` (`is_timeout` at `line 1862`) and non-timeout `system_error` failures (`"system_error": not is_timeout`, `"outcome_kind": "timeout" if is_timeout else "system_error"` at `lines 1983-1984`).
  - Neither the `fail_open_warn` branch (`lines 1868-1953`) nor the fail-closed branch (`lines 1956-2114`) modifies `issue.rework_rejection_streak` or `issue.rework_tripped_at`, and neither sets or emits `rework_warning` in `verdict_json`, `fail_activity_payload` (`lines 2049-2052`), or `fail_outbox_payload` (`lines 2094-2097`).
  - Only genuine content rejections in `record_verdict` (`lines 1171-1235`) increment `rework_rejection_streak`, set `rework_tripped_at`, and attach `rework_warning`.
- `kanban/workflows/engine.py`:
  - `TransitionEngine._handle_hook_failure` (`lines 1041-1097`) handles `SYNC_HOOK_BUDGET_EXCEEDED` and `SYNC_HOOK_OUTPUT_INVALID` failures. It never increments `issue.rework_rejection_streak`, never sets `issue.rework_tripped_at`, and never emits `rework_warning` (`execution.verdict_json` remains untouched).
  - Only genuine guest hook rejections (`is_reject` branch at `lines 723-802`) increment `rework_rejection_streak`, set `rework_tripped_at`, and attach `rework_warning`.
- New automated tests added in `kanban/tests/workflows/test_rework_breaker_bounds_and_warnings.py` (`TestTimeoutAndSystemErrorNeverIncrementBreaker`):
  - `test_record_failure_timeout_and_system_error_do_not_increment_or_warn[GATE_TIMEOUT-timed_out-timeout-False]` (PASSED)
  - `test_record_failure_timeout_and_system_error_do_not_increment_or_warn[AGENT_RUNTIME_ERROR-rejected-system_error-True]` (PASSED)
  - `test_engine_handle_hook_failure_never_increments_or_warns[SYNC_HOOK_BUDGET_EXCEEDED]` (PASSED)
  - `test_engine_handle_hook_failure_never_increments_or_warns[SYNC_HOOK_OUTPUT_INVALID]` (PASSED)

### Blocking #2: `hooks_service.py` and `workflow_hooks.py` null-vs-omitted semantics
Primary-source code verification:
- `kanban/workflows/hooks_service.py`:
  - `WorkflowHookCreateRequest.max_rework_attempts` (`lines 83-91`): `int | None = Field(default=None, ge=0, le=20, ...)`
  - `WorkflowHookUpdateRequest.max_rework_attempts` (`line 111`): `int | None = Field(default=None, ge=0, le=20)`
  - `WorkflowHookResponse.max_rework_attempts` and `effective_max_rework_attempts` (`lines 159-160`)
  - `WorkflowHookService.serialize_hook` (`lines 480-483, 520-521`): resolves `effective_max_rework_attempts` via `resolve_effective_max_rework_attempts(hook_max=hook.max_rework_attempts, project_default=proj_max_rework)` (explicit `isinstance(..., int) and not isinstance(..., bool)` check so `0` is never treated as falsy).
  - `WorkflowHookService.update_hook` (`lines 914-915`):
    `if "max_rework_attempts" in payload.model_fields_set: hook.max_rework_attempts = payload.max_rework_attempts`
    - Explicit JSON `0`: `"max_rework_attempts"` is in `model_fields_set`, sets `hook.max_rework_attempts = 0` (disabled).
    - Omitted field: `"max_rework_attempts"` is absent from `model_fields_set`, leaves `hook.max_rework_attempts` unchanged.
    - Explicit JSON `null`: `"max_rework_attempts"` is in `model_fields_set`, sets `hook.max_rework_attempts = None` (inherits project default).
- `kanban/api/v1/workflow_hooks.py`:
  - `PATCH /workflow-hooks/{hook_id}` (`update_workflow_hook`, `lines 73-88`): accepts `body: WorkflowHookUpdateRequest` and delegates directly to `WorkflowHookService.update_hook(session, caller, hook_id, body)`.
- New automated test added in `kanban/tests/workflows/test_rework_breaker_bounds_and_warnings.py` (`TestWorkflowHookPatchNullVsOmitted`):
  - `test_patch_hook_zero_vs_omitted_vs_explicit_null` exercises `update_workflow_hook` and `WorkflowHookService.update_hook` end-to-end across `0`, omitted, and explicit `null` against a project default of `5` (PASSED).

### Blocking #3: All 4 `rework_*` fields on BOTH detail and list read paths (plus ETag)
Primary-source code verification:
- Exact 4 field names in `kanban/api/v1/schemas/issues.py` (`lines 341-360`):
  1. `rework_rejection_streak: int` (`line 341`)
  2. `rework_tripped_at: datetime | None` (`line 346`)
  3. `rework_max_attempts: int` (`line 350`)
  4. `rework_remaining_attempts: int | None` (`line 356`)
- Single-issue detail path (`serialize_issue` in `kanban/services/issues.py`):
  - Computation: `lines 811-821`
  - `IssueResponse(...)` assignment: `lines 862-865`
  - ETag computation: `line 868`
- List/batch path (`serialize_issues_batch` in `kanban/services/issues.py`):
  - Computation: `lines 1550-1560`
  - `IssueResponse(...)` assignment: `lines 1603-1606`
  - ETag computation: `line 1611`
- ETag inclusion (`compute_issue_etag` in `kanban/services/issues.py`):
  - `rework_repr` construction: `lines 664-675`
  - Included in hashed `parts`: `line 698`
- New automated tests added in `kanban/tests/workflows/test_rework_breaker_bounds_and_warnings.py` (`TestIssueListAndDetailReworkFields`):
  - `test_detail_and_list_serialization_match_rework_fields_and_etag[3-2-None-3-1]` (PASSED)
  - `test_detail_and_list_serialization_match_rework_fields_and_etag[0-2-None-0-None]` (PASSED)
  - `test_detail_and_list_serialization_match_rework_fields_and_etag[3-3-tripped_at2-3-0]` (PASSED)
  Verifies all 4 `rework_*` fields match identically across `serialize_issue` and `serialize_issues_batch`, and `detail.etag == item.etag`.

### Secondary Items Addressed
1. **Migration `p6_72` constraint rename and downgrade `0 -> 1` clamp (operator-visible rollback behavior):**
   - `database/migrations/sql/p6_72_customizable_rework_breaker_bounds.up.sql`:
     - On `workflow_transition_hooks`, drops legacy auto-generated `workflow_transition_hooks_max_rework_attempts_check` (from `p6_10`) and adds explicitly named `ck_workflow_transition_hooks_max_rework` (`CHECK (max_rework_attempts IS NULL OR max_rework_attempts BETWEEN 0 AND 20)`).
     - On `default_workflow_hooks`, drops legacy auto-generated `default_workflow_hooks_max_rework_attempts_check` (from `p6_24`) and adds explicitly named `chk_default_workflow_hooks_max_rework` (`CHECK (max_rework_attempts BETWEEN 0 AND 20)`).
   - `database/migrations/sql/p6_72_customizable_rework_breaker_bounds.down.sql`:
     - Operator-visible rollback behavior: before restoring the `BETWEEN 1 AND 20` check constraint and `NOT NULL DEFAULT 3`, `default_workflow_hooks.max_rework_attempts` values `< 1` (i.e. `0` / disabled) are clamped to `1`, and `workflow_transition_hooks.max_rework_attempts` `NULL` values are backfilled to `3` and values `< 1` are clamped to `1`. Operators rolling back `p6_72` should note that any disabled (`0`) hooks become active with threshold `1`, and inheriting (`NULL`) hooks become explicit `3`.
2. **MCP HTTP 409 client transport test:**
   - Upgraded `mcp/tests/agent/test_rework_breaker_mcp_mapping.py` with `test_client_request_maps_http_409_rework_loop_limit`, which sends a real HTTP 409 `application/problem+json` response through `KanbanApiClient.request()` via `httpx.MockTransport` and asserts `KbMcpError.code == McpErrorCode.REWORK_LOOP_LIMIT_EXCEEDED` (PASSED).

## Code & Test Files (24 total)
- `database/migrations/sql/p6_72_customizable_rework_breaker_bounds.down.sql`
- `database/migrations/sql/p6_72_customizable_rework_breaker_bounds.up.sql`
- `database/migrations/versions/p6_72_customizable_rework_breaker_bounds.py`
- `database/models/projects.py`
- `database/models/workflow.py`
- `database/tests/migrations/test_p6_72_customizable_rework_breaker_bounds_migration.py`
- `database/tests/test_p1_17_models.py`
- `kanban/api/v1/admin/default_workflow_hooks.py`
- `kanban/api/v1/issue_workflow.py`
- `kanban/api/v1/schemas/issues.py`
- `kanban/api/v1/schemas/projects.py`
- `kanban/services/issues.py`
- `kanban/services/projects.py`
- `kanban/tests/workflows/test_rework_breaker_bounds_and_warnings.py`
- `kanban/workflows/async_gate.py`
- `kanban/workflows/engine.py`
- `kanban/workflows/gate_types.py`
- `kanban/workflows/hooks_service.py`
- `mcp/errors.py`
- `mcp/internal_client.py`
- `mcp/surfaces/agent/complete_work.py`
- `mcp/surfaces/agent/transition_ticket.py`
- `mcp/tests/agent/test_complete_work.py`
- `mcp/tests/agent/test_rework_breaker_mcp_mapping.py`

## QA Evidence Artifacts (8 files in `docs/qa/KAN-983/`)
1. `docs/qa/KAN-983/api-specialist-review.md`
2. `docs/qa/KAN-983/build-check.txt`
3. `docs/qa/KAN-983/changed-files-manifest.txt` (31 SHA-256 entries: 24 code/test files + 7 QA artifacts; excludes itself to avoid circular hash; verified with `sha256sum -c`)
4. `docs/qa/KAN-983/git-diff.patch` (full diff of all 24 code/test files vs base `5317eec29f`)
5. `docs/qa/KAN-983/message-to-reality-checker.md` (this file)
6. `docs/qa/KAN-983/primary-source-excerpts.md`
7. `docs/qa/KAN-983/ui-specialist-review.md`
8. `docs/qa/KAN-983/unit-test-results.txt` (verbatim pytest output with `-W error` on isolated PG16: 11 + 1 + 20 + 10 = 42 passed, `OVERALL_EXIT=0`)

## Test Results Summary (Real PostgreSQL 16, `-W error`)
- `database/tests/test_p1_17_models.py`: 11 passed (`SUITE_1_EXIT=0`)
- `database/tests/migrations/test_p6_72_customizable_rework_breaker_bounds_migration.py`: 1 passed (`SUITE_2_EXIT=0`)
- `kanban/tests/workflows/test_rework_breaker_bounds_and_warnings.py`: 20 passed (`SUITE_3_EXIT=0`)
- `mcp/tests/agent/test_rework_breaker_mcp_mapping.py` + `mcp/tests/agent/test_complete_work.py`: 10 passed (`SUITE_4_EXIT=0`)
- Total: 42 passed, 0 failed, `OVERALL_EXIT=0`.
- Static checks on Round-3 modified test files: `ruff check` = 0, `ruff format --check` = 0, `mypy` = 0, `check_no_dashes.py --all` = 0.
