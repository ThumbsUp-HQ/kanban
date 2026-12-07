# API Specialist Review - KAN-731

- **Ticket:** `KAN-731` - `[SEC-DOMAIN-002][CRITICAL] AAL2 Bypass and Workspace Enumeration Oracle on Workspace Settings and Custom-RBAC Admin Endpoints`
- **Commit:** `cf1a786b` (merged on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `cf1a786b` closes both `SEC-DOMAIN-002` (`CWE-863`) vulnerabilities in `kanban/api/v1/workspaces.py`: mandatory AAL2 enforcement is now applied to `GET` and `PATCH /workspaces/{workspace_ref}/settings` and unconditionally to custom-RBAC principals holding `workspace:edit_settings` or `workspace:manage_members`, while cross-tenant workspace slug/UUID resolution is wrapped in `timing_floor(floor_ms=25.0)` returning uniform `404 WORKSPACE_NOT_FOUND` for missing or unauthorized workspaces.

## Technical Audit

### 1. Unconditional Custom-RBAC & Target-Bound Admin AAL2 Enforcement
- **File:** `kanban/api/v1/workspaces.py` (`_require_custom_rbac_aal2`, `_require_workspace_admin_aal2`)
- **Verified Implementation:**
  - `_require_workspace_admin_aal2` now accepts `workspace_id: uuid.UUID`, binds the built-in `WORKSPACE_ADMIN` check strictly to `target_id == caller.workspace_id` (unless `SERVER_ADMIN`), invokes `require_admin_aal2(request, caller)` for built-in admins, and evaluates `evaluate_granular_permissions(session, caller, target_id)` to enforce `_require_custom_rbac_aal2` whenever the caller holds `workspace:edit_settings` or `workspace:manage_members`.
  - `_require_custom_rbac_aal2` enforces MFA factor enrollment via `kb_auth.mfa_status(:p_id)` (`403 MFA_ENROLLMENT_REQUIRED`) for interactive sessions, requires `boundary.surface == "admin"` + `has_aal2_provenance` (`403 AAL2_REQUIRED`) for MCP/boundary credentials, and enforces fresh AAL2 via `require_aal2(max_age_seconds=ADMIN_AAL2_MAX_AGE_SECONDS)(request, caller)`.

### 2. Settings AAL2 & Anti-Enumeration Resolution
- **File:** `kanban/api/v1/workspaces.py` (`_resolve_authorized_settings_ws_id`, `get_workspace_settings_by_ref`, `update_workspace_settings_by_ref`)
- **Verified Implementation:**
  - `_resolve_authorized_settings_ws_id` executes inside `timing_floor(floor_ms=25.0)` and returns uniform `404 WORKSPACE_NOT_FOUND` whenever `ws_id` is absent OR `(not is_server_admin and ws_id != caller.workspace_id)`, completely eliminating the `404` vs `403` cross-tenant workspace enumeration oracle.
  - `GET /{workspace_ref}/settings` resolves authorized `ws_id` and enforces `await require_admin_aal2(request, caller)`.
  - `PATCH /{workspace_ref}/settings` declares `dependencies=[Depends(require_admin_aal2)]` at the route decorator level and resolves authorized `ws_id` via `_resolve_authorized_settings_ws_id`.

### 3. Wire Contract & Compatibility Verification
- `WorkspaceSettingsResponse`, `UpdateWorkspaceRequest`, and role-binding DTOs remain unchanged for authorized AAL2 built-in and custom-RBAC admins.
- `kanban/tests/api/test_feature_toggles_kan602.py` updated minimally to enroll TOTP on its test admin fixture so existing feature-toggle coverage passes under the tightened AAL2 invariant.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-731/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_domain_002.py`: **5 passed in 10.64s**.
  - Workspace & RBAC regression suites (`-q -W error`): **61 passed in 78.29s**.
- **Code Coverage (`docs/qa/KAN-731/unit-test-results.txt`):**
  - `kanban/api/v1/workspaces.py`: `454` stmts (`12` miss), `148` branches (`14` partial) -> **96%** (exceeds `>=95%` mandate).
  - `kanban/tests/api/test_sec_domain_002.py`: `188` stmts (`0` miss), `10` branches (`2` partial) -> **99%**.
  - Combined total: `642` stmts, `158` branches -> **96%**.
- **Static & Quality Gates (`docs/qa/KAN-731/build-check.txt`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3790 files already formatted`
  - `mypy`: `Success: no issues found in 1583 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1394 files, 5670 dependencies`)
  - `check_no_dashes --all`: passed.

## Final Verdict

**APPROVED** - Commit `cf1a786b` cleanly closes `SEC-DOMAIN-002` (`KAN-731`) across workspace settings and custom-RBAC admin endpoints with uniform anti-enumeration 404s, `96%` coverage, and clean static gates.
