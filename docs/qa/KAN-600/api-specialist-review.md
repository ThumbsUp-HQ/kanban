# API & Backend Specialist Forensic Audit: `KAN-600` (`[KB-AUTH-PASSKEY-AUTO-JUMP-AND-REALTIME-CHIP]`)

- **Ticket:** `KAN-600`
- **Audited Commit (`main`):** `bdc6a83163720d12c8a12aa04e548863f473aa4d`
- **Reviewer:** `backend-architect` (Read-Only Specialist Subagent)
- **Scope:** Database migration `p6_33_webauthn_discoverable_login` & ORM parity, `SECURITY DEFINER` challenge/principal helpers (`kb_auth.passkey_login_*`), WebAuthn 1st-factor discoverable Passkey ceremony (`POST /api/v1/auth/webauthn/login/options` & `POST /api/v1/auth/webauthn/login/verify`), atomic single-use challenge consumption across transaction boundaries, OpenAPI security/rate-limit contract (`openapi_builder.py`), CSRF/session issuance (`AAL2`), and repository CI parity gates.

---

## 1. Evidence & Artifact Verification

1. **Diff, Coverage & Build Logs:**
   - Verified regenerated `docs/qa/KAN-600/git-diff.patch`, `docs/qa/KAN-600/unit-test-results.txt` (`74 passed` in backend Pytest with `95%` aggregate coverage across `auth_webauthn.py` `96%`, `webauthn.py` `96%`, `csrf.py` `91%`, and `openapi_builder.py` `96%`; `138 passed` across `7` Vitest suites with `98.58%` statement / `95.72%` branch coverage), and `docs/qa/KAN-600/build-check.txt` (`96` valid migrations with single head `p6_33_webauthn_discoverable_login`, Ruff, Mypy, Import-Linter, `tsc -b`, `eslint --max-warnings 0`, `vite build`, and `pnpm check:api` schema sync passing with zero diff).
2. **Database Schema, `SECURITY DEFINER` Helpers & ORM Parity:**
   - Inspected `database/migrations/versions/p6_33_webauthn_discoverable_login.py`, `database/migrations/sql/p6_33_webauthn_discoverable_login.up.sql`, `database/migrations/sql/p6_33_webauthn_discoverable_login.down.sql`, and `database/models/auth.py`:
     - `webauthn_challenges.session_id` nullability is strictly scoped to unauthenticated discoverable login via `CHECK ((purpose = 'login' AND session_id IS NULL) OR (purpose IN ('register', 'authenticate') AND session_id IS NOT NULL))`, preserving `NOT NULL` session binding for `register` and `authenticate`.
     - Partial index `webauthn_challenges_login_challenge_idx` (`WHERE purpose = 'login' AND consumed_at IS NULL`) keeps challenge lookup sub-millisecond.
     - `kb_auth.passkey_login_challenge_create`, `kb_auth.passkey_login_challenge_consume`, and `kb_auth.passkey_login_principal_info` are owned by `kb_auth_owner`, run `SECURITY DEFINER` with `SET search_path = pg_catalog, public`, clamp TTL bounds (`30..300` seconds, default `180`), `REVOKE ALL ... FROM PUBLIC`, and grant `EXECUTE` strictly to `kanban_app`.
     - `kb_auth.passkey_login_principal_info` projects only minimal non-sensitive columns (`kind`, `disabled_at`, `default_workspace_id`) with deterministic workspace membership resolution and zero cross-tenant secret or enumeration leakage.
     - Downgrade script cleanly purges `purpose = 'login'` rows, drops the helpers/index, and restores `session_id SET NOT NULL` and the two-purpose constraint.
     - SQLAlchemy model `WebauthnChallenge.session_id` maintains exact ORM parity (`test_orm_schema_parity` passed).
