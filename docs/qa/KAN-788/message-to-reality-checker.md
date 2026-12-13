## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_45_harden_workspace_null_rls.down.sql` | `L1-L611` | Migration |
| `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql` | `L1-L1409` | Migration |
| `database/migrations/versions/p6_45_harden_workspace_null_rls.py` | `L1-L28` | Migration |
| `database/rls/context.py` | `L9-L15, L54-L61, L80-L114, L143-L161` | Primary Source |
| `database/tests/migrations/test_p6_45_harden_workspace_null_rls_migration.py` | `L1-L63` | Test |
| `database/tests/test_sec_dbrls_008.py` | `L1-L888` | Test |
| `kanban/api/v1/oauth.py` | `L122-L2275` | Primary Source |
| `kanban/auth/oidc/workload.py` | `L14-L22, L226-L257` | Primary Source |
| `kanban/oauth/device.py` | `L11-L859` | Primary Source |
| `kanban/security/ephemeral_mcp_tokens.py` | `L7-L536` | Primary Source |
| `kanban/tests/security/test_ephemeral_mcp_tokens.py` | `L946-L994` | Test |

---

# KAN-788 Verification Proof Packet - SEC-DBRLS-008 (`CWE-863`)

- **Ticket:** `KAN-788` (`[SEC-DBRLS-008][HIGH] Fail-Open app_current_workspace_id() IS NULL RLS Bypass Across 14 Tables & Empty Credential Allowlist Collapse`)
- **Branch:** `fix/KAN-788-rls-workspace-null-failclosed` (branched cleanly from `fix/KAN-787-phase56-rls-hardening` at `1c2a0139`)
- **Migration Revision:** `p6_45_harden_workspace_null_rls` (revises `p6_44_harden_phase56_rls_policies`, linear single head across `110` migrations)
- **Specialist Audits:**
  - `docs/qa/KAN-788/ui-specialist-review.md` (`N/A - Non-UI Internal Database / Auth / OAuth RLS Hardening Ticket`)
  - `docs/qa/KAN-788/api-specialist-review.md` (`APPROVED`)

---

## 1. Requirement-to-Evidence Mapping

### R1. Fail-Closed Empty Credential Allowlists (`NONE` Sentinel) - Python & PostgreSQL Parity
- **Python binding (`database/rls/context.py`):**
  - `_normalize_credential_boundary()` and `_build_rls_bind_stmt_and_params()` track `_deny_all_workspaces` and `_deny_all_projects` (`field(default=False, init=False, repr=False, compare=False)`).
  - Direct empty `frozenset()` / `set()` passed to `credential_workspaces` or `credential_projects`, `CredentialBoundary` with `scope_tier != "global"` and empty `workspace_allowlist`, and `CredentialBoundary` with `scope_tier == "project"` and empty `project_allowlist` all serialize to `'NONE'` instead of collapsing to `""` (unrestricted).
  - Non-restrictive modes remain unchanged: `scope_tier="global"` with empty allowlists and `scope_tier="workspace"` with empty `project_allowlist` continue to serialize as `""`, matching `CredentialBoundary.allows_workspace()` and `CredentialBoundary.allows_project()`.
- **PostgreSQL GUC & capability helpers (`database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql`):**
  - `app_credential_workspaces()` (line 13): returns `'{}'::uuid[]` immediately when `current_setting('app.credential_workspaces', true) = 'NONE'`.
  - `app_credential_projects()` (line 25): returns `'{}'::uuid[]` immediately when `current_setting('app.credential_projects', true) = 'NONE'`.
  - `app_current_workspace_id()` (line 37): returns `NULL` when `app.credential_workspaces = 'NONE'` or when `v_ws != ALL (v_cred_ws)` (`cardinality(v_cred_ws) > 0` / explicit allowlist mismatch).
  - `app_principal_has_role()` (line 55): returns `FALSE` when `app.credential_workspaces = 'NONE'` or `app.credential_projects = 'NONE'`, even for `SERVER_ADMIN`.
  - `app_has_object_capability()` (line 203): returns `FALSE` when `app.credential_workspaces = 'NONE'` or `app.credential_projects = 'NONE'`, even for `SERVER_ADMIN`.
