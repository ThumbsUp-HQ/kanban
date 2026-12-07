# API Specialist Review - KAN-779 (SEC-RBAC-011)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-779` (`[SEC-RBAC-011][HIGH] Fail-Open Scope/Boundary Filtering, Ignored Explicit DENY, and Project Role Leak in granular_permissions.py`)
- **Commit Reviewed:** `9732bfc8` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/security/granular_permissions.py](file:///home/adamoutler/kanban/kanban/security/granular_permissions.py)
- [docs/qa/KAN-779/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-779/git-diff.patch)
- [docs/qa/KAN-779/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-779/unit-test-results.txt)
- [docs/qa/KAN-779/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-779/build-check.txt)

## Architecture & Security Evaluation

1. **Explicit DENY Precedence Over All ALLOW Sources (`_evaluate_single_principal_permissions`):**
   - Queries both `ALLOW` and `DENY` rows from `RbacRolePermission` and maps `ResourceAclEntry` `DENY` bitmasks via `_capability_mask_to_granular_permissions(deny_mask)`.
   - Removes the premature `return set(ALL_PERMISSIONS)` short-circuit for `SERVER_ADMIN` and returns `granted - denied` after unioning all role and ACL allow grants, ensuring explicit DENY overrides always take precedence.

2. **Project Role Binding & Label Scope Isolation:**
   - Tightens `PROJECT_ADMIN`, `WORKSPACE_MEMBER`/`MEMBER`, and `VIEWER` role-binding matching to `rb.project_id is None or rb.project_id == project_id` (removing `or project_id is None`), preventing single-project role bindings from leaking into workspace-level (`project_id=None`) permission checks.
   - Applies explicit `prl_scope` and `role_perm_scope` filters so project-scoped `PrincipalRoleLabel` and `RbacRolePermission` rows are excluded when `project_id is None`.

3. **Fail-Closed Token Scope & CredentialBoundary Filtering:**
   - `_filter_permissions_by_token_scope()` now returns `set()` on empty `token_scopes` instead of failing open, and excludes `_WRITE_EXCLUDED_ISSUE_PERMISSIONS` (`issue:delete`, `issue:archive`, `issue:manage_acl`) from `write`, `agent:write`, and `docs:write` scopes, aligning with `parse_token_scope_mask()` in `kanban/security/permissions.py`.
   - `_filter_permissions_by_boundary()` now enforces `allows_workspace(workspace_id)` and `allows_project(project_id)`, constrains `mask is None` to `permissions & ALL_PERMISSIONS`, and removes the fail-open fallback for unrecognized permission keys.

4. **Anti-Enumeration `404` on Missing `ISSUE_VIEW` (`require_permissions`):**
   - Invokes `not_found()` (`404 NOT_FOUND`) whenever `GranularPermission.ISSUE_VIEW.value in missing`, removing the unreachable `and not object_readable` branch.

## Verification & Quality Gates
- **Standalone Security Gate (`test_sec_rbac_011.py -q -W error`):** `5 passed in 1.44s`
- **Combined RBAC, Workspaces & Attachments Regression (`-q -W error`):** `74 passed in 79.86s`
- **Coverage:** `kanban/security/granular_permissions.py` **98%** (`230` stmts, `124` branches), `test_sec_rbac_011.py` **99%**, `test_sec_rbac_003.py` **99%**, `test_workspaces_api.py` **99%**, `test_attachments_api.py` **100%** (combined **99%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3794` files), `mypy` (`1585` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all clean with exit code `0`.
