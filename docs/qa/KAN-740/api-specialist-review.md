# API Specialist Review - KAN-740

- **Ticket:** `KAN-740` - `[SEC-RBAC-007][HIGH] Foreign role_id Escalation Bypass in Batch Role-Labels and System Role Tampering by WORKSPACE_ADMIN`
- **Commit:** `585fa622` (merged on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `585fa622` cleanly closes `SEC-RBAC-007` (`CWE-863`) across `kanban/api/v1/admin/principals.py` and `kanban/api/v1/admin/rbac.py`. Cross-tenant `role_id` injection in batch role-label replacement, missing `principal_id` workspace ownership checks, non-`SERVER_ADMIN` tampering with built-in system roles (`is_system` / `system-admin`), and cross-workspace `clone_from_role_id` cloning are all deterministically blocked fail-closed without altering authorized wire contracts.

## Technical Audit

### 1. Workspace Ownership & Strict `role_id` Resolution in Principal Role-Labels
- **File:** `kanban/api/v1/admin/principals.py` (`BatchSetRoleLabelsRequest`, `_require_principal_in_workspace`, `assign_principal_role_label_endpoint`, `batch_set_principal_role_labels_endpoint`, `remove_principal_role_label_endpoint`)
- **Verified Implementation:**
  - Caps `BatchSetRoleLabelsRequest.role_ids` to `max_length=100`.
  - `_require_principal_in_workspace` verifies `Principal` exists and belongs to `caller.workspace_id` (`404 NOT_FOUND` otherwise) across assign, batch-set, and remove role-label endpoints.
  - `batch_set_principal_role_labels_endpoint` resolves every requested `role_id` in `new_role_ids` against `RbacRoleModel.workspace_id == caller.workspace_id` and rejects any missing or foreign `role_id` with `404 NOT_FOUND` (`len(resolved_target_ids) != len(new_role_ids)`) BEFORE escalation checks or any `PrincipalRoleLabel` insert.

### 2. System Role Protection & Tenant-Scoped Cloning / Permission Mutations
- **File:** `kanban/api/v1/admin/rbac.py` (`SetRolePermissionsRequest`, `BatchUpdatePermissionsRequest`, `_is_protected_system_role`, `list_roles_endpoint`, `create_role_endpoint`, `update_role_endpoint`, `set_role_permissions_endpoint`, `batch_update_role_permissions_endpoint`)
- **Verified Implementation:**
  - Caps `SetRolePermissionsRequest.permissions` (`max_length=200`) and `BatchUpdatePermissionsRequest.role_ids` (`max_length=100`).
  - `_is_protected_system_role(role)` checks `bool(role.is_system or role.slug == "system-admin" or role.system_role == "SERVER_ADMIN")` and blocks non-`SERVER_ADMIN` mutations across `update_role_endpoint` (`403 WORKSPACE_PERMISSION_LOCKED`), `set_role_permissions_endpoint` (`403 SYSTEM_ROLE_PROTECTED`), and `batch_update_role_permissions_endpoint` (`403 SYSTEM_ROLE_PROTECTED`).
  - `batch_update_role_permissions_endpoint` requires every requested `role_id` to exist in `caller.workspace_id` (`len(roles) != len(requested_role_ids)` -> `404 NOT_FOUND`) before mutating any row.
  - `create_role_endpoint` validates `body.clone_from_role_id` belongs to `caller.workspace_id` (`404 NOT_FOUND` on foreign/missing source roles), filters cloned `RbacRolePermission` rows by `workspace_id == caller.workspace_id`, and strips `workspace:*` permissions for non-`SERVER_ADMIN` callers.
  - Adds explicit `RbacRolePermission.workspace_id == caller.workspace_id` predicates across list, set, and batch-update permission queries for defense in depth.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-740/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_rbac_007.py` (`-q -W error`): **4 passed in 3.21s**.
  - Combined regression & security suite: **368 passed in 90.99s**.
- **Code Coverage (`docs/qa/KAN-740/unit-test-results.txt`):**
  - `kanban/api/v1/admin/principals.py`: `202` stmts (`4` miss), `48` branches (`6` partial) -> **96%**.
  - `kanban/api/v1/admin/rbac.py`: `216` stmts (`1` miss), `72` branches (`6` partial) -> **98%**.
  - `kanban/tests/api/test_sec_rbac_007.py`: `195` stmts (`0` miss), `6` branches (`2` partial) -> **99%**.
  - Combined total: `613` stmts, `126` branches -> **97%**.
- **Static & Quality Gates (`docs/qa/KAN-740/build-check.txt`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3790 files already formatted`
  - `mypy`: `Success: no issues found in 1583 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1394 files, 5668 dependencies`)
  - `check_no_dashes --all`: passed.

## Final Verdict

**APPROVED** - Commit `585fa622` cleanly closes `SEC-RBAC-007` (`KAN-740`) with strict workspace scoping, protected system-role guards, `96%-98%` coverage, and clean static gates.
