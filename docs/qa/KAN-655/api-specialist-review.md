# API Specialist Review - KAN-655 (SEC-AUTH-001)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-655` (`SEC-AUTH-001` - Workload Identity Admin Authorization, LDAP Test Guard, Non-Blank String Validation, and Non-Nullable PATCH Enforcement)
- **Files Audited:**
  - `kanban/api/v1/admin/workload_identities.py`
  - `kanban/auth/mfa/policy.py`
  - `kanban/api/v1/auth_ldap.py` (re-exporting `kanban/auth/ldap/router.py`)
  - `kanban/tests/api/test_sec_auth_001.py`
- **Verdict:** **APPROVED**

## Scope & Contract Verification

1. **Non-Blank `.strip()` String Validation (`kanban/api/v1/admin/workload_identities.py`):**
   - `_validate_non_blank_str(v, field_label)` strips surrounding whitespace and rejects blank/whitespace-only values across `name` (`"Policy name"`) and `client_id` (`"Client ID"`), and `_validate_glob_pattern(v)` delegates to `_validate_non_blank_str(v, "Subject pattern")` before compiling `fnmatch.translate(v_strip)`.
   - Enforced symmetrically on both `WorkloadPolicyCreateRequest` (`POST /api/v1/admin/workload-identities`) and `WorkloadPolicyUpdateRequest` (`PATCH /api/v1/admin/workload-identities/{policy_id}`), returning deterministic HTTP `422` on whitespace-only inputs without persisting padded or empty values.

2. **Explicit `null` Rejection on Non-Nullable `PATCH` Fields (`kanban/api/v1/admin/workload_identities.py`):**
   - `WorkloadPolicyUpdateRequest.reject_explicit_null_on_non_nullable_fields` (`@model_validator(mode="after")`) inspects `self.model_fields_set` against `_NON_NULLABLE_POLICY_FIELDS` (`name`, `issuer`, `client_id`, `subject_pattern`, `required_claims_json`, `surface`, `scopes`, `capability_mask`, `max_ttl_seconds`, `is_enabled`) and raises `ValueError` (HTTP `422`) whenever a client sends explicit JSON `null` on a non-nullable database column, eliminating PostgreSQL `NOT NULL` `IntegrityError` `500`s.
   - Nullable columns (`description`, `allowed_project_ids`, `allowed_cidrs`) remain explicitly clearable to `null` via `PATCH`, preserving expected REST semantics.

3. **RBAC, AAL2, and Scope Boundary Integrity (`kanban/auth/mfa/policy.py`, `kanban/api/v1/admin/workload_identities.py`, `kanban/api/v1/auth_ldap.py` / `kanban/auth/ldap/router.py`):**
   - `/api/v1/admin/workload-identities` enforces `Depends(require_admin_aal2)` and `Depends(require_workspace_or_server_admin_aal2)` at router level, blocking `PROJECT_ADMIN` (`403 INSUFFICIENT_CAPABILITY`) and enforcing workspace isolation (`_resolve_effective_workspace_id`, `_caller_is_server_admin`, and `X-KB-Scope-Workspace` via `resolve_scoped_workspace_id`).
   - `_validate_policy_scopes` enforces allowed surfaces (`agent`, `docs`), count (`<= 16`), length (`<= 64`), and `SURFACE_ALLOWED_SCOPES` membership on both `POST` and `PATCH` (including surface-only updates validated against existing `policy.scopes`).
   - `POST /api/v1/admin/auth-cards/{card_id}/ldap-test` enforces `Depends(require_server_admin_aal2)` (transitively depending on `require_admin_aal2` for `assert_admin_routes_protected` parity), failing closed with `403 INSUFFICIENT_CAPABILITY` for `PROJECT_ADMIN` and `WORKSPACE_ADMIN` prior to card lookup or LDAP network I/O (zero card-existence oracle).

4. **Test Coverage (`kanban/tests/api/test_sec_auth_001.py`):**
   - Comprehensive 4-category security and boundary suite covers authorized CRUD/LDAP happy paths, `PROJECT_ADMIN` / `WORKSPACE_ADMIN` / cross-workspace / cross-surface exploit closure, headless MCP credential boundary parity, whitespace-only rejection on `POST` and `PATCH` (`name`, `client_id`, `subject_pattern`), explicit `null` `422` rejection across all 10 non-nullable columns on `PATCH`, and explicit `null` `200` clearing on all 3 nullable columns.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-655/api-specialist-review.md`.
