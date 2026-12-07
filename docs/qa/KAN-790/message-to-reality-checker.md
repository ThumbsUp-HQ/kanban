# Verification Proof Packet - KAN-790 (SEC-DBRLS-010, CWE-863)

## Executive Summary
Closed `SEC-DBRLS-010` (`CWE-863`, High) across the forward Alembic migration `p6_47_harden_rbac_triggers_and_era` (`down_revision = p6_46_harden_tenant_rls_membership`), its clean rollback `.down.sql`, and all seven legitimate multi-principal `effective_resource_access` application callers without breaking existing RBAC/API/realtime/service workflows.

## Requirement-to-Proof Mapping

| Requirement | Implementation Location | Verification Proof |
| :--- | :--- | :--- |
| 1. Remove `'kanban_test'` backdoor from all 3 governance triggers (`rbac_role_permissions_governance_trg`, `rbac_roles_governance_trg`, `principal_role_labels_governance_trg`) | `database/migrations/sql/p6_47_harden_rbac_triggers_and_era.up.sql` | `test_p6_47_harden_rbac_triggers_and_era_migration.py` asserts `'kanban_test' not in pg_get_functiondef(...)` for all 3 functions; `test_sec_dbrls_010.py::test_cat2_*` proves `kanban_test` raises `42501` across all 3 tables |
| 2. Validate BOTH `OLD` and `NEW` tuples on `UPDATE` (plus `NEW.slug`/`NEW.system_role` in `rbac_roles_governance_trg`) | `database/migrations/sql/p6_47_harden_rbac_triggers_and_era.up.sql` | `test_sec_dbrls_010.py::test_cat2_*` blocks `WORKSPACE_ADMIN` downgrading/re-binding `OLD.role_id = system-admin`, escalating `NEW.role_id = system-admin`, `PROJECT_ADMIN` updating `OLD.project_id IS NULL` permissions, and promoting `rbac_roles.system_role = 'SERVER_ADMIN'` |
| 3. Extend `trg_principal_role_labels_after_sync` to `AFTER INSERT OR UPDATE OR DELETE` | `database/migrations/sql/p6_47_harden_rbac_triggers_and_era.up.sql` | `test_p6_47_harden_rbac_triggers_and_era_migration.py` verifies `tgenabled`/`pg_get_triggerdef` contains `UPDATE`; `test_sec_dbrls_010.py::test_cat3_*` verifies `UPDATE principal_role_labels` immediately updates `role_bindings` and `effective_resource_access` |
| 4. Restrict `effective_resource_access_select_rls` to own principals or `SERVER_ADMIN`/`WORKSPACE_ADMIN` + add capability-gated `SECURITY DEFINER` RPCs for multi-principal callers | `database/migrations/sql/p6_47_harden_rbac_triggers_and_era.up.sql` (`filter_principals_with_object_view`, `list_project_assignee_suggestions`, `authorize_realtime_event_recipients`), `kanban/services/{assignees,modules,issue_provenance,notifications,activity_feed}.py`, `kanban/issues/tree_service.py`, `kanban/realtime/rls_filter.py` | `test_sec_dbrls_010.py` (`test_cat1_*`, `test_cat2_*`, `test_cat4_*` including `SET LOCAL ROLE kanban_app` caller isolation and `00000000-...` hub/agent/cred gates) + `201 passed` across assignee, module, provenance, tree, notification, activity, and realtime suites |
| 5. Fix `app_principal_has_role(workspace_id, ...)` -> `NULL` in `report_templates` (`select`, `insert`, `update`, `delete`) and `issue_leases_delete_rls`, plus `SERVER_ADMIN` visibility on `report_templates_select_rls` | `database/migrations/sql/p6_47_harden_rbac_triggers_and_era.up.sql` | `test_p6_47_harden_rbac_triggers_and_era_migration.py` verifies policy clauses (`pg_policies`) across upgrade -> downgrade -> upgrade; `test_sec_dbrls_010.py` (`test_cat1_*`, `test_cat3_*`) verifies unscoped `WORKSPACE_ADMIN`, project-scoped `credential_projects` isolation, and cross-workspace `SERVER_ADMIN` visibility |
| 6. Align legacy test fixture seeders to `kanban_migrator` instead of `'kanban_test'` trigger bypass | `database/tests/{test_granular_rbac_rls,test_sec_dbrls_008}.py`, `kanban/tests/api/{test_sec_rbac_003,test_workspaces_api}.py` | All 4 suites pass cleanly under strict `CURRENT_USER IN ('postgres', 'kanban_migrator')` trigger enforcement |

## Security Note on `SECURITY DEFINER` Caller Verification
Inside `filter_principals_with_object_view`, `list_project_assignee_suggestions`, and `authorize_realtime_event_recipients`, PostgreSQL sets `CURRENT_USER` to the function owner (`kanban_migrator`). To distinguish non-superuser `kanban_app` sessions (including `SET LOCAL ROLE kanban_app` test contexts) from unswitched superuser/migrator maintenance contexts, the helpers resolve `v_caller_role := COALESCE(NULLIF(NULLIF(current_setting('role', true), ''), 'none'), SESSION_USER)` so `kanban_app` ALWAYS enforces `app_has_object_capability` / `app_principal_has_role` fail-closed.

## Test & Coverage Results (`docs/qa/KAN-790/unit-test-results.txt`)
- New tests (`-q -W error`, zero warnings): `5 passed in 1.15s` (`test_sec_dbrls_010.py` + `test_p6_47_harden_rbac_triggers_and_era_migration.py`)
- Full regression suite (`-q`): `201 passed in 134.36s` across 26 database, migration, RBAC, API, service, security, and realtime test suites
- Per-module branch + statement coverage: `test_sec_dbrls_010.py` `100%`, `rls_filter.py` `100%`, `issue_provenance.py` `100%`, `notifications.py` `99%`, `modules.py` `98%`, `assignees.py` `97%`, `tree_service.py` `95%`, `activity_feed.py` `85%` (with 100% statement execution on the KAN-790 modified `_filter_visible_principals` path; `94%` combined total)

## Specialist Reviews & Static Gates
- `docs/qa/KAN-790/ui-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`
- `docs/qa/KAN-790/api-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`
- `docs/qa/KAN-790/build-check.txt`: all 6 static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`) exit `0`
- `docs/qa/KAN-790/changed-files-manifest.txt`: `sha256sum -c` verified clean across all changed files and proof artifacts
