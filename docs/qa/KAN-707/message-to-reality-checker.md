# Forensic Verification Proof Packet - KAN-707 (SEC-RBAC-004)

**Ticket:** KAN-707 (`[SEC-RBAC-004][HIGH] WORKSPACE_ADMIN Can Escalate to SERVER_ADMIN via Principal Provisioning`)
**Branch:** `fix/KAN-707-ws-admin-provisioning-esc` (stacked on `fix/KAN-693-granular-perm-boundary`)

## Requirement-to-Proof Traceability Matrix

| Requirement | Implementation Location | Verified Test Proof |
| :--- | :--- | :--- |
| Validate provisioning `role` against workspace-tier allowlist (`WORKSPACE_ADMIN`, `WORKSPACE_MEMBER`, `WORKSPACE_GUEST`) unless caller is verified active `SERVER_ADMIN` via `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` | `kanban/admin/principal_service.py` L45-L106 (`_WORKSPACE_PROVISION_ROLES`, `is_verified_server_admin`, `validate_provision_role`), called before any DB writes in `provision_user` at L504 | `kanban/tests/api/test_sec_rbac_004.py` (`test_case_1_authorized_happy_path_non_regression`, `test_case_2_workspace_admin_escalation_and_bypass_closure`, `test_case_3_unscoped_mode_and_validation_edges`, `test_case_3b_rls_bound_session_spoofed_actor_rejected`) |
| Route initial role binding in `provision_user` through `bind_role` (with shared `is_verified_server_admin` guard at L1147) | `kanban/admin/principal_service.py` L546-L547 (`await bind_role(session, workspace_id, creator_id, user_id, target_role, scope_type)`), L1146-L1153 | `kanban/tests/api/test_sec_rbac_004.py` (`test_case_1_authorized_happy_path_non_regression`, `test_case_4_rls_force_check_and_rollback_safety`) and `kanban/tests/auth/test_auth_use_cases.py` |
| Enforce fail-closed validation at REST endpoint before dispatching `USER`, `GROUP`, or `AGENT` provisioning, plus OBO/ephemeral/project-boundary confinement | `kanban/api/v1/admin/principals.py` L186-L201 (`provision_principal_endpoint`) | `kanban/tests/api/test_sec_rbac_004.py` (`test_case_2_workspace_admin_escalation_and_bypass_closure`, `test_case_3_unscoped_mode_and_validation_edges`) |
| PostgreSQL `FORCE ROW LEVEL SECURITY` blocks direct `role='SERVER_ADMIN'` (`scope_type='server'`) inserts under `kanban_app` (`role_bindings_insert_rls` in `p1_14_force_rls.up.sql`) | Verified existing `role_bindings_insert_rls` + `role_bindings_check` under `SET LOCAL ROLE kanban_app` | `kanban/tests/api/test_sec_rbac_004.py::test_case_4_rls_force_check_and_rollback_safety` |

## Verification Metrics

- **Targeted SEC-RBAC-004 Suite (`-W error`):** `5 passed in 2.10s` (0 warnings) in `kanban/tests/api/test_sec_rbac_004.py`
- **Combined Principals + Auth + Security Regression Suite:** `374 passed in 73.22s` across `test_sec_rbac_004.py`, `test_admin_principals.py`, `test_granular_rbac_api.py`, `test_auth_use_cases.py`, and `kanban/tests/security/` (recorded in `docs/qa/KAN-707/unit-test-results.txt`)
- **Statement + Branch Coverage (`--show-missing`):**
  - `kanban/admin/principal_service.py`: `96%` (`441 stmts, 9 miss, 166 branches, 12 partial`)
  - `kanban/api/v1/admin/principals.py`: `95%` (`189 stmts, 5 miss, 42 branches, 7 partial`)
  - `kanban/tests/api/test_sec_rbac_004.py`: `99%` (`158 stmts, 0 miss, 12 branches, 1 partial`)
- **All 5 Static Gates (exit 0, recorded in `docs/qa/KAN-707/build-check.txt` and `docs/qa/KAN-707/build-or-typecheck.txt`):**
  - `uv run ruff check .`
  - `uv run ruff format --check .` (3589 files already formatted)
  - `uv run mypy` (1538 source files, 0 issues)
  - `uv run lint-imports` (2 contracts kept, 0 broken)
  - `uv run python -m scripts.check_no_dashes --all`

## Proof Packet Artifacts

- `docs/qa/KAN-707/git-diff.patch` (strictly scoped against `fix/KAN-693-granular-perm-boundary`)
- `docs/qa/KAN-707/unit-test-results.txt`
- `docs/qa/KAN-707/build-check.txt`
- `docs/qa/KAN-707/build-or-typecheck.txt`
- `docs/qa/KAN-707/contract-sample.json`
- `docs/qa/KAN-707/message-to-reality-checker.md`
- `docs/qa/KAN-707/changed-files-manifest.txt` (`sha256sum -c` verified)

*Visual UI screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`. Note: `api-specialist-review.md` and `ui-specialist-review.md` require coordinator-level `invoke_subagent` invocation outside swarm-worker tool scope.*
