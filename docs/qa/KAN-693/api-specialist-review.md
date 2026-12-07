# API Specialist Review - KAN-693 (`SEC-RBAC-003`)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-693` - `[SEC-RBAC-003][CRITICAL] evaluate_granular_permissions Short-Circuits SERVER_ADMIN Before OBO, Scopes, and CredentialBoundary`
- **Commit Audited:** `928f3803` (merged on `main`)
- **Files Audited:**
  - `kanban/security/granular_permissions.py`
  - `kanban/tests/api/test_sec_rbac_003.py`
  - `docs/qa/KAN-693/git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `contract-sample.json`
- **Verdict:** **APPROVED**

## 1. Authorization & Narrowing Invariants (`CWE-863` Closure)
- **Pre-Evaluation Active, Ephemeral, & Boundary Gate (`kanban/security/granular_permissions.py:L443-L520`):**
  - `evaluate_granular_permissions` now invokes `_passes_ephemeral_and_boundary_scope` (`L517-L520`) strictly before any `SERVER_ADMIN` role evaluation, returning `set()` fail-closed whenever:
    - Human principal or optional delegated OBO `agent_principal_id` is not `ACTIVE` (`_passes_active_principals`, `L443-L452`).
    - `ephemeral_project_id` is present and does not match `project_id` or the target object's project via `_check_ephemeral_confinement` (`_passes_ephemeral_scope`, `L455-L466`).
    - `credential_boundary` is present and rejects `workspace_id`, `project_id`, or `object_id` via `_check_boundary_project_allowlist` (`_passes_boundary_scope`, `L469-L485`).
- **Removal of `SERVER_ADMIN` Early Return (`L522-L556`):**
  - `SERVER_ADMIN` initializes `perms = set(ALL_PERMISSIONS)` (`L532-L533`) instead of returning immediately, ensuring all downstream narrowing stages execute uniformly:
    - OBO agent intersection (`L540-L544`): `perms = perms & agent_perms` constrains `SERVER_ADMIN` delegations to the agent's effective permissions.
    - Unconditional token-scope filtering (`L547`): `_filter_permissions_by_token_scope(perms, caller.token_scopes)` enforces read-only, comment, share, write, and `admin:write` scopes.
    - Unconditional credential-boundary bitmask filtering (`L548`): `_filter_permissions_by_boundary` (`L393-L440`) also maps `ISSUE_CREATE`, `ISSUE_MOVE_RANK`, and `ISSUE_COPY` to `Capability.EDIT` (`L410-L421`) so `EDIT`-masked boundaries cannot leak issue mutation permissions.
    - Project-tier stripping (`L550-L554`): removes `WORKSPACE_PERMISSIONS` whenever `ephemeral_project_id is not None` or `credential_boundary.scope_tier == "project"`.

## 2. API Contract & Non-Regression
- **Unrestricted `SERVER_ADMIN` Preserved:** Active `SERVER_ADMIN` callers with unrestricted scopes (`("session",)`, `("admin:destructive",)`, `()`) and no OBO/project boundary retain all 30 permissions (`ALL_PERMISSIONS`) and HTTP `200` behavior on `PATCH /api/v1/workspaces/{id}`.
- **Canonical Error Surfaces:** `require_permissions` (`L559-L595`) preserves anti-enumeration `404` and RFC 7807 `403` (`INSUFFICIENT_PERMISSION` / `INSUFFICIENT_CAPABILITY`) with `missing_permissions` payload unchanged.

## 3. Verification Evidence
- **Unit, Granular RBAC API & Security Regression Suite (`docs/qa/KAN-693/unit-test-results.txt`):**
  - `351 passed in 62.77s` across `kanban/tests/api/test_sec_rbac_003.py` (8 tests including HTTP `PATCH /api/v1/workspaces/{id}` enforcement), `kanban/tests/api/test_granular_rbac_api.py`, and `kanban/tests/security/`.
  - **Coverage:** `kanban/security/granular_permissions.py`: `207` stmts (`3` miss), `110` branches (`5` partial) -> `97%`.
- **Static & Policy Gates (`docs/qa/KAN-693/build-check.txt`):**
  - `uv run ruff check .`: `All checks passed!`
  - `uv run ruff format --check .`: `3587 files already formatted`
  - `uv run mypy`: `Success: no issues found in 1537 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`1348 files, 5365 dependencies`)
  - `uv run python -m scripts.check_no_dashes --all`: passed.
- **Diff Hygiene (`docs/qa/KAN-693/git-diff.patch`):** Clean 843-line unified diff scoped strictly to `KAN-693`.

## Final Verdict
**APPROVED** - Commit `928f3803` closes `SEC-RBAC-003` (`CWE-863`) fail-closed by eliminating the `SERVER_ADMIN` short-circuit in `evaluate_granular_permissions` and enforcing active status, OBO intersection, token scopes, ephemeral confinement, and `CredentialBoundary` narrowing with `97%` coverage and zero wire contract regressions.
