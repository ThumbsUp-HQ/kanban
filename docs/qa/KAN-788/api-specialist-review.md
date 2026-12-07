# API Specialist Review - KAN-788 (SEC-DBRLS-008)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-788` (`[SEC-DBRLS-008][HIGH] Fail-Open app_current_workspace_id() IS NULL RLS Bypass Across 14 Tables & Empty Credential Allowlist Collapse`)
- **Commit Reviewed:** `c0d3c246` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [database/rls/context.py](file:///home/adamoutler/kanban/database/rls/context.py)
- [database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql](file:///home/adamoutler/kanban/database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql)
- [database/migrations/sql/p6_45_harden_workspace_null_rls.down.sql](file:///home/adamoutler/kanban/database/migrations/sql/p6_45_harden_workspace_null_rls.down.sql)
- [kanban/api/v1/oauth.py](file:///home/adamoutler/kanban/kanban/api/v1/oauth.py)
- [kanban/oauth/device.py](file:///home/adamoutler/kanban/kanban/oauth/device.py)
- [kanban/auth/oidc/workload.py](file:///home/adamoutler/kanban/kanban/auth/oidc/workload.py)
- [kanban/security/ephemeral_mcp_tokens.py](file:///home/adamoutler/kanban/kanban/security/ephemeral_mcp_tokens.py)
- [docs/qa/KAN-788/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-788/git-diff.patch)
- [docs/qa/KAN-788/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-788/unit-test-results.txt)
- [docs/qa/KAN-788/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-788/build-check.txt)

## Architecture & Security Evaluation

1. **Fail-Closed Empty Credential Allowlist Sentinel (`NONE`):**
   - `database/rls/context.py` tracks `_deny_all_workspaces` and `_deny_all_projects` flags so empty `set`/`frozenset` allowlists (and empty `workspace_allowlist` when `scope_tier != "global"`, or empty `project_allowlist` when `scope_tier == "project"`) serialize to `"NONE"` in `app.credential_workspaces` / `app.credential_projects` instead of `""`.
   - `p6_45_harden_workspace_null_rls.up.sql` updates `app_credential_workspaces()`, `app_credential_projects()`, `app_current_workspace_id()`, `app_principal_has_role()`, and `app_has_object_capability()` to treat `'NONE'` as deny-all (`'{}'::uuid[]`, `NULL`, or `FALSE`), preventing UUID cast errors and blocking even `SERVER_ADMIN` role/capability bypasses under an empty allowlist.

2. **Elimination of `app_current_workspace_id() IS NULL OR` Across All 14 Tenant Tables:**
   - Every fail-open `app_current_workspace_id() IS NULL OR` disjunct is removed across `activity_record_keys`, `notifications`, `workload_identity_policies`, `workload_jti_replays`, `rbac_roles`, `rbac_role_permissions`, `principal_role_labels`, `mcp_ephemeral_tokens`, `oauth_clients`, `oauth_grants`, `oauth_authorization_codes`, `oauth_refresh_tokens`, `oauth_revoked_jtis`, and `oauth_device_codes`.
   - Policies now require `app_current_workspace_id() IS NOT NULL` and strict `workspace_id = app_current_workspace_id()` paired with active principal/role checks (`cardinality(app_effective_principal_set()) > 0` or admin role checks). Migration `p6_45_harden_workspace_null_rls` is linear (`down_revision = p6_44_harden_phase56_rls_policies`) and reversibly tested via upgrade -> downgrade -> upgrade.

3. **Hardened `SECURITY DEFINER` Pre-Auth RPCs & Caller Integration:**
   - All 13 pre-auth RPCs (`introspect_ephemeral_mcp_token`, `consume_ephemeral_mcp_token`, `revoke_ephemeral_mcp_tokens_by_execution`, `lookup_oauth_client_by_client_id`, `register_oauth_client_unauth`, `resolve_oauth_code_context`, `resolve_oauth_refresh_context`, `lookup_enabled_workload_policies`, `record_workload_jti_replay`, `create_oauth_device_code`, `lookup_oauth_device_code_by_hash`, `lookup_oauth_device_code_by_user_code`, `update_oauth_device_code_state`) enforce `OWNER TO kanban_migrator`, `SET search_path = pg_catalog, public`, `REVOKE ALL FROM PUBLIC, app_rls_reader, kanban_relay`, and `GRANT EXECUTE TO kanban_app, kanban_migrator`.
   - Hash-keyed RPCs validate exact 32-byte digests (`octet_length(...) <> 32`), `lookup_oauth_client_by_client_id` omits `client_secret_hash`, `record_workload_jti_replay` verifies an enabled policy matching `workspace_id`, and `update_oauth_device_code_state` validates status allowlists and grant-to-workspace ownership.
   - Callers in `kanban/api/v1/oauth.py`, `kanban/oauth/device.py`, `kanban/auth/oidc/workload.py`, and `kanban/security/ephemeral_mcp_tokens.py` bind resolved transaction-local `app.workspace_id`/`app.principal_id` GUCs immediately after pre-auth resolution and preserve all existing HTTP status codes and wire DTOs.

## Verification & Quality Gates
- **New KAN-788 Security & Migration Tests (`-q -W error`):** `6 passed in 2.68s`
- **Database & Kanban Regression Suites:** `191 passed in 76.38s`
- **Coverage (`docs/qa/KAN-788/unit-test-results.txt`):** `database/rls/context.py` **96%**, `database/tests/test_sec_dbrls_008.py` **100%**, `kanban/auth/oidc/workload.py` **95%**, `kanban/security/ephemeral_mcp_tokens.py` **95%**, `kanban/api/v1/oauth.py` **93%**, `kanban/oauth/device.py` **89%** (combined **94%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3812` files), `mypy` (`9` touched files, `0` issues), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`, `check-migrations --static-only` (`110` migrations valid, single head `p6_45_harden_workspace_null_rls`).
- **Non-Blocking QA Packet Advisory:** In `docs/qa/KAN-788/unit-test-results.txt`, `kanban/api/v1/oauth.py` (`93%`) and `kanban/oauth/device.py` (`89%`) report below `95%` solely because the coverage run executed a subset of OAuth/device tests (missing lines are untouched pre-existing branches); consider running the full `kanban/tests/oauth/` + `kanban/tests/api/` OAuth/device coverage slice if `reality-checker` enforces `>=95%` per-file on all touched files.
