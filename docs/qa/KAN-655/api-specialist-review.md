# API Specialist Review - KAN-655 (SEC-AUTH-001)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-655` (`SEC-AUTH-001` - Workload Identity Admin Authorization, Cross-Workspace RLS/Boundary Parity, Input Bounds, and LDAP Test Guard)
- **Files Audited:**
  - `kanban/api/v1/admin/workload_identities.py`
  - `kanban/auth/ldap/router.py`
  - `kanban/auth/mfa/policy.py`
  - `kanban/tests/api/test_sec_auth_001.py`
- **Verdict:** **APPROVED**

## Scope & Contract Verification

1. **Cross-Workspace `?workspace_id=` Boundary, Role, and RLS Rebinding (`kanban/api/v1/admin/workload_identities.py:L361-L400`):**
   - In `list_workload_policies`, whenever `workspace_id is not None and workspace_id != effective_ws`:
     - Enforces `caller.credential_boundary.allows_workspace(workspace_id)` first, failing closed with RFC 7807 `403 CREDENTIAL_SCOPE_VIOLATION` if a bounded headless `SERVER_ADMIN` credential attempts to query an out-of-boundary workspace via `?workspace_id=`.
     - Verifies `await _caller_is_server_admin(session)`, failing closed with RFC 7807 `403 INSUFFICIENT_CAPABILITY` for `WORKSPACE_ADMIN` or lower callers.
     - Rebinds transaction-local `app.workspace_id` via `SELECT set_config('app.workspace_id', :ws, true)` so PostgreSQL `FORCE ROW LEVEL SECURITY` evaluates against `workspace_id` and returns the target workspace's policies accurately.

2. **Input Bounds, Non-Blank `.strip()` Validation, and Non-Nullable `PATCH` Enforcement (`kanban/api/v1/admin/workload_identities.py:L56-L306`):**
   - `description` is bounded to `Field(default=None, max_length=2000)` on both `WorkloadPolicyCreateRequest` and `WorkloadPolicyUpdateRequest`, returning deterministic HTTP `422` on oversized payloads while remaining explicitly clearable to `null` on `PATCH`.
   - `_validate_non_blank_str` and `_validate_glob_pattern` trim and reject whitespace-only `name`, `client_id`, and `subject_pattern` on both `POST` and `PATCH`.
   - `WorkloadPolicyUpdateRequest.reject_explicit_null_on_non_nullable_fields` rejects explicit JSON `null` on all 10 non-nullable columns (`_NON_NULLABLE_POLICY_FIELDS`) with HTTP `422`.
   - `_validate_policy_scopes` enforces allowed surfaces (`agent`, `docs`), count (`<= 16`), length (`<= 64`), and `SURFACE_ALLOWED_SCOPES` membership on both `POST` and `PATCH`.

3. **RBAC / AAL2 & LDAP Guard Integrity (`kanban/auth/mfa/policy.py`, `kanban/auth/ldap/router.py`):**
   - `/api/v1/admin/workload-identities` enforces router-level `Depends(require_admin_aal2)` and `Depends(require_workspace_or_server_admin_aal2)`, blocking `PROJECT_ADMIN` (`403 INSUFFICIENT_CAPABILITY`).
   - `POST /api/v1/admin/auth-cards/{card_id}/ldap-test` enforces `Depends(require_server_admin_aal2)` (transitively depending on `require_admin_aal2`), blocking `PROJECT_ADMIN` and `WORKSPACE_ADMIN` (`403 INSUFFICIENT_CAPABILITY`) prior to card lookup or LDAP network I/O.

4. **Test Coverage (`kanban/tests/api/test_sec_auth_001.py`):**
   - Verifies cross-workspace `SERVER_ADMIN` `?workspace_id=` listing returns actual target-workspace rows (`L561-L566`), bounded headless `SERVER_ADMIN` `?workspace_id=` fails with `403 CREDENTIAL_SCOPE_VIOLATION` (`L596-L602`), `2001`-char `description` fails with `422` on both `POST` (`L643`) and `PATCH` (`L673`), alongside full whitespace, explicit-`null`, RBAC, and LDAP test coverage.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-655/api-specialist-review.md`.
