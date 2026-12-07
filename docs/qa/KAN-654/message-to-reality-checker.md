# Forensic Audit Guide for Reality-Checker: KAN-654 (`SEC-DBRLS-001`)

## Summary
Closes `SEC-DBRLS-001` (`CWE-863`, `A01:2021-Broken Access Control`) via an additive, append-only forward Alembic migration (`p6_38_rls_credential_boundary_gucs`, revising `p6_37_user_project_order`) without mutating historical `.up.sql` files or breaking authorized cross-workspace `SERVER_ADMIN` interactive sessions.

## Requirement-to-Proof Mapping

1. **Zero-Guesswork Linear Forward Migration (`p6_38_rls_credential_boundary_gucs`)**
   - `database/migrations/versions/p6_38_rls_credential_boundary_gucs.py:L15-L28`: Linear single-head migration generated via `uv run kanban-ctl db new-migration`, revising `p6_37_user_project_order`.
   - `database/migrations/sql/p6_38_rls_credential_boundary_gucs.down.sql:L4-L185`: Exact revert back to `p6_19` (`app_principal_has_role`) and `p6_04` (`app_has_object_capability`).
   - `database/tests/migrations/test_p6_38_rls_credential_boundary_gucs_migration.py:L55-L186`: Verifies `p6_37 -> p6_38 -> p6_37 -> p6_38` lifecycle against PostgreSQL under `kanban_app` role.

2. **`app_principal_has_role(p_project_id uuid, p_roles text[])` CredentialBoundary GUC Enforcement**
   - `database/migrations/sql/p6_38_rls_credential_boundary_gucs.up.sql:L35-L38` (`app.ephemeral_project_id`): Rejects (`RETURN FALSE`) before `SERVER_ADMIN` fast-path whenever `app.ephemeral_project_id` is set.
   - `database/migrations/sql/p6_38_rls_credential_boundary_gucs.up.sql:L42-L45` (`app.credential_workspaces`): Rejects (`RETURN FALSE`) when `app.credential_workspaces` is set and `app_current_workspace_id()` is `NULL` (unset or outside allowlist), while preserving unscoped interactive cross-workspace `SERVER_ADMIN` sessions (`credential_workspaces` unset).
   - `database/migrations/sql/p6_38_rls_credential_boundary_gucs.up.sql:L49-L56` (`app.credential_projects`): Rejects (`RETURN FALSE`) when `app.credential_projects` is set and `p_project_id IS NULL` OR `p_project_id` is outside the allowlist.
   - `database/migrations/sql/p6_38_rls_credential_boundary_gucs.up.sql:L60-L75` (`app.credential_capability_mask`): Rejects (`RETURN FALSE`) when mask `<= 0`; strips `'SERVER_ADMIN'`, `'WORKSPACE_ADMIN'`, and `'PROJECT_ADMIN'` from `v_effective_roles` whenever `(v_cred_mask & 64) <> 64` (missing `ADMIN = 64` bit).
   - `database/migrations/sql/p6_38_rls_credential_boundary_gucs.up.sql:L125-L148` (`app.agent_principal_id`): Enforces OBO intersection via `app_effective_principal_set_for(v_agent_id)` and requires both human and active agent in `v_ws` to hold a matching role in `v_effective_roles`.
   - Note on legacy test alignment: `kanban/tests/auth/test_admin_auth_cards_access.py:L645-L650` previously asserted `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` returned `True` under `app.credential_projects`; updated to `is False` to reflect the closed `SEC-DBRLS-001` bypass.

3. **`app_has_object_capability(p_object_id uuid, p_mask integer)` NULL Project Fail-Closed**
   - `database/migrations/sql/p6_38_rls_credential_boundary_gucs.up.sql:L203-L218`: Changed `ELSIF v_obj_proj IS NOT NULL THEN` to `ELSIF v_obj_proj IS NULL OR NOT (v_obj_proj = ANY (...)) THEN RETURN FALSE;` so workspace-level objects (`project_id IS NULL`, such as workspace docs, stickies, views) fail closed under project-scoped `app.credential_projects`.

4. **Tests & Verification Evidence**
   - `database/tests/test_sec_dbrls_001.py`: Implements all 4 mandatory test cases under non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` (`test_01_authorized_happy_path_non_regression`, `test_02_sec_dbrls_001_exploit_vectors_fail_closed`, `test_03_environment_mode_and_rls_context_parity`, `test_04_boundary_limits_and_savepoint_rollback`).
   - `docs/qa/KAN-654/unit-test-results.txt`: Raw unedited pytest + branch coverage output.
   - `docs/qa/KAN-654/build-or-typecheck.txt`: Raw unedited output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, and `kanban-ctl db check-migrations --static-only`.
   - `docs/qa/KAN-654/git-diff.patch`: Complete unified diff against `main`.
   - `docs/qa/KAN-654/changed-files-manifest.txt`: SHA-256 checksums verified via `sha256sum -c`.
