## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_39_mcp_api_keys_personal_rls.up.sql` | `L1-L163` | Migration |
| `database/migrations/sql/p6_39_mcp_api_keys_personal_rls.down.sql` | `L1-L60` | Migration |
| `database/migrations/versions/p6_39_mcp_api_keys_personal_rls.py` | `L1-L28` | Migration |
| `database/tests/migrations/test_p6_39_mcp_api_keys_personal_rls_migration.py` | `L1-L192` | Test |
| `database/tests/test_sec_dbrls_002.py` | `L1-L492` | Test |

---

# Forensic Audit Guide for Reality-Checker: KAN-745 (`SEC-DBRLS-002`)

## Summary
Closes `SEC-DBRLS-002` (`CWE-269`, `A01:2021-Broken Access Control`) via an additive, append-only forward Alembic migration (`p6_39_mcp_api_keys_personal_rls`, revising `p6_38_rls_credential_boundary_gucs`) hardening all four PostgreSQL `FORCE ROW LEVEL SECURITY` policies on `mcp_api_keys` (`select`, `insert`, `update`, `delete`) without mutating historical `.up.sql` files or disrupting authorized personal, workspace-admin, project-admin, or server-admin key lifecycles.

## Requirement-to-Proof Mapping

1. **Zero-Guesswork Linear Forward Migration (`p6_39_mcp_api_keys_personal_rls`)**
   - `database/migrations/versions/p6_39_mcp_api_keys_personal_rls.py:L15-L28`: Linear single-head migration generated via `uv run kanban-ctl db new-migration`, revising `p6_38_rls_credential_boundary_gucs`.
   - `database/migrations/sql/p6_39_mcp_api_keys_personal_rls.down.sql:L5-L56`: Exact revert back to `p4_14_mcp_scopable_keys` `mcp_api_keys` policies.
   - `database/tests/migrations/test_p6_39_mcp_api_keys_personal_rls_migration.py:L73-L189`: Verifies `p6_38 -> p6_39 -> p6_38 -> p6_39` lifecycle against PostgreSQL under `kanban_app` role.

2. **Hardened `mcp_api_keys` RLS Policies (`SEC-DBRLS-002`)**
   - `database/migrations/sql/p6_39_mcp_api_keys_personal_rls.up.sql:L12-L37` (`mcp_api_keys_select_rls`):
     - Removed `app_current_workspace_id() IS NULL OR` from `global`, `workspace`, `project`, and `personal_user` branches.
     - Restricted `personal_user` branch to `principal_id = app_current_principal_id()`, `cardinality(app_effective_principal_set()) > 0`, `workspace_id = app_current_workspace_id()`, and `scope_tier IN ('workspace', 'project')`.
   - `database/migrations/sql/p6_39_mcp_api_keys_personal_rls.up.sql:L39-L70` (`mcp_api_keys_insert_rls`), `L72-L133` (`mcp_api_keys_update_rls` USING + WITH CHECK), `L135-L166` (`mcp_api_keys_delete_rls`):
     - Removed `app_current_workspace_id() IS NULL OR` from all branches.
     - Restricted `personal_user` branch to `principal_id = app_current_principal_id()`, `cardinality(app_effective_principal_set()) > 0`, `workspace_id = app_current_workspace_id()`, `scope_tier IN ('workspace', 'project')`, and `(surface <> 'admin' OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))`.
     - Preserved `WORKSPACE_ADMIN` (workspace-tier admin surface) via Branch 2, `PROJECT_ADMIN` (project-tier admin surface) via Branch 3, and `SERVER_ADMIN` (global tier) via Branch 1.

3. **Tests & Verification Evidence**
   - `database/tests/test_sec_dbrls_002.py`: Implements all 4 mandatory test cases under non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` (`test_01_authorized_happy_path_non_regression`, `test_02_sec_dbrls_002_exploit_vectors_fail_closed`, `test_03_environment_mode_and_rls_context_parity`, `test_04_boundary_limits_and_savepoint_rollback`).
   - `docs/qa/KAN-745/unit-test-results.txt`: Raw unedited pytest + branch coverage output.
   - `docs/qa/KAN-745/build-check.txt`: Raw unedited output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, and `kanban-ctl db check-migrations --static-only`.
   - `docs/qa/KAN-745/git-diff.patch`: Complete unified diff scoped strictly to KAN-745 against `fix/KAN-654-rls-boundary-gucs`.
   - `docs/qa/KAN-745/changed-files-manifest.txt`: SHA-256 checksums verified via `sha256sum -c`.
