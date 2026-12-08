# API Specialist Review - KAN-746 (SEC-DBRLS-003)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Commit Reviewed:** `642dec64` (`main`)
- **Ticket:** `KAN-746` (`SEC-DBRLS-003` - Hardening Unchecked `SECURITY DEFINER` RPCs Owned by `kanban_migrator` & `kb_auth_owner`, plus REST Caller Alignment)
- **Verdict:** **APPROVED**

## Scope & REST/RPC Contract Verification

1. **Remote Runner Enrollment API (`kanban/api/v1/remote_runners.py`):**
   - `enroll_remote_runner_endpoint` (`POST /api/v1/agent-runners/enroll`) replaces direct `consume_runner_enrollment_token` + `register_remote_runner` (revoked from `kanban_app`) with non-destructive `peek_runner_enrollment_token(:token_sha256)` prior to CSR validation/signing followed by atomic single-use `enroll_remote_runner_with_id(...)`.
   - Concurrent token consumption mid-flight (`reg_res.first() is None`) fails closed with RFC 7807 `401 RUNNER_TOKEN_INVALID`. Request/response DTOs (`EnrollRunnerRequest`, `EnrollRunnerResponse`) remain fully backward-compatible.

2. **OAuth Authorization & Workload Token Exchange API (`kanban/api/v1/oauth.py`):**
   - `oauth_authorize` and `oauth_authorize_decision` transaction-locally bind `app.principal_id`, `app.workspace_id`, and `app.aal_level` (`set_config(..., true)`) before `_resolve_target_scope` invokes hardened workspace RPCs (`kb_auth_switch_workspace` / `kb_auth.workspace_*`), satisfying `CALLER_PRINCIPAL_MISMATCH` enforcement without weakening RLS boundaries.
   - `oauth_token_endpoint` (workload OIDC exchange) binds `app.workspace_id = matched_policy.workspace_id` and calls `append_activity` with `NULL` system actor while preserving `created_by_id` in the JSON payload, honoring `ACTIVITY_WORKSPACE_MISMATCH` and `ACTIVITY_ACTOR_MISMATCH` invariants.

3. **User Self-Service Password Change API (`kanban/api/v1/user_settings.py`):**
   - `change_password` (`POST /api/v1/auth/me/password`) passes the verified current credential hash (`cred["password_hash"]`) as `:expected_hash` to `kb_auth.local_set_password_hash(:p_id, :hash, :expected_hash)`, matching the hardened 3-argument RPC contract that blocks arbitrary password overwrites by non-privileged callers while preserving AAL2 and session revocation semantics.

4. **Workspace Icon Activity Alignment (`kanban/api/v1/workspaces.py`):**
   - `_record_workspace_icon_activity` (used by `PUT /api/v1/workspaces/{workspace_ref}/icon` and `DELETE /api/v1/workspaces/{workspace_ref}/icon`) records same-workspace icon activity in the active session and, for authorized cross-workspace admin mutations, opens a target-workspace `RLSContext` session preserving caller principal, token scopes, AAL level, and `credential_boundary` so `append_activity` obeys `p_workspace_id = app_current_workspace_id()`.

5. **Database RPC & Role Isolation (`p6_40_harden_security_definer_rpcs.{up,down}.sql`, `database/bootstrap/roles.sql`):**
   - Revokes `kb_auth_ensure_server_admin_role` and `register_remote_runner` from `kanban_app`, enforces caller principal binding and `KAN-654` credential boundaries across workspace RPCs, removes `ILIKE` substring matching in `find_repo_binding_by_url_for_webhook` via strict `normalize_scm_repo_url` equality, and isolates outbox relay RPCs to dedicated `NOBYPASSRLS` role `kanban_relay`.

6. **Verification Proof (`docs/qa/KAN-746/`):**
   - `unit-test-results.txt`: `385/385` passed across `test_sec_dbrls_003.py` (`100%`), migration upgrade/downgrade/re-upgrade lifecycle, `test_pki_and_enrollment.py` (concurrent token race `401`), `test_entity_icons.py`, `test_workspaces_api.py`, `test_local_login.py`, `test_user_personal_settings.py`, OAuth/workload exchange, inbound/outbound webhooks, and lease sweeper tests.
   - `build-check.txt`: `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, and `check-migrations --static-only` all exit `0`.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-746/api-specialist-review.md`.