3. **WebAuthn 1st-Factor Ceremony, RP Identity, Rate Limiting & Session Issuance:**
   - Inspected `kanban/auth/mfa/webauthn.py`, `kanban/api/v1/auth_webauthn.py`, `kanban/auth/sessions/csrf.py`, `kanban/web/src/features/auth/authApi.ts`, and `kanban/ops/openapi_builder.py`:
     - **RP Display & Strict ASCII `rp.id` (`URI-04`):** `WebauthnService.__init__` defaults `rp_name = "👍kanban"` and rejects empty or non-ASCII `rp_id` values (`ValueError("WebAuthn rp_id must be a non-empty strict ASCII FQDN")`).
     - **Discoverable Options (`POST /api/v1/auth/webauthn/login/options`):** `WebauthnService.login_options` generates a 32-byte CSPRNG challenge (`LOGIN_CHALLENGE_TTL_SECONDS = 180`), `allow_credentials=[]`, and `user_verification=UserVerificationRequirement.REQUIRED`.
     - **Committed Single-Use Challenge Consumption (`POST /api/v1/auth/webauthn/login/verify`):** `login_verify` executes `WebauthnService.consume_login_challenge` inside its own dedicated `async with session_factory.session(anon_ctx) as challenge_session:` transaction **before** running `verify_login`. `consumed_at` is permanently committed in PostgreSQL even when subsequent cryptographic, `uv=true`, principal lockout, or rate-limit checks raise `ProblemException`, verified by `test_kan600_discoverable_passkey_login_consumes_challenge_even_on_failed_verify`.
     - **User Verification (`uv=true`), Clone Detection & Active Human Principal Checks:** `_verify_credential_assertion` enforces `require_user_verification=True` plus explicit `verified.user_verified` verification (`401 MFA_INVALID` on `uv=False`), commits `suspect_clone_at` + `WEBAUTHN_SIGN_COUNT_REGRESSION` on sign-count regressions before raising `401 MFA_INVALID`, and rejects disabled or non-`USER` principals via `_resolve_active_principal_workspace` (`403 ACCOUNT_DISABLED`).
     - **Rate Limiting, CSRF Pre-Session Parity & `AAL2` Session Issuance:** Both endpoints enforce `AUTH_LOGIN_IP` and `AUTH_LOGIN_ACCOUNT` (resetting the account bucket upon valid signature verification), support `PRE_SESSION_ID` CSRF fallback parity alongside `/api/v1/auth/local/login` (`test_csrf.py`), revoke any `existing_cookie` session to prevent session fixation, and establish a full `aal_level=2, mfa_pending=False` session with rotated CSRF cookie.
     - **OpenAPI & Codebase Metrics Parity:** `openapi_builder.py` classifies `/api/v1/auth/webauthn/login/` as public (`security: []`) with `429` rate-limit responses, `authApi.ts` consumes the strongly typed generated OpenAPI client paths without casts, and `README.md` + `test_feature_comparison_parity.py` match live counts (`97` models, `96` Alembic single-head migrations, `309` paths, `414` operations, `411` schemas).

---

## 2. Delta Verification Summary

- **Blocker 1 Resolved:** `README.md` and `test_feature_comparison_parity.py` accurately reflect `96` Alembic single-head migrations, `309` OpenAPI paths, and `414` operations, and `pnpm check:api` generated OpenAPI TypeScript definitions cleanly without `as never` casts.
- **Blocker 2 Resolved:** `WebauthnService.consume_login_challenge` commits in an isolated `RLSSessionFactory` transaction prior to assertion verification, preventing transaction rollback from un-consuming single-use challenges on failed assertions, backed by `test_kan600_discoverable_passkey_login_consumes_challenge_even_on_failed_verify`.
- **CSRF Fallback Hardening Resolved:** `CsrfMiddleware._validate_double_submit` includes `/api/v1/auth/webauthn/login/options` and `/api/v1/auth/webauthn/login/verify` with regression coverage in `test_csrf.py`.

Verdict: APPROVED
