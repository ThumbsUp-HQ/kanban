# KAN-775 (SEC-AUTH-015) Verification Proof Packet for Reality Checker

## Scope and Summary of Changes

- Ticket: `KAN-775` (`SEC-AUTH-015`, CWE-362) - OAuth 2.1 Auth Code, Refresh Token, and Device Code Single-Use Races Plus Unauthenticated Confidential Device Polling.
- Branch: `fix/KAN-775-sec`
- UI Scope Note: Non-UI OAuth token/device backend security ticket; no UI components or templates were modified. API and UI specialist reviews will be attached by the coordinator prior to final merge.
- Modified / Added Files:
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

4. **RFC 8628 Device Code Locking & Confidential Client Authentication (`kanban/oauth/device.py`):**
   - `kanban/oauth/device.py:445` (`poll_device_code`) and `224` (`_lookup_device_by_hash`): acquires `.with_for_update()` on `OAuthDeviceCode` BEFORE inspecting `status`, `last_polled_at`, or consuming an approved device code (`status = "expired"` with `approved_grant_id` retained, complying with the DB `oauth_device_codes_status_check` constraint).
   - `kanban/oauth/device.py:372` (`_validate_device_client`): verifies `client_record is not None` and `client_record.status == "active"`, rejecting unknown or inactive clients with `401 invalid_client`.
   - Confidential clients (`client_type == "confidential"`, `token_endpoint_auth_method != "none"`, or `client_secret_hash` set) MUST authenticate with valid `client_secret` (via HTTP Basic or form `client_secret`, verified via constant-time `verify_client_secret`), failing closed with `401 invalid_client` when missing or mismatched, while public clients continue working without a secret.

## Verification Evidence

- **Primary Verification Suite (`docs/qa/KAN-775/unit-test-results.txt`):**
  - Command: `KB_TEST_DB_PREFIX=kanban_test_kan775 uv run pytest kanban/tests/api/test_sec_auth_015.py kanban/tests/oauth/test_device_flow.py kanban/tests/oauth/test_oauth_flow.py kanban/tests/oauth/test_oauth_unit.py kanban/tests/api/test_sec_auth_003.py kanban/tests/api/test_sec_auth_004.py kanban/tests/api/test_sec_auth_010.py kanban/tests/api/test_sec_auth_011.py kanban/tests/api/test_sec_auth_012.py kanban/tests/auth/test_workload_oidc_exchange.py kanban/tests/oauth/test_kan586_mcp_bearer_oauth2_e2e.py --cov=kanban.api.v1 --cov=kanban.oauth.device --cov-report=term-missing -W error -v`
  - Note on `--cov=kanban.api.v1`: `--cov=kanban.api.v1` is used instead of `--cov=kanban.api.v1.oauth` because pytest-cov importing `kanban.api.v1.oauth` pre-conftest triggers a double-load of `numpy` on this repository; `--cov=kanban.api.v1` still reports exact line/branch coverage for `kanban/api/v1/oauth.py`.
  - Result: `88 passed in 104.74s (0:01:44)`, `0` failed, `0` warnings (`-W error`).
  - Coverage:
    - `kanban/api/v1/oauth.py`: `97%` (1152 stmts, 25 miss, 396 branches, 25 partial)
    - `kanban/oauth/device.py`: `95%` (364 stmts, 12 miss, 140 branches, 12 partial)
- **Static Quality Gates (`docs/qa/KAN-775/build-check.txt`):**
  - `uv run ruff check .` -> `All checks passed!` (exit 0)
  - `uv run ruff format --check .` -> `4262 files already formatted` (exit 0)
  - `uv run mypy` -> `Success: no issues found in 1725 source files` (exit 0)
  - `uv run lint-imports` -> `Contracts: 2 kept, 0 broken.` (exit 0)
  - `uv run python -m scripts.check_no_dashes --all` -> exit 0
- **Sample Contract Output:** `docs/qa/KAN-775/contract-sample.json`
- **Diff and Checksums:** `docs/qa/KAN-775/git-diff.patch` and `docs/qa/KAN-775/changed-files-manifest.txt`
