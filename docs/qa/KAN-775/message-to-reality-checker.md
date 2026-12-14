## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/oauth.py` | `L1483-L1865` | Primary Source |
| `database/migrations/sql/p6_56_oauth_client_token_auth_lookup.down.sql` | `L1-L4` | Migration |
| `database/migrations/sql/p6_56_oauth_client_token_auth_lookup.up.sql` | `L1-L47` | Migration |
| `database/migrations/versions/p6_56_oauth_client_token_auth_lookup.py` | `L1-L30` | Migration |
| `database/tests/migrations/test_p6_56_oauth_client_token_auth_lookup_migration.py` | `L1-L75` | Test |
| `kanban/oauth/device.py` | `L28-L586` | Primary Source |
| `kanban/tests/api/test_sec_auth_015.py` | `L1-L2593` | Test |

---
# KAN-775 (SEC-AUTH-015) Verification Proof Packet for Reality Checker

## Scope and Summary of Changes

- Ticket: `KAN-775` (`SEC-AUTH-015`, CWE-362) - OAuth 2.1 Auth Code, Refresh Token, and Device Code Single-Use Races Plus Unauthenticated Confidential Device Polling (Round 1 + Round 2).
- Branch: `fix/KAN-775-r2-sec` (Round 1 merged at `503d79aad1721953802e2ec350d8a9d6838341f7`).
- UI Scope Note: Non-UI OAuth token/device backend security ticket; no UI components or templates were modified. `docs/qa/KAN-775/ui-specialist-review.md` (`APPROVED`) is retained intact.
- Modified / Added Files:
  - `database/migrations/versions/p6_56_oauth_client_token_auth_lookup.py`
  - `database/migrations/sql/p6_56_oauth_client_token_auth_lookup.up.sql`
  - `database/migrations/sql/p6_56_oauth_client_token_auth_lookup.down.sql`
  - `database/tests/migrations/test_p6_56_oauth_client_token_auth_lookup_migration.py`
  - `kanban/api/v1/oauth.py`
  - `kanban/oauth/device.py`
  - `kanban/tests/api/test_sec_auth_015.py`
  - `docs/qa/KAN-775/`

## DoD Mapping to Exact Code Locations

1. **Authorization Code Single-Use Row Locking (`kanban/api/v1/oauth.py`):**
   - `kanban/api/v1/oauth.py:1610` (`oauth_token_endpoint`, `authorization_code` grant): acquires `SELECT ... FOR UPDATE` (`.with_for_update()`) on `OAuthAuthorizationCode` BEFORE checking `consumed_at`.
   - Concurrent `POST /oauth/token` redemption requests serialize at the database row lock; the second holder sees `consumed_at is not None`, invokes `revoke_grant_family(...)`, and raises `400 invalid_grant`.

2. **Refresh Token Rotation Row Locking (`kanban/api/v1/oauth.py`):**
   - `kanban/api/v1/oauth.py:1755` (`oauth_token_endpoint`, `refresh_token` grant): acquires `SELECT ... FOR UPDATE` (`.with_for_update()`) on `OAuthRefreshToken` BEFORE checking `revoked_at`.
   - Concurrent rotation attempts serialize cleanly so strictly one succeeds and racing replays trigger `revoke_grant_family(...)` + `400 invalid_grant`.

3. **Shared Constant-Time Client Authentication (`kanban/api/v1/oauth.py`):**
   - `kanban/api/v1/oauth.py:1486` (`_authenticate_token_client`): validates `client_record is not None`, `client_record.status == "active"`, `client_id` binding, and constant-time `verify_client_secret` for confidential clients across both `authorization_code` and `refresh_token` grants.
   - `kanban/api/v1/oauth.py:1858` (`device_code` branch in `oauth_token_endpoint`): forwards `client_secret=eff_client_secret` (extracted from HTTP Basic `Authorization` header or form `client_secret`) to `poll_device_code(...)`.

4. **Linear Migration `p6_56` & Unconditional Confidential Client Authentication on Device Polling (`database/migrations/sql/p6_56_oauth_client_token_auth_lookup.up.sql`, `kanban/oauth/device.py`):**
   - `database/migrations/sql/p6_56_oauth_client_token_auth_lookup.up.sql`: creates narrowly keyed `SECURITY DEFINER` function `lookup_oauth_client_for_token_auth(p_client_uuid UUID)` (`LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public`, owned by `kanban_migrator`, `REVOKE ALL` from `PUBLIC, app_rls_reader, kanban_relay`, `GRANT EXECUTE` to `kanban_app, kanban_migrator`) returning `(id, workspace_id, client_id, client_name, client_type, client_secret_hash, status, pkce_enforce)`.
   - `kanban/oauth/device.py:200` (`_lookup_device_client_for_token_auth`) and `kanban/oauth/device.py:461-496` (`poll_device_code`): resolves the client via `lookup_oauth_client_for_token_auth(code_record.client_id)` across BOTH pre-approval (`pending`, `denied`, unapproved `expired`) and post-approval (`approved`) branches on live PostgreSQL (preventing cross-workspace admin-registered `OAuthClient` RLS lookup failures as well).
   - `kanban/oauth/device.py:402-436` (`_validate_device_client`): removed `require_secret_hash_check` bypass parameter completely; verifies `client_record is not None`, `status == "active"`, `client_id` binding, and constant-time `verify_client_secret(...)` unconditionally BEFORE mutating `last_polled_at`, `interval_sec`, or `status`.

