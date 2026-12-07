# API Specialist Review - KAN-790 (SEC-DBRLS-010)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-790` (`[SEC-DBRLS-010][HIGH] RBAC Governance Trigger Backdoors, Incomplete UPDATE Sync, and Unrestricted effective_resource_access SELECT RLS`)
- **Commit Reviewed:** `bc4c7bf5` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `database/migrations/sql/p6_47_harden_rbac_triggers_and_era.up.sql`
- `database/migrations/sql/p6_47_harden_rbac_triggers_and_era.down.sql`
- `docs/qa/KAN-790/git-diff.patch`
- `docs/qa/KAN-790/message-to-reality-checker.md`

## Evaluation
1. **RBAC Governance Triggers & Sync Completeness (`p6_47_harden_rbac_triggers_and_era`):**
   - Removes the `'kanban_test'` backdoor from `rbac_role_permissions_governance_trg`, `rbac_roles_governance_trg`, and `principal_role_labels_governance_trg`.
   - Validates both `OLD` and `NEW` rows on `UPDATE` (blocking `WORKSPACE_ADMIN` downgrade/re-bind of `system-admin` and `PROJECT_ADMIN` widening of workspace permissions) and extends `trg_principal_role_labels_after_sync` to `AFTER INSERT OR UPDATE OR DELETE`.
2. **Restricted `effective_resource_access` SELECT & Capability-Gated RPCs:**
   - Restricts `effective_resource_access_select_rls` to own principals or `SERVER_ADMIN`/`WORKSPACE_ADMIN`, and introduces three narrowly scoped `SECURITY DEFINER` RPCs (`filter_principals_with_object_view`, `list_project_assignee_suggestions`, `authorize_realtime_event_recipients`) verifying caller role via `COALESCE(NULLIF(NULLIF(current_setting('role', true), ''), 'none'), SESSION_USER)` so `kanban_app` always enforces object capabilities fail-closed.
   - Fixes `app_principal_has_role(workspace_id, ...)` to `NULL` across `report_templates` and `issue_leases_delete_rls`.
3. **Verification & Quality Gates:**
   - `5 passed` (`-q -W error`, including full upgrade/downgrade/upgrade migration test), `201 passed` regression; coverage: `test_sec_dbrls_010.py` 100%, `rls_filter.py` 100%, `issue_provenance.py` 100%, `notifications.py` 99%, `modules.py` 98%, `assignees.py` 97%, `tree_service.py` 95%, `activity_feed.py` 85% (non-blocking advisory: 100% on the modified `_filter_visible_principals` path). All 6 static gates clean.
