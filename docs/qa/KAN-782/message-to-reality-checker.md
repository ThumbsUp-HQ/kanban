# Verification Proof Packet: KAN-782 (SEC-RBAC-014)

- **Ticket:** KAN-782 (`[SEC-RBAC-014][HIGH] Private Project Identifier Existence Oracle, Plan-Apply TOCTOU, and Unreset Transition Bypass in blueprint_service.py`)
- **Base Commit:** `40e445b4` (`main`)
- **Branch:** `fix/KAN-782-blueprint-oracle-locking`
- **Target Module:** `kanban/projects/blueprint_service.py`
- **Regression Suite:** `kanban/tests/api/test_sec_rbac_014.py`

## Requirement-to-Proof Mapping

### 1. Eliminated Private Project Identifier Existence Oracle (`CWE-200`, `A01:2021`)
- **Implementation:**
  - Added `_raise_uniform_blueprint_forbidden()` in [blueprint_service.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/kanban/projects/blueprint_service.py#L217-L226), raising `403 INSUFFICIENT_CAPABILITY` with the uniform detail `"Operation requires project creation privilege or ADMIN capability on target project."`.
  - Updated `compute_plan()` in [blueprint_service.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/kanban/projects/blueprint_service.py#L229-L314) to pre-evaluate `_require_project_creator(session, caller)` into `can_create_project` before branching on project existence, returning `_raise_uniform_blueprint_forbidden()` whenever a non-creator targets either a non-existent project (`project is None`), a hidden/unreadable project (`Capability.VIEW not in caps`), or a `VIEW`-only project (`Capability.ADMIN not in caps`).
  - Preserved `404` (`not_found()`) for non-RLS direct callers with `can_create_project=True` and explicit `DENY VIEW`, and `403 INSUFFICIENT_CAPABILITY` for `can_create_project=True` with explicit `DENY ADMIN` while holding `VIEW`.
- **Test Proof:**
  - `test_case_2a_blueprint_plan_existence_oracle_closed` and `test_case_3_direct_and_stale_plan_mode_parity` in [test_sec_rbac_014.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/kanban/tests/api/test_sec_rbac_014.py) assert byte-for-byte identical HTTP `403 INSUFFICIENT_CAPABILITY` responses (`status`, `code`, `title`, `detail`) across `GHOST14`, `PRIV14`, and `PUB14`, plus RLS/non-RLS `DENY VIEW` and `DENY ADMIN` edge cases.

### 2. Closed Plan-Apply TOCTOU Window via Savepoint + `FOR UPDATE` Row Locks (`CWE-362`)
- **Implementation:**
  - Extended `compute_plan(..., for_update: bool = False)` in [blueprint_service.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/kanban/projects/blueprint_service.py#L229-L261) to apply `.with_for_update()` on `Project` and on `Workspace.id` when `project is None` and `for_update=True`.
  - Moved `compute_plan(session, caller, blueprint, for_update=True)` and the `plan_sha256 != current_sha256` (`409 PLAN_STALE`) check INSIDE `async with session.begin_nested():` in `apply_blueprint()` at [blueprint_service.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/kanban/projects/blueprint_service.py#L550-L571), locking `Project` with `.with_for_update()` before mutating rows.
- **Test Proof:**
  - `test_case_2b_for_update_locking_and_transition_bypass_reset` spies on SQL statements executed during `apply_blueprint()` and verifies `FOR UPDATE` locks on `workspaces` (create path) and `projects` (update path).
  - `test_case_3_direct_and_stale_plan_mode_parity` verifies stale hashes reject inside `begin_nested()` with `409 PLAN_STALE`.

### 3. Immediate Reset of `app.transition_exec_id` Trigger Bypass (`CWE-284`)
- **Implementation:**
  - Captured `prev_exec_id = current_setting('app.transition_exec_id', true)` and wrapped `UPDATE issues SET state_id = ...` in a strict `try ... finally:` block in `apply_blueprint()` at [blueprint_service.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/kanban/projects/blueprint_service.py#L691-L709), immediately restoring `app.transition_exec_id` to `prev_exec_id or ""`.
- **Test Proof:**
  - `test_case_2b_for_update_locking_and_transition_bypass_reset` verifies `current_setting('app.transition_exec_id', true) in (None, "")` immediately after `apply_blueprint()` returns in the same transaction, and proves a subsequent direct `UPDATE issues SET state_id = ...` as `kanban_app` fails closed with `STATE_CHANGE_REQUIRES_TRANSITION_ENGINE`.

### 4. Positive Flows, Bounds, and RLS Tenant Isolation
- **Test Proof:**
  - `test_case_1_authorized_blueprint_plan_apply_and_migration` verifies `WORKSPACE_ADMIN` creation and `PROJECT_ADMIN` update (including `feature_overrides` and `modules_enabled`) via HTTP.
  - `test_case_4_rls_kanban_app_isolation_and_bounds` verifies `BlueprintState` WIP bound validation (`422`) and `kanban_app` `FORCE ROW LEVEL SECURITY` cross-tenant `404` isolation.

## Verification Artifacts
- [unit-test-results.txt](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/docs/qa/KAN-782/unit-test-results.txt): `22 passed in 30.92s` (`-q -W error`, 0 warnings) across `test_sec_rbac_014.py` (`99%`), `test_project_blueprint.py`, and `test_default_workflow_hooks.py`; `kanban/projects/blueprint_service.py` at `96%` branch+statement coverage; `96%` combined.
- [build-check.txt](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/docs/qa/KAN-782/build-check.txt): All 5 static gates pass (`ruff check .`, `ruff format --check .` 4048 files, `mypy` 1661 files, `lint-imports` 1472 files / 2 kept / 0 broken, `check_no_dashes --all`).
- [contract-sample.json](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/docs/qa/KAN-782/contract-sample.json): Canonical oracle-free response and locking/GUC reset contract summary.
- [git-diff.patch](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/docs/qa/KAN-782/git-diff.patch): Complete unified diff of staged implementation and test changes against `40e445b4`.
- [changed-files-manifest.txt](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/docs/qa/KAN-782/changed-files-manifest.txt): `sha256sum` integrity manifest verified with `sha256sum -c`.

Note: `api-specialist-review.md` and `ui-specialist-review.md` require coordinator-level `invoke_subagent` (not available to worker agents).
