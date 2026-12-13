## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_51_harden_role_bindings_server_admin_rls.down.sql` | `L1-L32` | Migration |
| `database/migrations/sql/p6_51_harden_role_bindings_server_admin_rls.up.sql` | `L1-L36` | Migration |
| `database/migrations/versions/p6_51_harden_role_bindings_server_admin_rls.py` | `L1-L28` | Migration |
| `database/tests/migrations/test_p6_51_harden_role_bindings_server_admin_rls_migration.py` | `L1-L44` | Test |
| `kanban/tests/api/test_sec_rbac_004.py` | `L434-L470, L500-L521` | Test |

---

# Forensic Verification Proof Packet - KAN-707 (SEC-RBAC-004)

**Ticket:** KAN-707 (`[SEC-RBAC-004][HIGH] WORKSPACE_ADMIN Can Escalate to SERVER_ADMIN via Principal Provisioning`)
**Branch:** `subagent-KAN-707-Branch-Remediator-self-8ec161d5` (branched from `main` at `e03fa1c2`, remediating the `agency-reality-checker-done-gate` veto on top of `9cd8d2dd` / `5b3e33e6`)

## Gate Veto Remediation Summary

1. **Dedicated Alembic Migration `p6_51_harden_role_bindings_server_admin_rls`:**
   - Generated linearly at current head `p6_50_agent_kill_switch_era_rpc` via `uv run kanban-ctl db new-migration`.
   - `database/migrations/sql/p6_51_harden_role_bindings_server_admin_rls.up.sql` recreates `role_bindings_insert_rls` (`WITH CHECK`) and `role_bindings_update_rls` (`USING` and `WITH CHECK`) on `role_bindings` to explicitly enforce `(role <> 'SERVER_ADMIN'::rbac_role OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))` alongside `workspace_id = app_current_workspace_id()` and `scope_type` role checks (`server` -> `SERVER_ADMIN`, `workspace` -> `SERVER_ADMIN`/`WORKSPACE_ADMIN`, `project` -> `SERVER_ADMIN`/`WORKSPACE_ADMIN`/`PROJECT_ADMIN`).
   - `database/migrations/sql/p6_51_harden_role_bindings_server_admin_rls.down.sql` cleanly restores the `p1_14_force_rls.up.sql` definitions of `role_bindings_insert_rls` and `role_bindings_update_rls`.
   - `database/tests/migrations/test_p6_51_harden_role_bindings_server_admin_rls_migration.py` verifies `upgrade -> downgrade -> upgrade` lifecycle and `pg_policies` parity.
2. **Expanded PostgreSQL `FORCE RLS` & `pg_policies` Verification (`kanban/tests/api/test_sec_rbac_004.py`):**
   - `test_case_4_rls_force_check_and_rollback_safety` (L423-L521) now inspects `pg_policies` on `role_bindings` to verify `role_bindings_insert_rls` (`with_check`) and `role_bindings_update_rls` (`qual` and `with_check`) explicitly enforce `role <> 'SERVER_ADMIN'::rbac_role` and `app_principal_has_role(NULL::uuid, ARRAY['SERVER_ADMIN'::text])`, and proves that direct SQL `INSERT` and `UPDATE` attempts to set `role = 'SERVER_ADMIN'::rbac_role` under `SET LOCAL ROLE kanban_app` bound to a `WORKSPACE_ADMIN` caller both raise `DBAPIError` and leave the target's `WORKSPACE_MEMBER` binding intact.
3. **Refreshed Line Numbers & Committed Specialist Approvals:**
   - Updated all line-number citations below to match current `kanban/admin/principal_service.py` and `kanban/api/v1/admin/principals.py` on `main`, and linked the committed **APPROVED** `docs/qa/KAN-707/api-specialist-review.md` and `docs/qa/KAN-707/ui-specialist-review.md` gate reviews.

## Requirement-to-Proof Traceability Matrix

