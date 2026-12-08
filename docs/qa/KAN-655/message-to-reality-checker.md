# Reality Checker Orientation - KAN-655 (SEC-AUTH-001)

## Defect Closed
- **Ticket:** `KAN-655` (`[SEC-AUTH-001][CRITICAL] PROJECT_ADMIN Authorization Bypass on Workload Identity Admin Routes and LDAP Test Endpoint`)
- **CWE / Category:** `CWE-863` / `A01:2021-Broken Access Control`
- **Base Commit:** `242856a7`

## Additive Hardening Summary
1. **Role-Scoped AAL2 Dependencies (`kanban/auth/mfa/policy.py`):**
   - Preserved `require_admin_aal2` unchanged for existing project-admin routes (such as `public_shares`, `workflow_hooks`, `custom_field_approvals`, `admin/mcp_keys`, `admin/destructive`, `admin/ai_providers`).
   - Added `_resolve_admin_target_workspace`, `_require_admin_roles_aal2`, `require_workspace_or_server_admin_aal2`, and `require_server_admin_aal2` (all depending on `require_admin_aal2`, so `assert_admin_routes_protected(app)` passes with `[]`).
   - Enforces `SELECT app_principal_has_role(NULL, CAST(:roles AS text[]))` inside an RLS session bound to the target workspace (`X-KB-Scope-Workspace` or `principal.workspace_id`) and validates `CredentialBoundary.allows_workspace(...)`.
2. **Workload Identity Admin Routes (`kanban/api/v1/admin/workload_identities.py`):**
   - Upgraded router and `Caller` dependencies from `require_admin_aal2` to `[Depends(require_admin_aal2), Depends(require_workspace_or_server_admin_aal2)]`, blocking `PROJECT_ADMIN` with `403 INSUFFICIENT_CAPABILITY` across `GET`, `POST`, `GET /{id}`, `PATCH /{id}`, and `DELETE /{id}`.
   - Enforced `description: str | None = Field(default=None, max_length=2000)` bounds on `WorkloadPolicyCreateRequest` and `WorkloadPolicyUpdateRequest`.
   - Enforced target workspace isolation on `list_workload_policies`: when `workspace_id is not None and workspace_id != effective_ws`, first checks `caller.credential_boundary.allows_workspace(workspace_id)` (raising `403 CREDENTIAL_SCOPE_VIOLATION` if disallowed), then checks `_caller_is_server_admin(session)` (raising `403 INSUFFICIENT_CAPABILITY` if not `SERVER_ADMIN`), and executes `SELECT set_config('app.workspace_id', :ws, true)` so PostgreSQL tenant RLS on `workload_identity_policies` returns the target workspace's rows.
   - Enforced `effective_ws` filtering on `get_workload_policy`, `update_workload_policy`, and `delete_workload_policy`.
   - Added `_validate_policy_scopes(surface, scopes)` enforcing `SURFACE_ALLOWED_SCOPES[surface]` on both `POST` and `PATCH` (catching cross-surface `surface` + `scopes` mismatches, `admin:*` scopes, wildcards, and oversized lists/strings with deterministic `422 INVALID_SCOPE`), while preserving `scopes=[]` compatibility for the `McpUnifiedStudio.tsx` UI.
   - Added bounded validation on `issuer`, `allowed_cidrs`, `allowed_project_ids`, and `required_claims_json`.
3. **LDAP Test Connection Endpoint (`kanban/auth/ldap/router.py`):**
   - Upgraded `POST /api/v1/admin/auth-cards/{card_id}/ldap-test` (`ldap_test_connection`) dependency from `require_admin_aal2` to `require_server_admin_aal2`, blocking `PROJECT_ADMIN` and `WORKSPACE_ADMIN` with `403 INSUFFICIENT_CAPABILITY` prior to any card lookup or LDAP socket I/O.
   - Switched card retrieval inside `ldap_test_connection` from direct `select(AuthProviderCard)` (which failed with `permission denied for table auth_provider_cards` under the non-superuser `kanban_app` role) to `admin_get(session, card_id)` (`kb_auth.card_admin_get`), enforcing DB-layer `SERVER_ADMIN` + `AAL2` defense-in-depth.