5. **Round-2 Regression Proof (`kanban/tests/api/test_sec_auth_015.py`):**
   - `test_sec_auth_015_confidential_and_inactive_device_polling_rejected`: verifies on live PostgreSQL under `kanban_app` `FORCE ROW LEVEL SECURITY` that polling `pending`, `denied`, and unapproved `expired` (both `expires_at <= now` and explicit `status='expired'`) confidential device codes with a wrong non-empty `client_secret` (both `client_secret_post` and HTTP Basic) fails closed with `HTTP 401 {"error": "invalid_client"}` and leaves `last_polled_at`, `interval_sec`, and `status` completely untouched in PostgreSQL, and verifies cross-workspace admin-registered `OAuthClient` token auth resolution.

## Verification Evidence

- **Primary Verification Suite (`docs/qa/KAN-775/unit-test-results.txt`):**
  - Command: `KB_TEST_DB_PREFIX=kanban_test_kan775_r2 uv run pytest database/tests/migrations/test_p6_56_oauth_client_token_auth_lookup_migration.py database/tests/test_p1_17_models.py database/tests/test_p1_14_rls_catalog.py database/tests/test_migration_consistency_static.py database/tests/test_sec_dbrls_008.py kanban/tests/api/test_sec_auth_015.py kanban/tests/oauth/test_device_flow.py kanban/tests/oauth/test_oauth_unit.py kanban/tests/api/test_sec_auth_003.py kanban/tests/api/test_sec_auth_004.py kanban/tests/api/test_sec_auth_010.py kanban/tests/api/test_sec_auth_011.py kanban/tests/api/test_sec_auth_012.py kanban/tests/auth/test_workload_oidc_exchange.py kanban/tests/oauth/test_kan586_mcp_bearer_oauth2_e2e.py --cov=kanban.api.v1 --cov=kanban.oauth.device --cov-branch --cov-report=term-missing -W error -v`
  - Note on `--cov=kanban.api.v1`: `--cov=kanban.api.v1` is used instead of `--cov=kanban.api.v1.oauth` because pytest-cov importing `kanban.api.v1.oauth` pre-conftest triggers a double-load of `numpy` on this repository; `--cov=kanban.api.v1` still reports exact line/branch coverage for `kanban/api/v1/oauth.py`.
  - Result: `92 passed in 89.12s (0:01:29)`, `0` failed, `0` skipped/deselected, `0` warnings (`-W error`).
  - Coverage (statement + branch):
    - `kanban/api/v1/oauth.py`: `95%` (1152 stmts, 36 miss, 396 branches, 35 brpart)
    - `kanban/oauth/device.py`: `95%` (366 stmts, 12 miss, 142 branches, 12 brpart)
  - Note on pre-existing `main` test failures outside `KAN-775` scope: `kanban/tests/oauth/test_oauth_flow.py::test_gemini_oauth_handshake_flow_with_long_state_and_query_redirect` fails on `main` due to `KAN-715` (`befa819c`) hardening `mcp/metadata.py` against untrusted `X-Forwarded-Host`, and `kanban/tests/oauth/test_oauth_coverage.py::test_oauth_token_exchange_policy_and_cidr_restrictions` fails on `main` due to `KAN-778` (`c8680970`).
- **Static Quality & Migration Gates (`docs/qa/KAN-775/build-check.txt`):**
  - `uv run ruff check .` -> `All checks passed!` (exit 0)
  - `uv run ruff format --check .` -> `4359 files already formatted` (exit 0)
  - `uv run mypy` -> `Success: no issues found in 1757 source files` (exit 0)
  - `uv run lint-imports` -> `Contracts: 2 kept, 0 broken.` (exit 0)
  - `uv run python -m scripts.check_no_dashes --all` -> exit 0
  - `uv run kanban-ctl db check-migrations --static-only` -> `OK: All 123 migrations valid. Single head: p6_56_oauth_client_token_auth_lookup` (exit 0)
- **Sample Contract Output:** `docs/qa/KAN-775/contract-sample.json`
- **Diff and Checksums:** `docs/qa/KAN-775/git-diff.patch` (cumulative Round-1 + Round-2 code/migration/test diff) and `docs/qa/KAN-775/changed-files-manifest.txt` (`sha256sum -c` OK)
