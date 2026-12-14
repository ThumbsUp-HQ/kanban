# API Specialist Gate Review (Round 2): KAN-775 (`SEC-AUTH-015`)

- **Ticket:** `KAN-775` (`[SEC-AUTH-015][MEDIUM] OAuth 2.1 Auth Code, Refresh Token, and Device Code Single-Use Races Plus Unauthenticated Confidential Device Polling`, `CWE-294` / `CWE-362`)
- **Reviewed Merge Commit:** `f0a7a3d136152082f1868802fffd0293cb339e7d` (Round-1 commit `503d79aad1721953802e2ec350d8a9d6838341f7`, `HEAD` `39b14e00d9e79e95b01b618d845d64b9629b740e`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

---

## 1. Round-2 Delta Verification (Closure of Round-1 Finding)

The Round-1 `NEEDS_WORK` defect - where `poll_device_code` passed `require_secret_hash_check=False` on pre-approval (`pending`, `denied`, unapproved `expired`) device-code polls on live PostgreSQL because `lookup_oauth_client_by_client_id` omitted `client_secret_hash` - is **100% resolved fail-closed**:

1. **Hardened Linear Migration `p6_56_oauth_client_token_auth_lookup` (`database/migrations/versions/p6_56_oauth_client_token_auth_lookup.py:1-30`, `database/migrations/sql/p6_56_oauth_client_token_auth_lookup.up.sql:9-47`, `database/migrations/sql/p6_56_oauth_client_token_auth_lookup.down.sql:1-4`):**
   - Linearly chains `p6_55_global_workload_jti_issuer_uniqueness -> p6_56_oauth_client_token_auth_lookup` (`kanban-ctl db check-migrations --static-only`: `OK: All 123 migrations valid. Single head: p6_56_oauth_client_token_auth_lookup`).
   - Defines `lookup_oauth_client_for_token_auth(p_client_uuid UUID)` as `LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public`, returning `(id, workspace_id, client_id, client_name, client_type, client_secret_hash, status, pkce_enforce)` keyed strictly by internal `oauth_clients.id` UUID (never arbitrary public string enumeration) with an explicit `IF p_client_uuid IS NULL THEN RETURN; END IF;` guard (`up.sql:26-28`).
   - Enforces least-privilege ownership and ACLs (`up.sql:45-47`): owned by `kanban_migrator`, `REVOKE ALL` from `PUBLIC, app_rls_reader, kanban_relay`, and `GRANT EXECUTE` strictly to `kanban_app, kanban_migrator`.
   - Verified across upgrade -> downgrade -> re-upgrade in `database/tests/migrations/test_p6_56_oauth_client_token_auth_lookup_migration.py:13-75` as well as `test_06_rls_catalog_gate`, `test_migrations_static_consistency_gate`, and `test_sec_dbrls_008`.

2. **Unconditional Constant-Time Confidential Client Verification in `poll_device_code` (`kanban/oauth/device.py:200-227, 402-436, 461-497`):**
   - `_validate_device_client` (`device.py:402-436`) completely removes the `require_secret_hash_check` parameter. For any confidential client (`client_type == "confidential"` or non-null `client_secret_hash`), missing `client_secret`, non-string `client_secret_hash`, or failing constant-time `verify_client_secret(client_secret, secret_hash_val)` unconditionally raises `OAuth2Error("invalid_client", ..., 401)` (`device.py:429-435`).
   - On live PostgreSQL (`is_pg`, `device.py:461-490`), `poll_device_code` resolves `pg_client = await _lookup_device_client_for_token_auth(session, code_record.client_id)` and invokes `_validate_device_client(...)` across **both** pre-approval (`pending`, `denied`, unapproved `expired`) and post-approval (`approved`, after acquiring `.with_for_update()` on `OAuthDeviceCode` at `device.py:473-478`) paths - **before** evaluating expiration (`line 501`), `slow_down` interval backoff (`line 521`), or `last_polled_at` updates (`line 539`).
   - This eliminates both the confidential-secret bypass and any device-state oracle or `slow_down` interval-inflation DoS by unauthenticated callers, while also supporting cross-workspace admin-registered confidential `OAuthClient`s cleanly under `FORCE ROW LEVEL SECURITY`.

---

## 2. Full `SEC-AUTH-015` Security & Wire Contract Audit

1. **Atomic Single-Use Row Locking Against Concurrent Replay (`CWE-362`):**
   - **Authorization Code (`kanban/api/v1/oauth.py:1607-1633, 1672`):** Acquires `select(OAuthAuthorizationCode).where(OAuthAuthorizationCode.code_sha256 == code_sha).with_for_update()` prior to checking `consumed_at`. Concurrent `POST /oauth/token` requests serialize on the row lock; the first request sets `consumed_at = now` and mints tokens (`200 OK`), while concurrent racing requests observe `consumed_at is not None`, execute `revoke_grant_family(...)`, commit, and fail closed with `400 {"error": "invalid_grant"}`.
   - **Refresh Token Rotation (`kanban/api/v1/oauth.py:1752-1771, 1805`):** Acquires `select(OAuthRefreshToken).where(OAuthRefreshToken.token_sha256 == rt_sha).with_for_update()` prior to checking `revoked_at`. Concurrent rotation attempts yield strictly `1 x 200 OK` and `(N-1) x 400 {"error": "invalid_grant"}` with full grant-family revocation on replay.
   - **Device Code Redemption (`kanban/oauth/device.py:254, 473-483, 511-518, 583-585`):** Acquires `SELECT ... FOR UPDATE` on `OAuthDeviceCode` once approved context is bound, marks the record consumed (`status = "expired"` with `approved_grant_id IS NOT NULL`), and returns `400 {"error": "invalid_grant"}` (never `slow_down` or `expired_token`) on both concurrent racers (`1 x 200 OK`, `(N-1) x 400 invalid_grant`) and sequential post-consumption replays.

2. **Client Binding, Active Status, and RFC 6749 / RFC 8628 Wire Contract Compliance:**
   - `_authenticate_token_client` (`kanban/api/v1/oauth.py:1486-1508`) and `_validate_device_client` (`kanban/oauth/device.py:402-436`) enforce `status == "active"` (`disabled`, `suspended`, `revoked`, and `pending_admin_approval` clients fail closed with `401 invalid_client`), strict `client_id` binding (`400 invalid_grant` on mismatch), and mutual exclusion between HTTP Basic and form `client_secret` (`401 invalid_client` at `oauth.py:1552-1558`).
   - All OAuth 2.1 / RFC 8628 response payloads (`access_token`, `token_type: "Bearer"`, `expires_in`, `refresh_token`, `scope`, `Cache-Control: no-store`, `Pragma: no-cache`) and error codes (`authorization_pending`, `slow_down`, `expired_token`, `access_denied`, `invalid_grant`, `invalid_client`) preserve 100% wire compatibility (`docs/qa/KAN-775/contract-sample.json`).

---

## 3. Automated Testing, Coverage, and Static Gate Evidence

- **Test Execution (`docs/qa/KAN-775/unit-test-results.txt`):**
  - `92 passed in 89.12s`, `0` failed, `0` skipped/deselected under `-W error`.
  - `kanban/tests/api/test_sec_auth_015.py` (`lines 430-1254`) proves 5-way `asyncio.gather` concurrency races across `authorization_code`, `refresh_token`, and `device_code`, confirms PostgreSQL `FOR UPDATE` SQL emission under `kanban_app`, and verifies `pending`, `denied`, unapproved `expired` (both `expires_at <= now` and `status = 'expired'`), `approved`, and cross-workspace confidential device-code polls reject wrong/missing `client_secret` (`client_secret_post` and HTTP Basic) with `401 invalid_client` and **zero** DB mutation (`last_polled_at`, `interval_sec`, `status` unchanged).
- **Statement + Branch Coverage (`>=95%` Requirement Met):**
  - `kanban/api/v1/oauth.py`: **`95%`** (`1152` stmts, `36` miss, `396` branches, `35` partial).
  - `kanban/oauth/device.py`: **`95%`** (`366` stmts, `12` miss, `142` branches, `12` partial).
- **Static & Architectural Gates (`docs/qa/KAN-775/build-check.txt`):**
  - `ruff check .` (`All checks passed!`), `ruff format --check .` (`4359 files already formatted`), `mypy` (`0` issues across `1757` files), `lint-imports` (`2 kept, 0 broken`), `python -m scripts.check_no_dashes --all` (`0` violations), and `kanban-ctl db check-migrations --static-only` (`123` migrations valid, single head `p6_56_oauth_client_token_auth_lookup`).
