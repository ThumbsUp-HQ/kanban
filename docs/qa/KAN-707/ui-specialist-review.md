# UI Specialist Review - KAN-707 (`SEC-RBAC-004`)

- **Ticket:** KAN-707 (`[SEC-RBAC-004][HIGH] WORKSPACE_ADMIN Can Escalate to SERVER_ADMIN via Principal Provisioning`)
- **Commit Reviewed:** `18a8a8b7` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/admin/principal_service.py`, `kanban/api/v1/admin/principals.py`, and `kanban/tests/api/test_sec_rbac_004.py`.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## Admin Auth Studio & Local User Creation UI Compatibility Verification
1. **Add Local User Modal Role Options (`kanban/web/src/features/admin-auth/AuthStudioPage.tsx`):**
   - The `Add Local User` modal (`AuthStudioPage.tsx:1156-1296`) submits `POST /api/v1/admin/principals` (`createLocalUser`) with `Initial Role Grant` choices `WORKSPACE_MEMBER`, `WORKSPACE_ADMIN`, `SERVER_ADMIN`, and `WORKSPACE_GUEST` (`AuthStudioPage.tsx:1263-1273`).
   - All three workspace-tier options (`WORKSPACE_MEMBER`, `WORKSPACE_ADMIN`, `WORKSPACE_GUEST`) match `_WORKSPACE_PROVISION_ROLES` in `kanban/admin/principal_service.py` verbatim, and legitimate `SERVER_ADMIN` sessions in `AuthStudioPage.tsx` retain full ability to provision new `SERVER_ADMIN` users with local passwords and unchanged `201` response DTOs.
2. **Fail-Closed Rejection & Error Surfacing for Non-`SERVER_ADMIN` Callers:**
   - If a `WORKSPACE_ADMIN` or delegated/project-scoped caller attempts to provision `role='SERVER_ADMIN'`, `provision_principal_endpoint` and `validate_provision_role` / `bind_role` fail closed with canonical RFC 7807 `403 INSUFFICIENT_CAPABILITY` (`Only SERVER_ADMIN can grant SERVER_ADMIN role.` or `Delegated or project-scoped callers cannot grant SERVER_ADMIN role.`).
   - Invalid or out-of-tier roles return `422 VALIDATION_FAILED` with a structured `FieldError(path="role", ...)` payload compatible with `kanban/web/src/api/problem.ts` and `ErrorHelpHint`.
   - Note: `AuthStudioPage.tsx` currently lists `SERVER_ADMIN` in the `<select id="new-user-role">` unconditionally; if workspace-tier admins are ever granted access to that modal in a future UI ticket, hiding or disabling the `SERVER_ADMIN` `<option>` when `!currentUser?.is_server_admin` is a clean optional polish enhancement, but poses no regression today because `AuthStudioPage` is Server Admin gated and the backend enforces the invariant fail-closed.

## Verdict
**APPROVED** - Commit `18a8a8b7` introduces zero frontend regressions and preserves 100% compatibility with `AuthStudioPage.tsx` and the Local User Creation modal.
