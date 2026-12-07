# API Specialist Review - KAN-707 (`[SEC-RBAC-004][HIGH]`)

- **Ticket:** `KAN-707` - `WORKSPACE_ADMIN` Can Escalate to `SERVER_ADMIN` via Principal Provisioning
- **Commit Reviewed:** `18a8a8b7` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `18a8a8b7` closes the `CWE-269` `WORKSPACE_ADMIN -> SERVER_ADMIN` privilege escalation in `kanban/admin/principal_service.py` and `kanban/api/v1/admin/principals.py` while preserving legitimate workspace-tier provisioning for `WORKSPACE_ADMIN` and `SERVER_ADMIN` provisioning for verified `SERVER_ADMIN` callers:

1. **RLS-Safe `SERVER_ADMIN` Verification & Role Allowlist (`kanban/admin/principal_service.py`):**
   - Adds `_WORKSPACE_PROVISION_ROLES = frozenset({"WORKSPACE_ADMIN", "WORKSPACE_MEMBER", "WORKSPACE_GUEST"})`.
   - Adds `is_verified_server_admin(session, actor_id)` checking `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` and falling back to an `ACTIVE` `RoleBinding` query for `actor_id` **only** when `app.principal_id` is unset (preventing spoofed `actor_id` bypasses in RLS-bound sessions).
   - Adds `validate_provision_role(session, actor_id, role)`: normalizes `None`/whitespace to `WORKSPACE_MEMBER`, gates `SERVER_ADMIN` on `is_verified_server_admin` (`403 INSUFFICIENT_CAPABILITY`), and rejects out-of-tier or unknown roles (`PROJECT_ADMIN`, `MEMBER`, `VIEWER`, `SUPERUSER`) with `422 VALIDATION_FAILED`.
2. **Unified `bind_role` Routing & Zero Partial Mutations (`kanban/admin/principal_service.py`):**
   - `provision_user` calls `validate_provision_role` before inserting any `Principal`, `User`, or credential rows and delegates role creation to `bind_role(...)` instead of directly inserting `RoleBinding`.
   - `bind_role` adopts `is_verified_server_admin(session, actor_id)` for consistent RLS-bound enforcement.
3. **Endpoint Boundary & Delegation Guards (`kanban/api/v1/admin/principals.py`):**
   - `provision_principal_endpoint` rejects `role="SERVER_ADMIN"` with `403 INSUFFICIENT_CAPABILITY` for delegated OBO (`agent_principal_id`), ephemeral (`ephemeral_project_id`), and project-scoped (`credential_boundary.scope_tier == "project"`) callers, and validates `body.role` across `USER`, `GROUP`, and `AGENT` requests before dispatch.

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** Canonical RFC 7807 `ProblemException` responses (`403 INSUFFICIENT_CAPABILITY`, `422 VALIDATION_FAILED`); zero partial rows created on failure; existing `201` response DTO shapes unchanged.
- **PostgreSQL `FORCE RLS` Verification:** Confirmed in `test_case_4_rls_force_check_and_rollback_safety` that direct SQL `INSERT INTO role_bindings (... 'SERVER_ADMIN', 'server')` under `SET LOCAL ROLE kanban_app` bound to `WORKSPACE_ADMIN` is blocked by PostgreSQL `FORCE RLS` (`DBAPIError`).
- **Tests & Coverage (`docs/qa/KAN-707/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_rbac_004.py` (`-W error`): **5 passed in 2.10s**.
  - Combined RBAC, principals, auth, and security suite: **374 passed in 73.22s**.
  - Coverage (`TOTAL: 788 stmts, 220 branches -> 96%`): `kanban/admin/principal_service.py` **96%**, `kanban/api/v1/admin/principals.py` **95%**, `kanban/tests/api/test_sec_rbac_004.py` **99%**.
- **Static Gates (`docs/qa/KAN-707/build-check.txt`, all passed):** `ruff check`, `ruff format --check` (`3589 files`), `mypy` (`1538 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `scripts.check_no_dashes --all`.

---

## Final Verdict

**APPROVED** - Commit `18a8a8b7` completely closes `SEC-RBAC-004` with fail-closed role validation, RLS-safe `SERVER_ADMIN` verification, delegation boundary guards, zero partial state mutations, and `95%-96%` coverage across touched modules. Ready for `docs/qa/KAN-707/api-specialist-review.md` and Dual-Gate closure.
