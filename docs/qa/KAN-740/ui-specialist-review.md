# UI Specialist Review - KAN-740 (`SEC-RBAC-007`)

- **Ticket:** KAN-740 (`[SEC-RBAC-007][HIGH] Foreign role_id Escalation Bypass in Batch Role-Labels and System Role Tampering by WORKSPACE_ADMIN`)
- **Commit Reviewed:** `585fa622` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/api/v1/admin/principals.py`, `kanban/api/v1/admin/rbac.py`, and `kanban/tests/api/test_sec_rbac_007.py`.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## `AuthStudioPage.tsx`, `RoleLabelPicker.tsx` & `RbacPolicyBuilder.tsx` Compatibility Verification
1. **Multi-Role Chip Picker & Batch Role-Label Assignment (`AuthStudioPage.tsx` / `RoleLabelPicker.tsx`):**
   - `assign_principal_role_label_endpoint`, `batch_set_principal_role_labels_endpoint`, and `remove_principal_role_label_endpoint` now verify `principal_id` and every requested `role_id` belong to `caller.workspace_id` before applying changes, with `BatchSetRoleLabelsRequest.role_ids` bounded to `max_length=100`.
   - `RoleLabelPicker.tsx` populates chip options strictly from the active workspace's `GET /api/v1/admin/rbac/roles` response, so legitimate batch replacements continue with 100% identical response schemas (`list[PrincipalRoleLabelItem]`).
2. **Role Permission Editing & Matrix Toggles (`RbacPolicyBuilder.tsx`):**
   - `set_role_permissions_endpoint` and `batch_update_role_permissions_endpoint` enforce `_is_protected_system_role` (returning canonical RFC 7807 `403 SYSTEM_ROLE_PROTECTED` when a non-`SERVER_ADMIN` attempts to mutate built-in system roles) and verify every `role_id` belongs to `caller.workspace_id` (`404 NOT_FOUND` otherwise).
   - `SERVER_ADMIN` users in `AuthStudioPage.tsx` (`<RbacPolicyBuilder isServerAdmin={true} />`) and `WORKSPACE_ADMIN` users editing custom workspace roles retain 100% unchanged permission matrix behavior; array caps (`permissions <= 200`, `role_ids <= 100`) sit well above UI matrix sizes.
3. **Role Cloning (`create_role_endpoint`):**
   - Validating `clone_from_role_id` belongs to `caller.workspace_id` (`404 NOT_FOUND` on foreign/missing source roles) and stripping `workspace:*` permissions for non-`SERVER_ADMIN` callers preserves full same-workspace role cloning UX in `RbacPolicyBuilder.tsx` with zero wire changes.

## Verdict
**APPROVED** - Commit `585fa622` introduces zero frontend regressions and preserves full UX and wire compatibility with `AuthStudioPage.tsx`, `RoleLabelPicker.tsx`, and `RbacPolicyBuilder.tsx`.
