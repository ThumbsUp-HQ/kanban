# API Specialist Review - KAN-655 (`SEC-AUTH-001`)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-655` - `[SEC-AUTH-001][CRITICAL] PROJECT_ADMIN Authorization Bypass on Workload Identity Admin Routes and LDAP Test Endpoint`
- **Commit Audited:** `b1f12e7a` (merged on `main`)
- **Files Audited:**
  - `kanban/auth/mfa/policy.py`
  - `kanban/api/v1/admin/workload_identities.py`
  - `kanban/auth/ldap/router.py`
  - `kanban/tests/api/test_sec_auth_001.py`
  - `docs/qa/KAN-655/git-diff.patch`
  - `docs/qa/KAN-655/unit-test-results.txt`
  - `docs/qa/KAN-655/build-or-typecheck.txt`
  - `docs/qa/KAN-655/contract-sample.json`
- **Verdict:** **APPROVED**

## 1. Role-Scoped Admin AAL2 Policy (`kanban/auth/mfa/policy.py`)
- **Additive Role Guards Without Regressing `PROJECT_ADMIN`:**
  - `require_admin_aal2` (`L235-L387`) is preserved intact so legitimate `PROJECT_ADMIN` (AAL2) workflows on project-scoped routes remain functional.
  - Two new composable dependencies are exported in `__all__` (`L26-L33`):
    - `require_workspace_or_server_admin_aal2` (`L471-L481`): chains `Depends(require_admin_aal2)` and enforces `SERVER_ADMIN` or `WORKSPACE_ADMIN` in the resolved target workspace.
    - `require_server_admin_aal2` (`L484-L494`): chains `Depends(require_admin_aal2)` and enforces `SERVER_ADMIN`.
  - Because both dependencies declare `Depends(require_admin_aal2)`, FastAPI's dependency graph satisfies `assert_admin_routes_protected` (`L497-L526`) automatically.
- **Workspace Resolution & Credential Boundary Integrity:**
  - `_resolve_admin_target_workspace` (`L390-L429`) resolves `X-KB-Scope-Workspace` (UUID or slug via `resolve_workspace_by_slug_or_id(:ident)`) with safe fallback to `principal.workspace_id`, and rejects out-of-boundary workspaces fail-closed with `403 CREDENTIAL_SCOPE_VIOLATION` (`L419-L428`).
  - `_require_admin_roles_aal2` (`L432-L468`) evaluates `SELECT app_principal_has_role(NULL, CAST(:roles AS text[]))` inside an RLS session scoped to `target_ws_id`, rejecting unauthorized callers with `403 INSUFFICIENT_CAPABILITY` (`L461-L467`).

## 2. Workload Identity Admin Routes (`kanban/api/v1/admin/workload_identities.py`)
- **Router-Level Authorization Closure (`CWE-863`):**
  - Router dependencies (`L34-L41`) enforce both `Depends(require_admin_aal2)` and `Depends(require_workspace_or_server_admin_aal2)`, and `Caller` (`L43`) binds `Depends(require_workspace_or_server_admin_aal2)`. All five endpoints (`GET`, `POST`, `GET /{policy_id}`, `PATCH /{policy_id}`, `DELETE /{policy_id}`) reject `PROJECT_ADMIN` (AAL2) fail-closed with `403 INSUFFICIENT_CAPABILITY`.
- **Cross-Workspace Isolation:**
  - `list_workload_policies` (`L305-L333`) checks `_resolve_effective_workspace_id` (`L133-L142`) and rejects cross-workspace `?workspace_id=` queries from non-`SERVER_ADMIN` callers with `403 INSUFFICIENT_CAPABILITY` (`L312-L322`).
  - `create_workload_policy` (`L342-L370`) binds `workspace_id=effective_ws` (`L349-L351`).
  - `get_workload_policy` (`L378-L392`), `update_workload_policy` (`L400-L433`), and `delete_workload_policy` (`L441-L458`) filter explicitly on `WorkloadIdentityPolicy.workspace_id == effective_ws`, returning `404` for missing or cross-workspace IDs.
