## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_48_workload_jwt_revocation_and_principal.down.sql` | `L1-L14` | Migration |
| `database/migrations/sql/p6_48_workload_jwt_revocation_and_principal.up.sql` | `L1-L168` | Migration |
| `database/migrations/versions/p6_48_workload_jwt_revocation_and_principal.py` | `L1-L28` | Migration |
| `database/models/oauth.py` | `L367-L376` | Primary Source |
| `database/models/workload_identity.py` | `L110-L121` | Primary Source |
| `database/tests/migrations/test_p6_48_workload_jwt_revocation_and_principal_migration.py` | `L1-L68` | Test |
| `kanban/api/v1/oauth.py` | `L2049-L2079, L2122-L2128, L2146-L2233, L2250-L2256` | Primary Source |
| `kanban/security/mcp_keys.py` | `L908-L921, L925-L974` | Primary Source |
| `kanban/tests/api/test_sec_auth_010.py` | `L1-L679` | Test |

---

# Verification Proof Packet: KAN-825 (SEC-AUTH-010)

- **Ticket:** KAN-825 (`[SEC-AUTH-010][HIGH] Workload Identity JWTs Impersonate Creating Admin and Cannot Be Revoked via Policy, Account, or /oauth/revoke`)
- **Base Commit:** `40e445b4` (`main`)
- **Branch:** `fix/KAN-825-workload-jwt-revoke-status`
- **Target Modules:** `kanban/api/v1/oauth.py`, `kanban/security/mcp_keys.py` (plus linearized forward migration `p6_48_workload_jwt_revocation_and_principal` and ORM parity in `database/models/oauth.py` and `database/models/workload_identity.py`)
- **Regression Suite:** `kanban/tests/api/test_sec_auth_010.py`

## Requirement-to-Proof Mapping

### 1. Dedicated Service Principal Binding Instead of `created_by_id` (`CWE-613`)
- **Database Migration & ORM Parity:**
  - Added migration `p6_48_workload_jwt_revocation_and_principal` ([p6_48_workload_jwt_revocation_and_principal.up.sql](../../database/migrations/sql/p6_48_workload_jwt_revocation_and_principal.up.sql)) adding `workload_identity_policies.service_principal_id` (`REFERENCES principals(id) ON DELETE SET NULL`) and `SECURITY DEFINER` RPC `ensure_workload_service_principal(p_workspace_id, p_policy_id, p_policy_name)` (owned by `kanban_migrator`, `SET search_path = pg_catalog, public`) provisioning/verifying an active `SERVICE_PRINCIPAL` bound to the policy under `FORCE RLS`.
  - Synchronized [workload_identity.py](../../database/models/workload_identity.py#L108-L119).
- **Implementation:**
  - Updated `oauth_token_endpoint` in [oauth.py](../../kanban/api/v1/oauth.py#L2052-L2079) to bind minted workload JWT `sub` strictly to `ensure_workload_service_principal(...)` on live PG (failing closed `400 invalid_grant` if policy or bound service principal is disabled/inactive) and a deterministic `uuid5` `SERVICE_PRINCIPAL` fallback on non-PG unit mocks, never `matched_policy.created_by_id`.
- **Test Proof:**
  - `test_case_1_authorized_workload_exchange_and_oauth_revoke_parity` and `test_case_2a_workload_impersonation_and_revocation_vectors` in [test_sec_auth_010.py](../../kanban/tests/api/test_sec_auth_010.py) verify `sub != admin.id`, `principals.principal_type == 'SERVICE_PRINCIPAL'`, and fail-closed rejection when `sub` is spoofed or the service principal is disabled.

### 2. `/oauth/revoke` Supports Workload JWTs Without `grant_id` and Fails Closed on DB Errors
- **Database Migration & ORM Parity:**
  - Altered `oauth_revoked_jtis.grant_id` to nullable in `p6_48` and added `SECURITY DEFINER` RPC `revoke_workload_jwt_jti(p_workspace_id, p_jti, p_expires_at)` (with matching nullable `grant_id` in [oauth.py](../../database/models/oauth.py#L361-L377)).
- **Implementation:**
  - Extracted `_revoke_access_token_jwt` in [oauth.py](../../kanban/api/v1/oauth.py#L2149-L2230) so token verification/claim parsing errors return RFC 7009 `200 {}` safely, workload JWTs without `grant_id` persist revocation via `revoke_workload_jwt_jti` (or `OAuthRevokedJti(grant_id=None)` in non-PG mode), and DB failures rollback and fail closed (`500 server_error` or propagated `SQLAlchemyError`) instead of returning silent `HTTP 200`.
- **Test Proof:**
  - `test_case_2a_workload_impersonation_and_revocation_vectors` and `test_case_2b_revoke_db_error_fails_closed_and_edge_claims` prove idempotent `POST /oauth/revoke` persistence on workload JWTs without `grant_id` and fail-closed errors on falsy RPC results or `SQLAlchemyError`.

### 3. `introspect_subject_token` Enforces Policy Enabled & Principal Active Status Under `FORCE RLS`
- **Implementation:**
  - Updated the workload branch of `introspect_subject_token` in [mcp_keys.py](../../kanban/security/mcp_keys.py#L940-L977) to validate `policy_id`, check `jti_revoked` via `check_oauth_token_status`, call `check_workload_policy_status(:ws_id, :pol_id, :p_id)` when `policy_id` is present (verifying `wp.is_enabled = TRUE`, `wp.service_principal_id = p_id`, and `principals.status = 'ACTIVE'`), and check `principal_active` on live PG when `policy_id` is omitted while staying compatible with 1-column `AsyncMock` legacy mocks.
- **Test Proof:**
  - `test_case_2a`, `test_case_3_mode_compatibility_and_legacy_mock_parity`, and `test_case_4_rls_kanban_app_isolation_and_concurrency` prove immediate invalidation upon policy disable/delete or principal disablement, 1-column `AsyncMock` compatibility, and `kanban_app` `FORCE RLS` tenant isolation.

## Verification Artifacts
- [unit-test-results.txt](unit-test-results.txt): Unedited pytest output (`-q -W error`, 0 warnings) across `test_sec_auth_010.py`, `test_p6_48_workload_jwt_revocation_and_principal_migration.py`, and OAuth/MCP security suites, plus branch+statement coverage (`database/models/oauth.py` `100%`, `database/models/workload_identity.py` `100%`, `kanban/api/v1/oauth.py` `95%`, `kanban/security/mcp_keys.py` `97%`, `test_sec_auth_010.py` `99%`).
- [build-check.txt](build-check.txt): All 6 static gates exit `0` (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`).
- [contract-sample.json](contract-sample.json): Canonical request/response/error contract summary.
- [api-specialist-review.md](api-specialist-review.md) and [ui-specialist-review.md](ui-specialist-review.md): Dual Specialist Gate approvals (`APPROVED`).
- [git-diff.patch](git-diff.patch): Complete unified diff of all code, linearized `p6_48` migration, model, and test changes.
- [changed-files-manifest.txt](changed-files-manifest.txt): `sha256sum` integrity manifest verified with `sha256sum -c`.
