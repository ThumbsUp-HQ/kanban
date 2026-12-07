# UI Specialist Review - KAN-780 (`SEC-RBAC-012`)

- **Ticket:** KAN-780 (`[SEC-RBAC-012][HIGH] Missing Stage-2 Capability.DELETE Re-Check, permanent_purge Scope Bypass, and Incomplete Project Soft-Trash`)
- **Commit Reviewed:** `b702338f` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/api/v1/admin/destructive.py`, `kanban/services/destructive_lifecycle.py`, and tests.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## Destructive Lifecycle Modal & Trash Bin UI Compatibility Verification
- `api_admin_list_trash` preserves the exact `TrashedObjectList` response DTO (`items`, `retention_days`, `total`) while expanding `PrincipalGroupClosure` for group-inherited `PROJECT_ADMIN` users so Trash Bin items render consistently with group-based project admin permissions.
- Re-verifying `Capability.DELETE` at Stage 2 (`execute_delete`) for both `trash` and `permanent_purge`, gating `SET LOCAL kanban.allow_project_delete = 'on'` after authorization, and cascading project soft-trash/restore across all descendant objects (`issues`, `docs`, `pages`, `stickies`, `cycles`, `modules`, `views`) preserve the exact 2-stage confirmation phrase, blast-radius preview, and RFC 7807 error contracts (`403 SERVER_ADMIN_REQUIRED`, `409 SOFT_TRASH_REQUIRED_FIRST`, `404`) consumed by the frontend destructive confirmation modal and Trash Bin UI.

## Verdict
**APPROVED** - Commit `b702338f` introduces zero frontend regressions and maintains full compatibility with the 2-stage destructive confirmation and Trash Bin UI flows.