- **Scope Validation Against `SURFACE_ALLOWED_SCOPES`:**
  - `_validate_policy_scopes` (`L102-L130`) validates `surface in ("agent", "docs")` (`422 INVALID_SURFACE`), enforces `len(scopes) <= 16` and per-scope length `<= 64`, and verifies every scope against `SURFACE_ALLOWED_SCOPES[surface]` (`422 INVALID_SCOPE`), deduplicating while preserving order and allowing empty `scopes=[]` for UI compatibility (`McpUnifiedStudio`).
  - Enforced on both `POST` (`L348`) and `PATCH` (`L417-L426`), including surface-only updates so incompatible scopes cannot be carried across surfaces.
- **Input Bounds & Wire Compatibility:**
  - Bounded validation helpers (`L28-L32`, `L47-L100`) enforce HTTPS issuer with non-empty host, valid glob patterns, valid IP CIDRs (max `64`), max `256` project IDs, and max `64` required claims keys on both `WorkloadPolicyCreateRequest` (`L151-L200`) and `WorkloadPolicyUpdateRequest` (`L202-L250`).
  - `WorkloadPolicyResponse` (`L252-L274`) and HTTP status codes (`200`, `201`, `204`) are 100% preserved.

## 3. LDAP Test Connection Endpoint (`kanban/auth/ldap/router.py`)
- **`SERVER_ADMIN` Gate & Card-Existence Anti-Enumeration:**
  - `POST /api/v1/admin/auth-cards/{card_id}/ldap-test` (`ldap_test_connection`, `L264-L366`) now requires `Depends(require_server_admin_aal2)` (`L268`), rejecting both `PROJECT_ADMIN` (AAL2) and `WORKSPACE_ADMIN` (AAL2) with `403 INSUFFICIENT_CAPABILITY` before any database card lookup or LDAP network I/O (including for non-existent card UUIDs).
  - Direct `select(AuthProviderCard)` query is replaced with `await admin_get(session, card_id)` (`L285`), preserving `timing_floor(floor_ms=25.0)` (`L283`), `404 CARD_NOT_FOUND` for authorized callers on missing/non-LDAP cards (`L287-L293`), and the exact JSON response schema (`success`, `transport_mode`, `spki_sha256`, `latency_ms` / `error_code`, `message`).

## 4. Verification Evidence
- **Unit & Regression Suite (`docs/qa/KAN-655/unit-test-results.txt`):**
  - Full suite (`kanban/tests/api/test_sec_auth_001.py` + `kanban/tests/auth/`): `379 passed` in `130.77s` (`0` failures; 37 pre-existing `httpx` deprecation warnings in unrelated auth tests).
  - Standalone `kanban/tests/api/test_sec_auth_001.py`: `4 passed in 3.99s` (`EXIT_CODE=0`).
  - **Coverage on Touched Modules (`98%` combined across `593` statements, `164` branches):**
    - `kanban/api/v1/admin/workload_identities.py`: `233` stmts (`4` miss), `34` branches (`0` partial) -> `99%`.
    - `kanban/auth/ldap/router.py`: `165` stmts (`0` miss), `42` branches (`2` partial) -> `99%`.
    - `kanban/auth/mfa/policy.py`: `195` stmts (`1` miss), `88` branches (`5` partial) -> `98%`.
- **Static & Policy Gates (`docs/qa/KAN-655/build-or-typecheck.txt`, `EXIT_CODE=0`):**
  - `uv run ruff check .`: `All checks passed!`
  - `uv run ruff format --check .`: `3580 files already formatted`
  - `uv run mypy`: `Success: no issues found in 1532 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`1343 files, 5345 dependencies`)
  - `uv run python -m scripts.check_no_dashes --all`: passed (`EXIT_CODE=0`).
- **Diff Hygiene (`docs/qa/KAN-655/git-diff.patch`):** Clean 1276-line unified diff scoped strictly to the 3 target source files and `kanban/tests/api/test_sec_auth_001.py`.

## Final Verdict
**APPROVED** - Commit `b1f12e7a` closes `SEC-AUTH-001` (`CWE-863`) fail-closed across workload identity admin routes and the LDAP test endpoint with 98%-99% coverage and zero wire contract regressions.
