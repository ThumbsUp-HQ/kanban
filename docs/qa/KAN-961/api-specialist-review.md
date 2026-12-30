# API Specialist Review: KAN-961 ([SEC-AUTH-001] Restrict allow_mfa_pending to Exact Login Routes and Require Fresh AAL2 on Password Changes)

Verdict: APPROVED
**Reviewer:** backend-architect (Native Custom Subagent)
**Ticket:** KAN-961
**Audited Commit:** `8983fe3495368e06abed1338a08badea5102dd12`

## Architectural & Security Verification

1. **Exact `(HTTP_METHOD, path)` `MFA_PENDING_ALLOWED_ROUTES` & Fail-Closed Path Normalization (`kanban/api/deps.py:117-192, 224-233, 270-275`):**
   - Replaces broad URL prefix matching (`path.startswith(("/api/v1/auth/mfa", "/api/v1/auth/webauthn", "/api/v1/mfa"))`) with the exact canonical `(HTTP_METHOD, path)` allowlist `MFA_PENDING_ALLOWED_ROUTES` enforced uniformly across both `get_principal` (`401 MFA_REQUIRED`) and `get_optional_principal` (`request.state.mfa_pending_principal = True`, returning `None`).
   - `is_mfa_pending_route_allowed` fails closed on trailing slashes, double slashes, backslashes, dot-segments, percent-encoded characters, non-ASCII `raw_path`, and ASGI `raw_path != request.url.path` mismatches.
   - Permits aggregate login status (`GET /api/v1/auth/mfa/status`), session hydration (`GET /api/v1/auth/session`, `GET /api/v1/auth/me`), logout (`POST /api/v1/auth/logout`), second-factor challenge/verification routes, and zero-factor initial enrollment routes, while blocking all credential listing, rename, delete, recovery-code regeneration, AAL2 touch/drop, password-change, and admin endpoints.

2. **Global TOTP + WebAuthn Factor Parity, Human-Session Guard, & `KAN-918` Preservation (`kanban/api/v1/auth_mfa.py`; `kanban/api/v1/auth_webauthn.py`):**
   - `_require_human_session` rejects non-human/token/agent/ephemeral callers (`403 HUMAN_SESSION_REQUIRED`) across `enroll_totp`, `confirm_totp`, `register_options`, and `register_verify`.
   - `_assert_fresh_aal2_for_totp_overwrite` checks both global TOTP and global WebAuthn credentials across all RP IDs, achieving full cross-factor parity with WebAuthn `_assert_can_register`.
   - `_reject_mfa_pending` enforces handler-level `401 MFA_REQUIRED` defense-in-depth on `delete_totp`, `regenerate_recovery_codes`, `list_credentials`, `rename_credential`, and `delete_credential`.
   - `KAN-918` group-aware admin role bindings in `_has_admin_role_binding` and `require_admin_aal2` remain completely intact.

3. **Fresh AAL2, Re-Auth Policy, Rate Limiting, & Non-Overwriting Credential Creation on `change_password` (`kanban/api/v1/user_settings.py`):**
   - `change_password` immediately rejects `principal.mfa_pending` (`401 MFA_REQUIRED`), enforces `aal_level >= 2` and `require_aal2_freshness` (`<= 900s`) whenever `is_admin` or `has_mfa` is true prior to `current_password` oracle checks, and requires active fresh AAL2/WebSudo (`403 REAUTH_REQUIRED` / `403 AAL2_STALE`) when `cred is None` so stale AAL1 SSO sessions cannot plant persistent local passwords.
   - `_enforce_password_change_rate_limit` throttles `current_password` verification under `PASSWORD_CHANGE_VERIFY` (`5` attempts / `900s`, `fail_mode="closed"`, `429 RATE_LIMITED` with `Retry-After`) while preserving `CRYP-02` `KB_AUTH_PEPPER`.
   - `_create_local_credential_no_overwrite` serializes initial credential creation under principal and username transaction advisory locks, returning `409` on conflicts without overwriting existing credentials.

4. **Non-Superuser `FORCE RLS` Test Coverage & QA Packet Line-Range Audit:**
   - `docs/qa/KAN-961/unit-test-results.txt` (`L1-L13`): `216 passed in 202.88s` under `-W error` under non-superuser `kanban_app` (`FORCE RLS`), achieving `98%` on `deps.py`, `97%` on `auth_mfa.py`, `96%` on `auth_webauthn.py`, `96%` on `user_settings.py`, and `96%` `TOTAL`.
   - `docs/qa/KAN-961/build-check.txt` (`L1-L27`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `check_no_dashes --all` all exit `0`.
   - Every `file:Lstart-Lend` citation in `docs/qa/KAN-961/message-to-reality-checker.md` is verified `<= wc -l`.
