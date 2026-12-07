# API Specialist Review - KAN-690

- **Ticket:** `KAN-690` - `[SEC-AUTH-006][CRITICAL] OIDC/OAuth2 Callback Unconditionally Issues AAL2 Sessions with mfa_pending=False, Bypassing Enrolled MFA and AAL2 Step-Up`
- **Commit:** Merged on `main` (`9dea14da`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

This change closes `SEC-AUTH-006` (`CWE-287`) across `kanban/auth/identity_service.py`, `kanban/auth/oidc/flow.py`, and `kanban/auth/ldap/router.py`. OIDC/OAuth2 callbacks now honor `resolved_login.aal_level` and `resolved_login.mfa_pending` instead of hardcoding `aal_level=2, mfa_pending=False`; non-admin users with enrolled local TOTP or WebAuthn factors are required to step up; and both OIDC and LDAP login paths revoke any pre-existing session cookie to prevent session fixation.

## Technical Audit

### 1. Local MFA Enrollment Check for Non-Admin Bound Principals
- **File:** `kanban/auth/identity_service.py` (`DatabaseIdentityResolver._resolve_bound_login`)
- **Verified Implementation:**
  - When `not is_admin`, queries `SELECT * FROM kb_auth.mfa_status(:p_id)` and computes `has_enrolled_mfa = bool(has_active_totp) or int(webauthn_credential_count or 0) > 0`.
  - Returns `ResolvedLogin(principal_id=..., workspace_id=..., aal_level=1, mfa_pending=is_admin or has_enrolled_mfa)` so AAL1 non-admin users without local MFA sign in seamlessly while admins and MFA-enrolled users must complete local MFA step-up via `/login/mfa`.

### 2. OIDC Callback & LDAP Session Fixation Closure
- **Files:** `kanban/auth/oidc/flow.py` (`OidcFlow.callback`), `kanban/auth/ldap/router.py` (`_handle_ldap_login`)
- **Verified Implementation:**
  - `OidcFlow.callback` passes `aal_level=resolved_login.aal_level`, `mfa_pending=resolved_login.mfa_pending`, and `existing_cookie=extract_session_cookie(request.headers.get("cookie"))` (when `request is not None`) into `self._session_service.create_after_login(...)`.
  - `_handle_ldap_login` extracts `existing_cookie = extract_session_cookie(request.headers.get("cookie"))` and passes it into `session_service.create_after_login(...)`.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-690/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_auth_006.py` (`-q -W error`): **4 passed in 0.81s**.
  - `test_sec_auth_006.py` + full `kanban/tests/auth/` regression suite: **375 passed in 58.35s**.
- **Code Coverage (`docs/qa/KAN-690/unit-test-results.txt`):**
  - `kanban/auth/identity_service.py`: `378` stmts (`1` miss), `152` branches (`10` partial) -> **98%**.
  - `kanban/auth/ldap/router.py`: `166` stmts (`0` miss), `42` branches (`2` partial) -> **99%**.
  - `kanban/auth/oidc/flow.py`: `369` stmts (`4` miss), `126` branches (`9` partial) -> **97%**.
  - `kanban/tests/api/test_sec_auth_006.py`: `231` stmts, `10` branches -> **100%**.
  - Combined total: `1144` stmts, `330` branches -> **98%**.
- **Static & Quality Gates (`docs/qa/KAN-690/build-check.txt`):**
  - `ruff check .`, `ruff format --check .` (`3792` files), `mypy` (`1584` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`: all clean.

## Final Verdict

**APPROVED** - `SEC-AUTH-006` (`KAN-690`) is cleanly closed with zero wire regressions, `97%-99%` coverage, and clean static gates.