- **Verification:** `test_exploit_empty_credential_allowlists_fail_closed` (`database/tests/test_sec_dbrls_008.py`) and `test_boundary_rpc_validation_and_savepoint_rollback` confirm `NONE` never triggers UUID cast errors and blocks all row visibility, `app_principal_has_role`, and `app_has_object_capability`.

### R2. Eliminate Fail-Open `app_current_workspace_id() IS NULL OR` Across All 14 Tables
Every fail-open `app_current_workspace_id() IS NULL` / `workspace_id IS NULL OR app_current_workspace_id() IS NULL` disjunct across all 14 target tables is replaced in `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql` (and reversibly restored in `p6_45_harden_workspace_null_rls.down.sql`) with strict tenant matching (`workspace_id = app_current_workspace_id()`) paired with active principal verification (`cardinality(app_effective_principal_set()) > 0 OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`) or explicit role checks:
1. `activity_record_keys` (`activity_record_keys_select_rls`, `_insert_rls`, `_update_rls`, lines 320-353)
2. `notifications` (`notifications_insert_rls`, line 356)
3. `workload_identity_policies` (`workload_identity_policies_select_rls`, `_insert_rls`, `_update_rls`, `_delete_rls`, lines 367-397)
4. `workload_jti_replays` (`workload_jti_replays_select_rls`, `_insert_rls`, `_delete_rls`, lines 399-419)
5. `rbac_roles` (`rbac_roles_select_rls`, `_insert_rls`, `_update_rls`, `_delete_rls`, lines 421-466)
6. `rbac_role_permissions` (`rbac_role_permissions_select_rls`, `_insert_rls`, `_update_rls`, `_delete_rls`, lines 468-513)
7. `principal_role_labels` (`principal_role_labels_select_rls`, `_insert_rls`, `_update_rls`, `_delete_rls`, lines 515-560)
8. `mcp_ephemeral_tokens` (`mcp_ephemeral_tokens_select_rls`, `_insert_rls`, `_update_rls`, `_delete_rls`, lines 562-607)
9. `oauth_clients` (`oauth_clients_select_rls`, `_insert_rls`, `_update_rls`, `_delete_rls`, lines 609-659)
10. `oauth_grants` (`oauth_grants_workspace_policy`, line 661)
11. `oauth_authorization_codes` (`oauth_codes_workspace_policy`, line 680)
12. `oauth_refresh_tokens` (`oauth_refresh_workspace_policy`, line 699)
13. `oauth_revoked_jtis` (`oauth_revoked_jtis_workspace_policy`, line 718)
14. `oauth_device_codes` (`oauth_device_codes_select_rls`, `_insert_rls`, `_update_rls`, `_delete_rls`, lines 737-785)

### R3. Narrowly Keyed `SECURITY DEFINER` Pre-Auth RPCs & Caller Updates
- **13 `SECURITY DEFINER` RPCs owned by `kanban_migrator` (`SET search_path = pg_catalog, public`, `GRANT EXECUTE ... TO kanban_app, kanban_migrator`) in `p6_45_harden_workspace_null_rls.up.sql` (lines 792-1409):**
  - `introspect_ephemeral_mcp_token(BYTEA)` & `consume_ephemeral_mcp_token(BYTEA, TEXT)` & `revoke_ephemeral_mcp_tokens_by_execution(UUID)` (used by `kanban/security/ephemeral_mcp_tokens.py`)
  - `lookup_oauth_client_by_client_id(TEXT)`, `register_oauth_client_unauth(...)`, `resolve_oauth_code_context(BYTEA)`, `resolve_oauth_refresh_context(BYTEA)` (used by `kanban/api/v1/oauth.py` for pre-auth/unauthenticated discovery, DCR, auth-code context resolution, refresh-token rotation context, and token introspection)
  - `lookup_enabled_workload_policies(TEXT, TEXT, UUID)` & `record_workload_jti_replay(...)` (used by `kanban/auth/oidc/workload.py`)
  - `create_oauth_device_code(...)`, `lookup_oauth_device_code_by_hash(BYTEA)`, `lookup_oauth_device_code_by_user_code(TEXT)`, `update_oauth_device_code_state(...)` (used by `kanban/oauth/device.py` and `kanban/api/v1/oauth.py`)
