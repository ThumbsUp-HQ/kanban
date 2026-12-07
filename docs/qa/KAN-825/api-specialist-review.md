# API Specialist Review - KAN-825 (SEC-AUTH-010)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-825` (`[SEC-AUTH-010][HIGH] Workload Identity JWTs Impersonate Creating Admin and Cannot Be Revoked via Policy, Account, or /oauth/revoke`)
- **Commit Reviewed:** `ba3a208b` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `database/migrations/sql/p6_48_workload_jwt_revocation_and_principal.up.sql`
- `database/migrations/sql/p6_48_workload_jwt_revocation_and_principal.down.sql`
- `database/models/oauth.py`
- `database/models/workload_identity.py`
- `kanban/api/v1/oauth.py`
- `kanban/security/mcp_keys.py`
- `docs/qa/KAN-825/git-diff.patch`
- `docs/qa/KAN-825/message-to-reality-checker.md`

## Evaluation
1. **Dedicated Least-Privilege `SERVICE_PRINCIPAL` Binding (`p6_48` & `kanban/api/v1/oauth.py`):**
   - Migration `p6_48_workload_jwt_revocation_and_principal` adds `workload_identity_policies.service_principal_id` (`REFERENCES principals(id) ON DELETE SET NULL`, indexed) and `ensure_workload_service_principal(UUID, UUID, TEXT)` (`SECURITY DEFINER`, `OWNER TO kanban_migrator`, `SET search_path = pg_catalog, public`, `REVOKE ALL FROM PUBLIC, app_rls_reader, kanban_relay`, `GRANT EXECUTE TO kanban_app, kanban_migrator`), locking the policy row `FOR UPDATE` and provisioning or verifying an `'ACTIVE'` `SERVICE_PRINCIPAL`.
   - `oauth_token_endpoint()` binds workload JWT `sub` strictly to `ensure_workload_service_principal(...)` on live PG (failing closed with `400 invalid_grant` if the policy or service principal is disabled/inactive) and a deterministic `uuid5` service principal on unit mocks, never `matched_policy.created_by_id`.
2. **Fail-Closed `/oauth/revoke` for Workload JWTs Without `grant_id` (`p6_48` & `kanban/api/v1/oauth.py`):**
   - Alters `oauth_revoked_jtis.grant_id` to nullable (matching `database/models/oauth.py`) and adds `revoke_workload_jwt_jti(UUID, UUID, TIMESTAMPTZ)` (`ON CONFLICT (jti) DO NOTHING`).
   - `_revoke_access_token_jwt()` returns RFC 7009 `200 {}` on invalid/unparseable tokens, persists workload JTI revocations via `revoke_workload_jwt_jti` (or `OAuthRevokedJti(grant_id=None)` on mocks), and rolls back and fails closed (`500 server_error` / propagated DB error) instead of suppressing DB failures silently.
3. **Live Policy & Principal Status Checks on Introspection (`kanban/security/mcp_keys.py`):**
   - `introspect_subject_token()` validates `policy_id`, checks `jti_revoked` via `check_oauth_token_status`, and calls `check_workload_policy_status(:ws_id, :pol_id, :p_id)` (`SECURITY DEFINER`) to verify `wp.is_enabled = TRUE`, `wp.service_principal_id = p_id`, and `principals.status = 'ACTIVE'` (falling back to `principal_active` on live PG when `policy_id` is omitted while preserving 1-column mock parity).
4. **Verification & Quality Gates:**
   - Linearized cleanly onto `p6_48_workload_jwt_revocation_and_principal` at `ba3a208b`; `174 passed in 152.79s` (`-q -W error`, 0 warnings); coverage: `database/models/oauth.py` 100%, `database/models/workload_identity.py` 100%, `kanban/api/v1/oauth.py` 95%, `kanban/security/mcp_keys.py` 97%, `test_sec_auth_010.py` 99% (combined 96%); all 6 static gates clean.
