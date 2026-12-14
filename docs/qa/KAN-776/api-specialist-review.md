# API Specialist Gate Review: KAN-776 (`SEC-AUTH-016` / `CWE-287`)

- **Ticket:** `KAN-776` - `[SEC-AUTH-016][MEDIUM] WebAuthn Registration and Second-Factor Authentication Hardcode require_user_verification=False` (`CWE-287`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Merged `main` Commit:** `cc8efdc43e7d5cdc8eedd772295bfefad027f727` (builder commit `68f3beaba4d2e198e28429e1b1ddebd4f017afd4`)
- **Verdict:** **APPROVED**

---

## 1. Scope & Artifacts Audited Directly From Disk

1. `kanban/auth/mfa/webauthn.py` (`lines 1-870`)
2. `kanban/api/v1/auth_webauthn.py` (`lines 1-994`)
3. `kanban/settings.py` (`lines 1-398`)
4. `kanban/tests/api/test_sec_auth_016.py` (`lines 1-1219`)
5. `docs/qa/KAN-776/git-diff.patch`, `docs/qa/KAN-776/unit-test-results.txt`, and `docs/qa/KAN-776/contract-sample.json`

---

## 2. Fail-Closed Security Verification (`SEC-AUTH-016` / `CWE-287`)

1. **Secure-by-Default User Verification (`UV`) on `WebauthnService`:** `registration_options` and `authentication_options` default `user_verification=UserVerificationRequirement.REQUIRED`, and `verify_registration` and `verify_authentication` default `require_user_verification=True` with defense-in-depth post-verification `verified.user_verified` checks and single-use challenge consumption prior to verification. `rp.name == "👍kanban"` and `URI-04` ASCII `rp.id` are preserved intact.
2. **Unconditional Admin Role UV Enforcement, Policy Toggle & Post-Enrollment Role Promotion:** `_is_admin_principal` and `_resolve_uv_policy` enforce `UV=REQUIRED` across `SERVER_ADMIN`, `WORKSPACE_ADMIN`, and `PROJECT_ADMIN` (direct and group-inherited, failing closed to `True` on DB error) on both registration and 2FA step-up (immediately revoking UP-only step-up on post-enrollment admin promotion), while `KB_WEBAUTHN_ALLOW_NON_ADMIN_UP_ONLY` allows global UV enforcement for non-admins as well.
3. **First-Enrollment Advisory Lock Serialization:** `SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))` in `register_verify` serializes concurrent first-enrollment recovery-code minting per principal.

---

## 3. Wire Contract, Test Suite & Branch Coverage Verification

- **Wire Contract:** 100% route, alias, W3C WebAuthn JSON option, session/CSRF cookie rotation, and `401 MFA_INVALID` RFC 7807 compatibility preserved.
- **Tests:** **70 passed in 69.54s (`EXIT=0`, 0 failures, 0 warnings)**.
- **Coverage (`>=95%` across all 3 touched modules):** `kanban/api/v1/auth_webauthn.py` **96%**, `kanban/auth/mfa/webauthn.py` **96%**, `kanban/settings.py` **96%** (combined **96%**).

---

## 4. Final Gate Decision

**APPROVED** at commit `cc8efdc43e7d5cdc8eedd772295bfefad027f727`.