## Requirement-to-Proof Mapping
- `kanban/tests/api/test_sec_auth_001.py`:
  - `test_sec_auth_001_authorized_happy_path_non_regression`: Positive non-regression for `WORKSPACE_ADMIN` + `SERVER_ADMIN` workload-identity CRUD, `SERVER_ADMIN` `ldap-test` against real `kanban_app` RLS + `FakeLdapServer`, and `PROJECT_ADMIN` AAL2 project-admin route continuity.
  - `test_sec_auth_001_exploit_and_bypass_closure`: Negative exploit tests for `PROJECT_ADMIN` on all 5 workload-identity endpoints (`403 INSUFFICIENT_CAPABILITY`), `PROJECT_ADMIN` and `WORKSPACE_ADMIN` on `ldap-test` (`403 INSUFFICIENT_CAPABILITY`), cross-workspace `WORKSPACE_ADMIN` via query/header (`403`), and invalid/admin/cross-surface scopes on `POST`/`PATCH` (`422 INVALID_SCOPE`).
  - `test_sec_auth_001_environment_and_mode_compatibility`: UI `scopes=[]` creation parity, `SERVER_ADMIN` `X-KB-Scope-Workspace` + `?workspace_id` parity verifying returned `ws_b_id` rows (`any(p["id"] == r_srv_ws_b.json()["id"] for p in r_srv_list_b.json())`), headless `SERVER_ADMIN` `CredentialBoundary` enforcement on both `X-KB-Scope-Workspace` and `?workspace_id=<ws_b_id>` returning `403 CREDENTIAL_SCOPE_VIOLATION`, and missing `session_factory` guards.
  - `test_sec_auth_001_resource_and_boundary_limits`: Exact boundary thresholds (64 CIDRs, TTL, capability mask), oversized inputs (`>16` scopes, `>64` char scope, `>2000` char description on create and patch, `>64` CIDRs, `>256` project IDs, `>64` claims keys, invalid CIDRs/issuers) returning deterministic `422`, and `404` anti-enumeration.
- Regression & Coverage (`docs/qa/KAN-655/unit-test-results.txt`):
  - `10 passed in 7.72s` with `-W error` across `kanban/tests/api/test_sec_auth_001.py`, `kanban/tests/api/test_sec_auth_007.py`, and `kanban/tests/security/test_admin_routes_protected.py`.
  - `373 passed in 127.08s` across `kanban/tests/api/test_sec_auth_001.py`, `kanban/tests/api/test_sec_auth_007.py`, `kanban/tests/auth/`, and `kanban/tests/security/test_admin_routes_protected.py` (filtering only the pre-existing `httpx` per-request `cookies=<...>` `DeprecationWarning` in `kanban/tests/auth/test_{csrf,local_login,sessions}.py`).
  - Branch coverage: `workload_identities.py` **99%**, `ldap/router.py` **99%**, `mfa/policy.py` **98%** (Total **99%**).
- Static Gates (`docs/qa/KAN-655/build-or-typecheck.txt` / `docs/qa/KAN-655/build-check.txt`):
  - `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`, `python -m scripts.check_compose_networks`, `python -m scripts.check_docs_taxonomy`, and `python -m database.migrations.cli check-migrations --static-only` all exited with code `0`.
- Diff & Manifest:
  - `docs/qa/KAN-655/git-diff.patch` is generated against `242856a7` across all 4 KAN-655 code/test files (`kanban/api/v1/admin/workload_identities.py`, `kanban/auth/ldap/router.py`, `kanban/auth/mfa/policy.py`, `kanban/tests/api/test_sec_auth_001.py`), and `docs/qa/KAN-655/changed-files-manifest.txt` lists verified SHA-256 checksums.
- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
