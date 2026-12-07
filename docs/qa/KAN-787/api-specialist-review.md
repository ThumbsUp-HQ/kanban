# API Specialist Review - KAN-787 (SEC-DBRLS-007)

- **Reviewer Scope:** API & Database RLS Contract Verification
- **Ticket:** KAN-787 (`[SEC-DBRLS-007][HIGH] Privilege Escalation in approved_wasm_modules, workflow_transition_executions, workflow_gate_transcripts & commit_attestations RLS`)
- **Result:** APPROVED (Zero Breaking API Changes; Fail-Closed RLS Enforced)

## Endpoint & Caller Compatibility Audit
1. **`approved_wasm_modules_update_rls` (`p5_13` -> `p6_44`):**
   - Verified `kanban/api/v1/workflow_hooks.py:187-206` (`list_approved_wasm_modules`) gates admin role and only sets `allow_seed = caller.aal_level >= AAL2_MIN_LEVEL`, and `kanban/workflows/builtins.py:184-191` wraps built-in updates in an explicit `begin_nested()` `SAVEPOINT` catching `DBAPIError`.
   - Mirroring the `WITH CHECK` role (`SERVER_ADMIN`/`WORKSPACE_ADMIN` for `project_id IS NULL`; `SERVER_ADMIN`/`WORKSPACE_ADMIN`/`PROJECT_ADMIN` for `project_id IS NOT NULL`) + `app_current_aal_level() >= 2` predicate into `USING` blocks Project A Admin from hijacking workspace-wide or Project B WASM module rows via `UPDATE`.
2. **`workflow_transition_executions` & `workflow_hook_invocations` (`p5_17a` -> `p6_44`):**
   - Verified `TransitionEngine` (`kanban/workflows/engine.py`), `GateCoordinator` (`kanban/workflows/async_gate.py`), `GateTimeoutSweeper` (`kanban/workflows/gate_sweeper.py`), `gate_worker.py` (`admin_ctx`), and `project_config.py` (`delete_state`) run under principals with `EDIT (4)` / `TRANSITION (8)` or `PROJECT_ADMIN` / `WORKSPACE_ADMIN` / `SERVER_ADMIN`.
   - Raising `INSERT`/`UPDATE` capability threshold from `VIEW (1)` to `4` (`EDIT`), `8` (`TRANSITION`), or project/workspace/server admin (with `issues.project_id` match check) plus restricting `workflow_hook_invocations_delete_rls` to admins blocks `VIEWER` forgery and arbitrary member deletes without disrupting any authorized API caller.
3. **`workflow_gate_transcripts` (`p6_27` -> `p6_44`):**
   - Verified `upsert_gate_transcript` and `persist_sync_hook_transcript` (`kanban/workflows/transcripts.py`) run in authorized transition/agent/admin contexts (`EDIT`/`TRANSITION` or admin). `SELECT` stays on `VIEW (1)`; `INSERT`/`UPDATE` requires `4|8` or admin + issue/project match; `DELETE` requires `PROJECT_ADMIN`/`WORKSPACE_ADMIN`/`SERVER_ADMIN`.
4. **`commit_attestations` (`p6_11` -> `p6_44`):**
   - Verified `project_repo_bindings` (`p5_19b`) already restricts binding mutations to `PROJECT_ADMIN`/`WORKSPACE_ADMIN`/`SERVER_ADMIN` or project `ADMIN (64)` and reads to `VIEW (1)`.
   - Scoped `commit_attestations_select_rls` via `project_repo_bindings` + `app_has_object_capability(prb.project_id, 1)` + `cardinality(app_effective_principal_set()) > 0`.
   - Restricted `INSERT`/`UPDATE`/`DELETE` to non-ephemeral (`app.ephemeral_project_id` unset) `SERVER_ADMIN`/`WORKSPACE_ADMIN`/`PROJECT_ADMIN` or project `ADMIN (64)` via `project_repo_bindings`, blocking plain `WORKSPACE_MEMBER`, `VIEWER`, ephemeral tokens, and cross-project principals from forging or tampering `verified = TRUE` attestations.
