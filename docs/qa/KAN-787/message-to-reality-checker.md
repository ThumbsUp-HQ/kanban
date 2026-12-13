## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_44_harden_phase56_rls_policies.down.sql` | `L1-L124` | Migration |
| `database/migrations/sql/p6_44_harden_phase56_rls_policies.up.sql` | `L1-L286` | Migration |
| `database/migrations/versions/p6_44_harden_phase56_rls_policies.py` | `L1-L28` | Migration |
| `database/tests/migrations/test_p6_44_harden_phase56_rls_policies_migration.py` | `L1-L93` | Test |
| `database/tests/test_sec_dbrls_007.py` | `L1-L1101` | Test |

---

# Message to Reality Checker - KAN-787 (SEC-DBRLS-007)

## Summary of Fix
Implemented Alembic migration `p6_44_harden_phase56_rls_policies` (revising `p6_43_harden_ai_provider_secret_rls`, single linear head at 109 migrations) to close CWE-269 privilege escalation vulnerabilities across four Phase 5-6 PostgreSQL RLS policy sets without breaking any legitimate workflow callers:

1. **`approved_wasm_modules_update_rls`** ([p6_44_harden_phase56_rls_policies.up.sql](../../database/migrations/sql/p6_44_harden_phase56_rls_policies.up.sql#L14-L33)):
   - Mirrored the admin role (`SERVER_ADMIN`/`WORKSPACE_ADMIN` for `project_id IS NULL`; `SERVER_ADMIN`/`WORKSPACE_ADMIN`/`PROJECT_ADMIN` for `project_id IS NOT NULL`) and `app_current_aal_level() >= 2` predicate from `WITH CHECK` into `USING`, preventing Project A admins or non-admins from hijacking workspace-wide or Project B WASM rows via `UPDATE`.
2. **`workflow_transition_executions` & `workflow_hook_invocations`** ([p6_44_harden_phase56_rls_policies.up.sql](../../database/migrations/sql/p6_44_harden_phase56_rls_policies.up.sql#L35-L129)):
   - Replaced read-only `VIEW (1)` capability check on `INSERT` and `UPDATE` with `EDIT (4)` / `TRANSITION (8)` capability or project/workspace/server admin role, enforced matching `issues.workspace_id` / `issues.project_id` on `workflow_transition_executions`, and restricted `workflow_hook_invocations_delete_rls` strictly to `PROJECT_ADMIN`/`WORKSPACE_ADMIN`/`SERVER_ADMIN` scoped to the execution's `project_id`.
3. **`workflow_gate_transcripts`** ([p6_44_harden_phase56_rls_policies.up.sql](../../database/migrations/sql/p6_44_harden_phase56_rls_policies.up.sql#L131-L184)):
   - Replaced read-only `VIEW (1)` capability check on `INSERT` and `UPDATE` with `EDIT (4)` / `TRANSITION (8)` capability or project/workspace/server admin role plus `issues.workspace_id` / `issues.project_id` match, and restricted `workflow_gate_transcripts_delete_rls` strictly to `PROJECT_ADMIN`/`WORKSPACE_ADMIN`/`SERVER_ADMIN`.
4. **`commit_attestations`** ([p6_44_harden_phase56_rls_policies.up.sql](../../database/migrations/sql/p6_44_harden_phase56_rls_policies.up.sql#L186-L259)):
   - Scoped `commit_attestations_select_rls` via `project_repo_bindings` + `app_has_object_capability(prb.project_id, 1)` + `cardinality(app_effective_principal_set()) > 0`.
   - Restricted `INSERT`, `UPDATE`, and `DELETE` via `project_repo_bindings` strictly to non-ephemeral (`NULLIF(current_setting('app.ephemeral_project_id', true), '') IS NULL`) `SERVER_ADMIN`/`WORKSPACE_ADMIN`/`PROJECT_ADMIN` or project `ADMIN (64)` capability, blocking plain `WORKSPACE_MEMBER`, `VIEWER`, ephemeral tokens, and cross-project principals from forging or tampering `verified = TRUE` attestations.

## Requirement-to-Proof Mapping
- **Authorized non-regression:** `database/tests/test_sec_dbrls_007.py::test_authorized_phase56_operations_succeed` plus 74 regression tests across `test_p1_14_rls_catalog.py`, `test_p1_17_models.py`, `test_workflow_hooks_ddl.py`, `test_sec_dbrls_003.py`..`006.py`, `kanban/tests/workflows/test_ci_and_slsa_attestation_gates.py`, `kanban/tests/workflows/test_workflow_hooks_api.py`, and `kanban/tests/workflows/test_gate_transcripts.py` (`docs/qa/KAN-787/unit-test-results.txt`).
- **Exploit closure:** `test_exploit_wasm_update_using_bypass_blocked`, `test_exploit_viewer_cannot_forge_executions_invocations_or_transcripts`, `test_exploit_non_admin_delete_and_project_id_forgery_blocked`, and `test_exploit_member_cannot_forge_or_read_cross_project_commit_attestations` in `database/tests/test_sec_dbrls_007.py`.
- **Credential boundary & AAL2 parity:** `test_credential_boundary_guc_parity_phase56` (`app.ephemeral_project_id`, `app.credential_capability_mask`, `app.credential_projects`, `app.credential_workspaces`) and `test_boundary_null_gucs_and_savepoint_rollback`.
- **Migration reversibility:** `database/tests/migrations/test_p6_44_harden_phase56_rls_policies_migration.py` verifies `upgrade -> pg_policies assert -> downgrade to p6_43 -> pg_policies assert -> re-upgrade to p6_44` cleanly (`2/2` with `test_p6_27_workflow_gate_transcripts_migration.py` under `-q -W error`).
- **Static checks & Coverage:** All 6 static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `kanban-ctl db check-migrations --static-only`) passed (`docs/qa/KAN-787/build-check.txt`); `database/tests/test_sec_dbrls_007.py` achieved `99%` branch+statement coverage (`>=95%`), `8/8` new tests passed under `-q -W error`.

## Observation for Merge/CI Ordering
- Running `database/tests/migrations/test_p6_27_workflow_gate_transcripts_migration.py` calls cluster-global `bootstrap_cluster()` and stops at revision `p6_27` before `p6_43`, which re-grants `"agent-runtime"` to `kanban_app` globally on the shared PG instance if executed right before `test_sec_dbrls_006.py` without an intervening `p6_43+` migration test. Documented for `@merge-ci` awareness; `p6_44` does not alter `p6_43` or `bootstrap.py`.
