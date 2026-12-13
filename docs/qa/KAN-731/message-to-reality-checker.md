## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/workspaces.py` | `L33-L43, L49-L59, L568-L663, L898-L964, L969-L984` | Primary Source |
| `kanban/tests/api/test_feature_toggles_kan602.py` | `L208-L221` | Test |
| `kanban/tests/api/test_sec_domain_002.py` | `L1-L541` | Test |

---

# Verification Packet: KAN-731 (SEC-DOMAIN-002)

## Scope Summary
Closed `SEC-DOMAIN-002` (`CWE-863`, `A01:2021`) in `kanban/api/v1/workspaces.py` with regression alignment in `kanban/tests/api/test_feature_toggles_kan602.py` and dedicated adversarial/regression tests in `kanban/tests/api/test_sec_domain_002.py`.

## Requirement-to-Proof Mapping

1. **Require AAL2 on `GET` and `PATCH /api/v1/workspaces/{workspace_ref}/settings` without leaking cross-tenant existence or breaking role ordering**
   - Code: `kanban/api/v1/workspaces.py` lines 948-983 (`get_workspace_settings_by_ref` calls `_resolve_authorized_settings_ws_id` then `await require_admin_aal2(request, caller)`; `update_workspace_settings_by_ref` declares `dependencies=[Depends(require_admin_aal2)]` and resolves via `_resolve_authorized_settings_ws_id`).
   - Behavior: Same-workspace `WORKSPACE_MEMBER` on `GET` still receives `403 INSUFFICIENT_CAPABILITY`; AAL1 admins receive `403 MFA_ENROLLMENT_REQUIRED` / `403 AAL2_REQUIRED` (on `GET` after workspace + role validation, and on `PATCH` up front via `Depends(require_admin_aal2)`); cross-tenant probes receive uniform `404 WORKSPACE_NOT_FOUND`.
   - Test proof: `test_sec_domain_002_positive_settings_and_custom_rbac_with_aal2`, `test_sec_domain_002_aal2_bypass_blocked_on_settings_and_custom_rbac`, `test_sec_domain_002_cross_tenant_enumeration_oracle_closed`, and `test_sec_domain_002_credential_boundary_and_project_admin_parity` in `kanban/tests/api/test_sec_domain_002.py`.
   - Regression fix: `kanban/tests/api/test_feature_toggles_kan602.py` lines 210-217 added `totp_factors` enrollment for `padmin` in `test_project_inheritance_autocomplete_and_non_destructive_guards` (matching lines 116-123) so `PATCH /workspaces/{slug}/settings` satisfies `require_admin_aal2`.

2. **Enforce AAL2 unconditionally in `_require_workspace_admin_aal2` for custom-RBAC workspace admin permissions**
   - Code: `kanban/api/v1/workspaces.py` lines 569-659 (`_require_custom_rbac_aal2` and `_require_workspace_admin_aal2`).
   - Behavior: Built-in `SERVER_ADMIN` and active-workspace `WORKSPACE_ADMIN` execute `require_admin_aal2`. Callers without built-in workspace admin role who hold `GranularPermission.WORKSPACE_EDIT_SETTINGS` (`workspace:edit_settings`) or `GranularPermission.WORKSPACE_MANAGE_MEMBERS` (`workspace:manage_members`) are now forced through `_require_custom_rbac_aal2`, which validates `CredentialBoundary(surface="admin", has_aal2_provenance=True)` (or `kb_auth.mfa_status` factor enrollment for cookie sessions) and `require_aal2(max_age_seconds=ADMIN_AAL2_MAX_AGE_SECONDS)`.
   - Test proof: `test_sec_domain_002_positive_settings_and_custom_rbac_with_aal2`, `test_sec_domain_002_aal2_bypass_blocked_on_settings_and_custom_rbac`, and `test_sec_domain_002_credential_boundary_and_project_admin_parity` covering both AAL1 cookie sessions (`MFA_ENROLLMENT_REQUIRED` / `AAL2_REQUIRED`) and MCP/API-key `CredentialBoundary` provenance (`surface != "admin"` or `has_aal2_provenance=False` denied with `403 AAL2_REQUIRED`, verified admin surface allowed, plus `PROJECT_ADMIN` parity on project-scoped role-bindings).

3. **Close cross-tenant workspace enumeration oracle and stabilize probe timing**
   - Code: `kanban/api/v1/workspaces.py` lines 899-946 (`_resolve_authorized_settings_ws_id`).
   - Behavior: Wraps slug/UUID resolution and scope validation in `async with timing_floor(floor_ms=25.0):` and enforces `not ws_id or (not is_server_admin and ws_id != caller.workspace_id)` -> `404 WORKSPACE_NOT_FOUND` (uniform error code, status, and title for nonexistent vs. foreign workspace slugs and UUIDs). `SERVER_ADMIN` retains cross-workspace administrative access.
   - Test proof: `test_sec_domain_002_cross_tenant_enumeration_oracle_closed` and `test_sec_domain_002_timing_floor_and_concurrent_cross_tenant_probe_bounds` (`>= 20ms` timing floor verified and 5 concurrent foreign `PATCH` probes all return `404 WORKSPACE_NOT_FOUND` without mutating Tenant B `workspace_settings`).

## Verification & Coverage Evidence

- `kanban/tests/api/test_sec_domain_002.py` (`pytest -q -W error`): `5 passed in 10.64s`, 0 warnings.
- Workspace & RBAC Regression Suites (`test_workspaces_api.py`, `test_workspace_settings.py`, `test_feature_toggles_kan602.py`, `test_granular_rbac_api.py`, `test_entity_icons.py`, `test_standard_user_rbac_matrix.py`, `test_workspace_switch_isolation.py`, `test_aal2_policy.py` with `-q -W error`): `61 passed in 78.29s`, 0 warnings.
- Combined statement + branch coverage (`coverage report -m`, unedited output in `docs/qa/KAN-731/unit-test-results.txt`):
  - `kanban/api/v1/workspaces.py`: `96%` (454 stmts, 12 miss, 148 branches, 14 partial)
  - `kanban/tests/api/test_sec_domain_002.py`: `99%` (188 stmts, 0 miss, 10 branches, 2 partial)
  - Total across touched files: `96%`
- Static gates (`docs/qa/KAN-731/build-check.txt` and `docs/qa/KAN-731/build-or-typecheck.txt`):
  - `.venv/bin/ruff check .`: All checks passed (exit 0)
  - `.venv/bin/ruff format --check .`: 3790 files already formatted (exit 0)
  - `.venv/bin/mypy`: Success: no issues found in 1583 source files (exit 0)
  - `.venv/bin/lint-imports`: Contracts: 2 kept, 0 broken (exit 0)
  - `.venv/bin/python -m scripts.check_no_dashes --all`: exit 0

## Remaining Coordinator Gate Notes