| Requirement | Implementation Location | Verified Test Proof |
| :--- | :--- | :--- |
| Validate provisioning `role` against workspace-tier allowlist (`WORKSPACE_ADMIN`, `WORKSPACE_MEMBER`, `WORKSPACE_GUEST`) unless caller is verified active `SERVER_ADMIN` via `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` | `kanban/admin/principal_service.py` L48-L79 (`_WORKSPACE_PROVISION_ROLES`, `is_verified_server_admin`), L251-L278 (`validate_provision_role`), called before any DB writes in `provision_user` (L713) at L747 | `kanban/tests/api/test_sec_rbac_004.py` (`test_case_1_authorized_happy_path_non_regression`, `test_case_2_workspace_admin_escalation_and_bypass_closure`, `test_case_3_unscoped_mode_and_validation_edges`, `test_case_3b_rls_bound_session_spoofed_actor_rejected`) |
| Route initial role binding in `provision_user` through `bind_role` (with shared `is_verified_server_admin` guard) | `kanban/admin/principal_service.py` L790 (`await bind_role(session, workspace_id, creator_id, user_id, target_role, scope_type)`), `bind_role` at L1341 (guard at L1436-L1442) | `kanban/tests/api/test_sec_rbac_004.py` (`test_case_1_authorized_happy_path_non_regression`, `test_case_4_rls_force_check_and_rollback_safety`) and `kanban/tests/auth/test_auth_use_cases.py` |
| Enforce fail-closed validation at REST endpoint before dispatching `USER`, `GROUP`, or `AGENT` provisioning, plus OBO/ephemeral/project-boundary confinement | `kanban/api/v1/admin/principals.py` L181-L254 (`provision_principal_endpoint`, guards at L187-L202) | `kanban/tests/api/test_sec_rbac_004.py` (`test_case_2_workspace_admin_escalation_and_bypass_closure`, `test_case_3_unscoped_mode_and_validation_edges`) |
| PostgreSQL `FORCE ROW LEVEL SECURITY` explicitly blocks non-`SERVER_ADMIN` `INSERT` and `UPDATE` of `role='SERVER_ADMIN'` on `role_bindings` | `database/migrations/versions/p6_51_harden_role_bindings_server_admin_rls.py`, `database/migrations/sql/p6_51_harden_role_bindings_server_admin_rls.up.sql` (`role_bindings_insert_rls`, `role_bindings_update_rls`), `.down.sql` | `database/tests/migrations/test_p6_51_harden_role_bindings_server_admin_rls_migration.py` and `kanban/tests/api/test_sec_rbac_004.py::test_case_4_rls_force_check_and_rollback_safety` (L423-L521) |

## Verification Metrics

- **Migration, Model & RLS Catalog Suite:** `16 passed in 1.79s` across `test_p6_51_harden_role_bindings_server_admin_rls_migration.py`, `test_p1_17_models.py`, `test_p1_14_rls_catalog.py`, and `test_p1_14_rls_policies.py`
- **Targeted SEC-RBAC-004 Suite (`-W error -q`):** `5 passed in 2.27s` (0 warnings) in `kanban/tests/api/test_sec_rbac_004.py`
- **Combined RBAC, Principals, Auth & Security Regression Suite:** `424 passed in 95.95s` across `test_sec_rbac_004.py`, `test_sec_rbac_005.py`, `test_sec_rbac_007.py`, `test_sec_rbac_008.py`, `test_admin_principals.py`, `test_granular_rbac_api.py`, `test_auth_use_cases.py`, and `kanban/tests/security/` (recorded in `docs/qa/KAN-707/unit-test-results.txt`)
- **Statement + Branch Coverage (`--show-missing`):**
  - `kanban/admin/principal_service.py`: `95%` (`503 stmts, 20 miss, 188 branches, 14 partial`)
  - `kanban/api/v1/admin/principals.py`: `96%` (`207 stmts, 4 miss, 52 branches, 6 partial`)
  - `kanban/tests/api/test_sec_rbac_004.py`: `99%` (`170 stmts, 0 miss, 14 branches, 1 partial`)
  - Total: `96%` (`880 stmts, 24 miss, 254 branches, 21 partial`)
- **All Static Gates (exit 0, recorded in `docs/qa/KAN-707/build-check.txt` and `docs/qa/KAN-707/build-or-typecheck.txt`):**
  - `uv run python -m database.migrations.cli check-migrations --static-only` (`OK: All 118 migrations valid. Single head: p6_51_harden_role_bindings_server_admin_rls`)
  - `uv run ruff check .` (0 errors)
  - `uv run ruff format --check .` (4171 files already formatted)
  - `uv run mypy` (1696 source files, 0 issues)
  - `uv run lint-imports --no-cache` (2 contracts kept, 0 broken)
  - `uv run python -m scripts.check_no_dashes --all` (0 violations)

## Proof Packet Artifacts & Specialist Reviews

- `docs/qa/KAN-707/api-specialist-review.md` (Committed **APPROVED** Backend Architect review)
- `docs/qa/KAN-707/ui-specialist-review.md` (Committed **APPROVED** UI Designer review)
- `docs/qa/KAN-707/git-diff.patch` (remediation diff against `main` `e03fa1c2`)
- `docs/qa/KAN-707/unit-test-results.txt`
- `docs/qa/KAN-707/build-check.txt`
- `docs/qa/KAN-707/build-or-typecheck.txt`
- `docs/qa/KAN-707/contract-sample.json`
- `docs/qa/KAN-707/message-to-reality-checker.md`
- `docs/qa/KAN-707/changed-files-manifest.txt` (`sha256sum -c` verified)

*Visual UI screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.*
