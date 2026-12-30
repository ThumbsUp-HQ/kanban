# KAN-961 Verification Packet: [SEC-AUTH-001] Restrict allow_mfa_pending to Exact Login Routes and Require Fresh AAL2 on Password Changes

All database and HTTP verification ran strictly against isolated local PostgreSQL (`KB_TEST_DB_PREFIX=kanban_test_kan961`) as non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` verified active (`rolsuper=false`, `rolbypassrls=false`, `relforcerowsecurity=true`). Zero destructive probes or configuration changes were executed against `k.hackedyour.info` or `192.168.1.101`.

## Turn-1 Primary Source Files

Summed line count across Turn-1 slices: 358 lines (within 400-line budget; every `Lend <= wc -l`).

- `kanban/api/deps.py:L117-L192` (76 lines): Defines exact canonical `(HTTP_METHOD, path)` allowlist `MFA_PENDING_ALLOWED_ROUTES` (including aggregate `GET /api/v1/auth/mfa/status` per login flow while excluding credential list/rename/disable/delete, recovery regen, password change, and admin routes) and `is_mfa_pending_route_allowed`, failing closed on trailing-slash, double-slash, dot-segment, backslash, percent-encoded, and ASGI `raw_path` mismatch variants across both `get_principal` and `get_optional_principal`.
- `kanban/api/v1/auth_mfa.py:L61-L88` (28 lines): Defines `_reject_mfa_pending` (401 `MFA_REQUIRED` defense-in-depth on `delete_totp` and `regenerate_recovery_codes`) and `_require_human_session` (403 `HUMAN_SESSION_REQUIRED` rejecting agent, token-auth, MCP, OBO, ephemeral, and read-only callers on TOTP and WebAuthn enrollment).
- `kanban/api/v1/auth_mfa.py:L355-L420` (66 lines): Adds `_methods_from_status_row` (strict `Mapping` check, reused by `_enrolled_methods_from_session`) and updates `_assert_fresh_aal2_for_totp_overwrite` to enforce global TOTP + global WebAuthn existence parity across all RP IDs before permitting first-factor enrollment.
- `kanban/api/v1/auth_webauthn.py:L308-L320` (13 lines): Enforces explicit `mfa_pending` rejection inside `_assert_can_register` alongside global factor checks, with `_require_human_session` on registration routes (after `session_id is None` 401 check) and `_reject_mfa_pending` on `list_credentials`, `rename_credential`, and `delete_credential`.
- `kanban/api/v1/user_settings.py:L916-L1050` (135 lines): Implements `_enforce_password_change_rate_limit` (`PASSWORD_CHANGE_VERIFY`: 5 hits / 900s, fail closed, keyed via session HMAC key or domain-separated `CRYP-02` `KB_AUTH_PEPPER`), `_create_local_credential_no_overwrite` (advisory locks on principal and username + re-checks + `IntegrityError` -> 409 conflict without overwriting), and `_enforce_password_change_aal2_policy` (fresh AAL2 via `require_aal2_freshness` / `kb_auth.session_touch_aal2(..., FALSE)` <= 900s for admin/MFA accounts and `403 REAUTH_REQUIRED` / `AAL2_STALE` for passwordless AAL1 SSO accounts).
- `docs/qa/KAN-961/unit-test-results.txt:L1-L13` (13 lines): Verbatim `-W error` test suite run (`216 passed in 202.88s`, 0 failures, 0 warnings) with branch coverage: `deps.py` 98%, `auth_mfa.py` 97%, `auth_webauthn.py` 96%, `user_settings.py` 96%, `TOTAL` 96%.
- `docs/qa/KAN-961/build-check.txt:L1-L27` (27 lines): Verbatim static validation output (`ruff check .`, `ruff format --check .` 4901 files, `mypy` 1931 source files, `lint-imports` 2 kept / 0 broken, `scripts.check_no_dashes --all`), all exit 0.

## Additional Proof Artifacts

- `docs/qa/KAN-961/git-diff.patch`: Branch-scoped diff from `merge-base main HEAD` (`b219a3180..c607162a9`, excluding `docs/qa/`).
- `docs/qa/KAN-961/ui-specialist-review.md`: Literal `N/A - Non-UI Ticket`.
- `kanban/tests/api/test_auth_mfa_pending_routes.py`: Exact allowlist and path-variant bypass matrix, live FastAPI route inventory audit confirming zero admin/DELETE/PATCH/PUT/credentials/recovery-regen/password routes permit `mfa_pending`, non-superuser `kanban_app` HTTP checks, cross-domain WebAuthn-to-TOTP global parity test, human-session enforcement test, and `_validate_enrollment_id_binding` branch tests.
- `kanban/tests/api/test_user_settings_security.py`: Non-superuser `kanban_app` tests for `mfa_pending` 401, AAL1 403 before password oracle, stale/null AAL2 403 via `session_touch_aal2(..., FALSE)`, fresh AAL2 200 with session revocation, passwordless AAL1 SSO `403 REAUTH_REQUIRED`, rate-limiting 429 with `Retry-After`, `CRYP-02` `KB_AUTH_PEPPER`-only operation, and 409 conflict/no-overwrite guarantees.

## Legacy Test Fixture Updates (Coordinator-Authorized)

All 7 pre-KAN-961 test fixtures relied on removed vulnerable defaults and were updated minimally while preserving `KAN-918` edits to `require_admin_aal2` and `_has_admin_role_binding`:

1. `kanban/tests/api/test_sec_domain_001.py`: Seeded fresh AAL2 session for passwordless `POST /api/v1/auth/me/password` happy path (previously AAL1 with `cred is None`).
2. `kanban/tests/api/test_sec_rbac_009.py`: Added `"method": "GET"` to `_make_req` mock scope (missing method now fails closed).
3. `kanban/tests/api/test_user_personal_settings.py`: Populated `aal2_verified_at` and `aal2_last_active_at` on seeded `aal_level=2` sessions (NULL timestamp now fails closed `403 AAL2_STALE`).
4. `kanban/tests/api/test_agent_onboarding_preferences.py`: Seeded fresh AAL2 sessions for passwordless `cred is None` creation checks.
5. `kanban/tests/auth/test_local_login.py`: Explicitly marked mock route `/api/v1/mfa/status` with `allow_mfa_pending = True` (removed `/api/v1/mfa` prefix match; grep verified zero production or SPA references).
6. `kanban/tests/auth/test_sessions.py`: Explicitly marked mock route `/api/v1/mfa/verify-view` with `allow_mfa_pending = True` (removed `/api/v1/mfa` prefix match).
7. `kanban/tests/api/test_sec_auth_008.py`: Passed elevated `aal_level=2, mfa_pending=False` principal into direct `regenerate_recovery_codes` call matching `issued` session.

Note: `kanban/tests/api/test_sec_auth_020.py` remained completely untouched and passes because exact `("GET", "/api/v1/auth/mfa/status")` returns aggregate counts/booleans with zero credential IDs or secrets.
