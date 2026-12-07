# API Specialist Review - KAN-741 (SEC-RBAC-008)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-741` (`[SEC-RBAC-008][HIGH] WORKSPACE_ADMIN Can Mint ALL_PERMISSIONS via Custom Role Slug Hijacking ('SERVER_ADMIN')`)
- **Commit Reviewed:** `e0efb1f0` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/api/v1/admin/rbac.py](file:///home/adamoutler/kanban/kanban/api/v1/admin/rbac.py)
- [kanban/api/v1/admin/principals.py](file:///home/adamoutler/kanban/kanban/api/v1/admin/principals.py)
- [kanban/security/granular_permissions.py](file:///home/adamoutler/kanban/kanban/security/granular_permissions.py)
- [docs/qa/KAN-741/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-741/git-diff.patch)
- [docs/qa/KAN-741/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-741/unit-test-results.txt)
- [docs/qa/KAN-741/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-741/build-check.txt)

## Architecture & Security Evaluation

1. **System-Role-Only Fallback Enforcement (`granular_permissions.py` & `rbac.py`):**
   - `kanban/security/granular_permissions.py` defines `RESERVED_BUILTIN_ROLE_SLUGS` (all lowercased keys of `DEFAULT_BUILTIN_ROLE_PERMISSIONS` plus `"server-admin"` and `"system_admin"`).
   - `_evaluate_single_principal_permissions()` now skips `DEFAULT_BUILTIN_ROLE_PERMISSIONS` fallback whenever `role_obj.is_system` is False, closing the privilege escalation sink even for pre-existing custom roles with spoofed slugs.
   - `list_roles_endpoint()`, `create_role_endpoint()` (clone path), and `get_role_permissions_endpoint()` in `kanban/api/v1/admin/rbac.py` similarly gate built-in default permission fallback behind `is_system` parity.

2. **Case-Insensitive Reserved Slug Rejection (`create_role_endpoint`):**
   - `create_role_endpoint()` strips and lowercases `body.slug` (or `_slugify(body.name)`), rejects empty slugs and any slug matching `RESERVED_BUILTIN_ROLE_SLUGS` (including hyphen-to-underscore normalization) with HTTP `422 RESERVED_ROLE_SLUG`, and persists the normalized lowercase slug.

3. **Defense-in-Depth Escalation Guard (`_check_role_label_escalation`):**
   - `kanban/api/v1/admin/principals.py` expands `_check_role_label_escalation()` to check case-insensitive `{"system-admin", "server_admin", "server-admin"}` and `SERVER_ADMIN`, inspect `DEFAULT_BUILTIN_ROLE_PERMISSIONS` for `workspace:*` or `*` on `is_system` roles, and check explicit `RbacRolePermission` rows for `workspace:%` or `*`, blocking non-`SERVER_ADMIN` callers with HTTP `403 ROLE_ESCALATION_DENIED`.

4. **Wire Compatibility:**
   - Legitimate custom role creation, cloning, permission assignment, built-in viewer assignment by `WORKSPACE_ADMIN`, and `system-admin` assignment by `SERVER_ADMIN` retain identical DTO shapes and HTTP status codes.

## Verification & Quality Gates
- **Targeted Security Suite (`test_sec_rbac_008.py -q -W error`):** `4 passed in 3.23s`
- **Combined Regression + Security Suite:** `394 passed in 118.95s`
- **Coverage:** `principals.py` **96%**, `rbac.py` **98%**, `granular_permissions.py` **97%**, `test_sec_rbac_008.py` **98%** (combined **97%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3792` files), `mypy` (`1584` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all clean with exit code `0`.
