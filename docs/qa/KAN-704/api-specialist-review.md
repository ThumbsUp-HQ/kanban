# API Specialist Review - KAN-704

- **Ticket:** `KAN-704` - `[SEC-AUTH-011][HIGH] Unverified GitHub Emails Forced to email_verified=True and String 'false' Coerced to True in OIDC/OAuth2 Callback`
- **Commit:** Merged on `main` (`9dea14da`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

This change closes `SEC-AUTH-011` (`CWE-287`) across `kanban/auth/oidc/flow.py` and `kanban/auth/identity_service.py`. `email_verified` claims are now parsed strictly against boolean `True` (eliminating `bool("false") -> True` coercion), GitHub `/user/emails` selection strictly requires `em_item.get("verified") is True` and leaves unverified noreply fallbacks at `email_verified=False`, and `DatabaseIdentityResolver._validate_assertion_email` enforces `assertion.email_verified is True`.

## Technical Audit

### 1. Strict Boolean `email_verified` & Verified-Only GitHub Email Selection
- **File:** `kanban/auth/oidc/flow.py` (`_parse_email_verified_claim`, `_select_verified_github_email`, `OidcFlow.callback`)
- **Verified Implementation:**
  - `_parse_email_verified_claim(value: object) -> bool` returns `value is True`, rejecting string `"false"`, `"true"`, `"0"`, integers (`1`), and non-bool containers. Applied to both ID token claims and OAuth2 userinfo responses.
  - `_select_verified_github_email(emails_data: object) -> str | None` iterates only dict items where `em_item.get("verified") is True` and `email` is a non-empty string, preferring `primary is True` and falling back to a verified secondary address. Never selects unverified `emails_data[0]`.
  - When `/user/emails` yields no verified address, the `{login}@users.noreply.github.com` fallback sets `email_verified = False` (replacing the prior unconditional `email_verified = True`).

### 2. Strict Identity Service Email Verification Check
- **File:** `kanban/auth/identity_service.py` (`DatabaseIdentityResolver._validate_assertion_email`)
- **Verified Implementation:**
  - Tightens validation to `if not assertion.email or assertion.email_verified is not True:`, raising `403 EMAIL_NOT_VERIFIED` for any missing or non-boolean-True verification state.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-704/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_auth_011.py` (`-W error`): **4 passed in 1.01s**.
  - Full `kanban/tests/auth/` + `test_sec_auth_011.py` regression suite: **375 passed in 107.91s**.
- **Code Coverage (`docs/qa/KAN-704/unit-test-results.txt`):**
  - `kanban/auth/identity_service.py`: `378` stmts (`1` miss), `152` branches (`10` partial) -> **98%**.
  - `kanban/auth/oidc/flow.py`: `382` stmts (`2` miss), `132` branches (`8` partial) -> **98%**.
  - `kanban/tests/api/test_sec_auth_011.py`: `246` stmts (`2` miss), `14` branches (`2` partial) -> **98%**.
  - Combined total: `1006` stmts, `298` branches -> **98%**.
- **Static & Quality Gates (`docs/qa/KAN-704/build-check.txt`, `EXIT_CODE=0`):**
  - `ruff check .`, `ruff format --check .` (`3794` files), `mypy` (`1585` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes`: all clean.

## Final Verdict

**APPROVED** - `SEC-AUTH-011` (`KAN-704`) is closed fail-closed with `98%` coverage and clean static gates.