- **`poll_device_code` Post-Commit RLS Binding Parity:**
  - `kanban/api/v1/oauth.py` restores `session.info["rls_bound"] = True` before loading `Principal.handle` after `poll_device_code()` commits (clearing `_after_transaction_end`), preserving `UnboundRLSSessionError` enforcement on real PG sessions (`test_device_flow.py`).
- **Mock Compatibility:** `_is_real_pg_session(session)` preserves exact query counts for `test_oauth_coverage.py` and `test_workload_oidc_exchange.py`.

---

## 2. Verification & Static Gates Summary

### Static Gates (`docs/qa/KAN-788/build-check.txt`) - All 6 Exit `0`
- `uv run ruff check .` -> `All checks passed!`
- `uv run ruff format --check .` -> `3812 files already formatted`
- `uv run mypy` (all 9 touched Python source/test files) -> `Success: no issues found in 9 source files`
- `uv run lint-imports` -> `Contracts: 2 kept, 0 broken.`
- `uv run python -m scripts.check_no_dashes --all` -> Exit `0`
- `uv run kanban-ctl db check-migrations --static-only` -> `OK: All 110 migrations valid. Single head: p6_45_harden_workspace_null_rls`

### Test Suites & Coverage (`docs/qa/KAN-788/unit-test-results.txt`)
- **New KAN-788 Security & Migration Lifecycle Tests (`-q -W error`):** `6 passed in 2.68s` (`0` warnings)
  - `database/tests/test_sec_dbrls_008.py` (Category 1 Positive, Category 2 Bypass/Exploit Closure across all 14 tables + empty allowlists, Category 3 Mode/Tier Parity + `SERVER_ADMIN` + `bind_rls_context_sync`, Category 4 RPC bounds + `NONE` safety + `SAVEPOINT` rollback)
  - `database/tests/migrations/test_p6_45_harden_workspace_null_rls_migration.py` (Full upgrade -> downgrade -> upgrade parity verification against live PostgreSQL)
- **Database & Kanban Regression Suites (`-q`):** `191 passed in 76.38s` (`0` failures), covering:
  - `database/tests/test_p1_14_rls_catalog.py`, `test_p1_17_models.py`, `test_p1_17_rls_session.py`, `test_rls_credential_boundary.py`, `test_granular_rbac_rls.py`, `test_crypto_shred_activity_chain.py`, `test_sec_dbrls_001.py`..`test_sec_dbrls_007.py`
  - `kanban/tests/oauth/`, `kanban/tests/auth/test_workload_oidc_exchange.py`, `kanban/tests/security/test_ephemeral_mcp_tokens.py`, `test_internal_route_isolation.py`, `test_credential_boundary_rest.py`, `test_scoped_key_no_read_taint.py`, `kanban/tests/api/test_sec_rbac_003.py`, `test_notifications.py`
- **Touched File Coverage (`coverage report --show-missing`):**
  - `database/rls/context.py`: **96%** (`120 stmts, 2 miss, 48 branch, 4 brpart`)
  - `database/tests/test_sec_dbrls_008.py`: **100%** (`188 stmts, 0 miss, 8 branch, 0 brpart`)
  - `kanban/auth/oidc/workload.py`: **95%** (`145 stmts, 5 miss, 52 branch, 4 brpart`)
  - `kanban/security/ephemeral_mcp_tokens.py`: **95%** (`138 stmts, 5 miss, 60 branch, 5 brpart`)
  - `kanban/api/v1/oauth.py`: **93%** (`992 stmts, 47 miss` - all untouched pre-existing error paths)
  - `kanban/oauth/device.py`: **89%** (`315 stmts, 23 miss` - untouched pre-existing mock/error paths)

### Proof Artifacts Included in `docs/qa/KAN-788/`
- `docs/qa/KAN-788/git-diff.patch` (full diff against `fix/KAN-787-phase56-rls-hardening` `1c2a0139`)
- `docs/qa/KAN-788/unit-test-results.txt`
- `docs/qa/KAN-788/build-check.txt`
- `docs/qa/KAN-788/ui-specialist-review.md`
- `docs/qa/KAN-788/api-specialist-review.md`
- `docs/qa/KAN-788/message-to-reality-checker.md`
- `docs/qa/KAN-788/changed-files-manifest.txt` (SHA-256 checksums across all 17 files, verified `17/17 OK` via `sha256sum -c`)
