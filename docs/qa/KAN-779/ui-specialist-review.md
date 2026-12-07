# UI Specialist Review - KAN-779 (`SEC-RBAC-011`)

- **Ticket:** KAN-779 (`[SEC-RBAC-011][HIGH] Fail-Open Scope/Boundary Filtering, Ignored Explicit DENY, and Project Role Leak in granular_permissions.py`)
- **Commit Reviewed:** `9732bfc8` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/security/granular_permissions.py`, `kanban/tests/api/test_sec_rbac_003.py`, and `kanban/tests/api/test_sec_rbac_011.py`.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## Interactive Browser UI & RBAC Matrix Compatibility Verification
1. **Explicit DENY Precedence Alignment (`RbacPolicyBuilder.tsx` & Access Manifest UI):**
   - `_evaluate_single_principal_permissions` now subtracts both `RbacRolePermission` `DENY` entries and `ResourceAclEntry` `DENY` masks from the union of all `ALLOW` grants (`granted - denied`). This aligns runtime enforcement 100% with the explicit DENY semantics displayed in the RBAC policy matrix and object sharing/ACL panels.
   - Scoping project-level `RoleBinding` and `PrincipalRoleLabel` rows strictly to matching `project_id` prevents false-positive workspace capability pills from appearing for single-project admins.
2. **Interactive Browser Session Parity & Scope Narrowing:**
   - Interactive browser sessions carry `"session"` in `token_scopes`, which `_filter_permissions_by_token_scope` passes through intact (preserving full create/edit/archive/delete/ACL capabilities for authorized human users).
   - Failing closed on empty `token_scopes`, excluding `issue:delete` / `issue:archive` / `issue:manage_acl` from plain `write` tokens, and enforcing workspace/project allowlists in `_filter_permissions_by_boundary` affect only restricted API/MCP credentials with zero impact on interactive browser UX.
3. **Uniform `404` Anti-Enumeration Compatibility:**
   - `require_permissions` now consistently raises `404` (`not_found()`) whenever `GranularPermission.ISSUE_VIEW` is missing, aligning cleanly with the frontend's uniform `NotFoundView` (`routes.tsx`) while continuing to return `403` when the caller can view the object but lacks a specific write permission.

## Verdict
**APPROVED** - Commit `9732bfc8` introduces zero frontend regressions and preserves full interactive browser UI and RBAC matrix UX compatibility.
