# API Specialist Review - KAN-708

- **Ticket:** `KAN-708` - `[SEC-RBAC-005][HIGH] WORKSPACE_ADMIN Can Take Over, Deactivate, or Unbind SERVER_ADMIN Accounts and Escalate via Group Injection`
- **Commit:** Merged on `main` (`2bb29ef2`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

This change closes `SEC-RBAC-005` (`CWE-269`) in `kanban/admin/principal_service.py` by enforcing caller-tier dominance across password resets, principal modifications/deactivations, role unbinding, and group membership injection. A `WORKSPACE_ADMIN` can no longer hijack, deactivate, or unbind a `SERVER_ADMIN` (whether held directly, via group closure, or via role label) or escalate privileges by adding themselves to a group holding `SERVER_ADMIN` or `workspace:*` permissions, while authorized `SERVER_ADMIN` and subordinate `WORKSPACE_ADMIN` workflows remain unchanged.

## Technical Audit

### 1. Transitive `SERVER_ADMIN` & Group Dominance Helpers
- **File:** `kanban/admin/principal_service.py` (`_is_verified_workspace_or_server_admin`, `_principal_group_closure_ids`, `_principal_holds_server_admin`, `_require_server_admin_for_target`, `_require_group_dominance`)
- **Verified Implementation:**
  - `_principal_group_closure_ids` expands `principal_id` with all ancestor groups from `PrincipalGroupClosure`.
  - `_principal_holds_server_admin` checks both `RoleBinding.role == RbacRole.SERVER_ADMIN` and `PrincipalRoleLabel` joined to `RbacRoleModel` (`slug == "system-admin"` or `system_role == "SERVER_ADMIN"`) across the full closure set.
  - `_require_server_admin_for_target` rejects non-`SERVER_ADMIN` callers acting on any `SERVER_ADMIN` target with `403 INSUFFICIENT_CAPABILITY`.
  - `_require_group_dominance` inspects `group_id` and all ancestor groups in closure:
    - Any `SERVER_ADMIN` binding/label or `ALLOW` `workspace:*` permission requires `is_verified_server_admin(session, actor_id)`.
    - Any `WORKSPACE_ADMIN` binding/label requires `_is_verified_workspace_or_server_admin(session, workspace_id, actor_id)`.

### 2. Enforcement Across All Four Principal Mutation Paths
- **File:** `kanban/admin/principal_service.py` (`reset_password`, `update_principal`, `add_group_member`, `unbind_role`)
- **Verified Implementation:**
  - `reset_password` and `update_principal` call `_require_server_admin_for_target` before resetting/minting credentials or modifying/deactivating the principal.
  - `add_group_member` calls `_require_group_dominance` before inserting `PrincipalGroupEdge`.
  - `unbind_role` explicitly blocks non-`SERVER_ADMIN` callers from unbinding `RbacRole.SERVER_ADMIN` AND calls `_require_server_admin_for_target` before modifying any `SERVER_ADMIN` target's role bindings.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-708/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_rbac_005.py` (`-W error -q`): **4 passed in 2.31s**.
  - Combined RBAC & security regression suite: **378 passed in 129.58s**.
- **Code Coverage (`docs/qa/KAN-708/unit-test-results.txt`):**
  - `kanban/admin/principal_service.py`: `484` stmts (`10` miss), `184` branches (`12` partial) -> **96%**.
  - `kanban/tests/api/test_sec_rbac_005.py`: `169` stmts (`0` miss), `10` branches (`2` partial) -> **99%**.
  - Combined total: `653` stmts, `194` branches -> **97%**.
- **Static & Quality Gates (`docs/qa/KAN-708/build-check.txt`):**
  - `ruff check .`, `ruff format --check .` (`3790` files), `mypy` (`1583` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`: all clean.

## Final Verdict

**APPROVED** - `SEC-RBAC-005` (`KAN-708`) is cleanly closed with transitive caller-tier dominance, `96%` coverage, and clean static gates.
