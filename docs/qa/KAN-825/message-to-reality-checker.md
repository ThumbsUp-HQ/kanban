# Verification Proof Packet: KAN-825 (SEC-AUTH-010)

- **Ticket:** KAN-825 (`[SEC-AUTH-010][HIGH] Workload Identity JWTs Impersonate Creating Admin and Cannot Be Revoked via Policy, Account, or /oauth/revoke`)
- **Base Commit:** `40e445b4` (`main`)
- **Branch:** `fix/KAN-825-workload-jwt-revoke-status`
- **Target Modules:** `kanban/api/v1/oauth.py`, `kanban/security/mcp_keys.py` (plus forward migration `p6_47_workload_jwt_revocation_and_principal` and ORM parity in `database/models/oauth.py` and `database/models/workload_identity.py`)
- **Regression Suite:** `kanban/tests/api/test_sec_auth_010.py`

## Requirement-to-Proof Mapping

### 1. Dedicated Service Principal Binding Instead of `created_by_id` (`CWE-613`)
- **Database Migration & ORM Parity:**
  - Added migration `p6_47_workload_jwt_revocation_and_principal` ([p6_47_workload_jwt_revocation_and_principal.up.sql](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/database/migrations/sql/p6_47_workload_jwt_revocation_and_principal.up.sql)) adding `workload_identity_policies.service_principal_id` (`REFERENCES principals(id) ON DELETE SET NULL`) and `SECURITY DEFINER` RPC `ensure_workload_service_principal(p_workspace_id, p_policy_id, p_policy_name)` (owned by `kanban_migrator`, `SET search_path = pg_catalog, public`) provisioning/verifying an active `SERVICE_PRINCIPAL` bound to the policy under `FORCE RLS`.
  - Synchronized [workload_identity.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/database/models/workload_identity.py#L108-L119).
- **Implementation:**
  - Updated `oauth_token_endpoint` in [oauth.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/kanban/api/v1/oauth.py#L2052-L2079) to bind minted workload JWT `sub` strictly to `ensure_workload_service_principal(...)` on live PG (failing closed `400 invalid_grant` if policy or bound service principal is disabled/inactive) and a deterministic `uuid5` `SERVICE_PRINCIPAL` fallback on non-PG unit mocks, never `matched_policy.created_by_id`.
- **Test Proof:**
  - `test_case_1_authorized_workload_exchange_and_oauth_revoke_parity` and `test_case_2a_workload_impersonation_and_revocation_vectors` in [test_sec_auth_010.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/kanban/tests/api/test_sec_auth_010.py) verify `sub != admin.id`, `principals.principal_type == 'SERVICE_PRINCIPAL'`, and fail-closed rejection when `sub` is spoofed or the service principal is disabled.

### 2. `/oauth/revoke` Supports Workload JWTs Without `grant_id` and Fails Closed on DB Errors
- **Database Migration & ORM Parity:**
  - Altered `oauth_revoked_jtis.grant_id` to nullable in `p6_47` and added `SECURITY DEFINER` RPC `revoke_workload_jwt_jti(p_workspace_id, p_jti, p_expires_at)` (with matching nullable `grant_id` in [oauth.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/database/models/oauth.py#L367-L377)).
- **Implementation:**
  - Extracted `_revoke_access_token_jwt` in [oauth.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/kanban/api/v1/oauth.py#L2149-L2253) so token verification/claim parsing errors return RFC 7009 `200 {}` safely, workload JWTs without `grant_id` persist revocation via `revoke_workload_jwt_jti` (or `OAuthRevokedJti(grant_id=None)` in non-PG mode), and DB failures rollback and fail closed (`500 server_error` or propagated `SQLAlchemyError`) instead of returning silent `HTTP 200`.
- **Test Proof:**
  - `test_case_2a_workload_impersonation_and_revocation_vectors` and `test_case_2b_revoke_db_error_fails_closed_and_edge_claims` prove idempotent `POST /oauth/revoke` persistence on workload JWTs without `grant_id` and fail-closed errors on falsy RPC results or `SQLAlchemyError`.

### 3. `introspect_subject_token` Enforces Policy Enabled & Principal Active Status Under `FORCE RLS`
- **Implementation:**
  - Updated the workload branch of `introspect_subject_token` in [mcp_keys.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/kanban/security/mcp_keys.py#L905-L970) to validate `policy_id`, check `jti_revoked` via `check_oauth_token_status`, call `check_workload_policy_status(:ws_id, :pol_id, :p_id)` when `policy_id` is present (verifying `wp.is_enabled = TRUE`, `wp.service_principal_id = p_id`, and `principals.status = 'ACTIVE'`), and check `principal_active` on live PG when `policy_id` is omitted while staying compatible with 1-column `AsyncMock` legacy mocks.
- **Test Proof:**
  - `test_case_2a`, `test_case_3_mode_compatibility_and_legacy_mock_parity`, and `test_case_4_rls_kanban_app_isolation_and_concurrency` prove immediate invalidation upon policy disable/delete or principal disablement, 1-column `AsyncMock` compatibility, and `kanban_app` `FORCE RLS` tenant isolation.

## Verification Artifacts
- [unit-test-results.txt](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/docs/qa/KAN-825/unit-test-results.txt): `174 passed in 152.79s` (`-q -W error`, 0 warnings) across `test_sec_auth_010.py` (`99%`), `test_sec_auth_001..006/011..013`, `test_admin_mcp_keys_api.py`, `test_unified_mcp_keys_api.py`, `kanban/tests/oauth/`, `test_workload_oidc_exchange.py`, `kanban/tests/security/{test_mcp_keys,test_mcp_scopable_keys,test_ephemeral_mcp_tokens}.py`, `test_p6_47_workload_jwt_revocation_and_principal_migration.py`, `test_p1_17_models.py`, and `test_p1_14_rls_catalog.py`; branch+stmt coverage: `database/models/oauth.py` `100%`, `database/models/workload_identity.py` `100%`, `kanban/api/v1/oauth.py` `95%`, `kanban/security/mcp_keys.py` `97%`, `test_sec_auth_010.py` `99%`, `96%` combined total. Note: `kanban/tests/auth/` (529 passed, with pre-existing `test_workspace_switch_session_persistence.py` failure from `40e445b4` prior to `b702338f`) and `test_storage_and_url_contracts.py` (10 passed statically; container `pg_dump` shim targets first PG container on host).
- [build-check.txt](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/docs/qa/KAN-825/build-check.txt): All 6 static gates exit `0` (`ruff check .`, `ruff format --check .` 4050 files, `mypy` 1663 files, `lint-imports` 1474 files / 2 kept / 0 broken, `check_no_dashes --all`, `check-migrations --static-only` 114 migrations single head `p6_47_workload_jwt_revocation_and_principal`).
- [contract-sample.json](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/docs/qa/KAN-825/contract-sample.json): Canonical request/response/error contract summary.
- [git-diff.patch](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/docs/qa/KAN-825/git-diff.patch): Complete unified diff of all code, migration, model, and test changes against `40e445b4`.
- [changed-files-manifest.txt](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-rbac-b551a9f1/docs/qa/KAN-825/changed-files-manifest.txt): `sha256sum` integrity manifest verified with `sha256sum -c`.

Note: `api-specialist-review.md` and `ui-specialist-review.md` require coordinator-level `invoke_subagent` (not available to worker agents).
