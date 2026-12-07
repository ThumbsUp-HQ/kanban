# API Specialist Review - KAN-824 (SEC-AUTH-009)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Commit Reviewed:** `66bdd494` (`main`)
- **Ticket:** `KAN-824` (`SEC-AUTH-009` - Missing Rate Limiting on TOTP Confirmation Endpoint and Unvalidated `enrollment_id` Triggering AAL2 Elevation)
- **Verdict:** **APPROVED**

## Scope & Contract Verification
1. **Shared `AUTH_MFA_VERIFY` Rate Limiting (`kanban/api/v1/auth_mfa.py`):**
   - Extracted `_get_session_hmac_key` and `_enforce_mfa_verify_rate_limit`, invoked at the start of both `confirm_totp` (covering `/api/v1/auth/mfa/totp/confirm` and `/totp/verify` alias) and `verify_mfa` before any TOTP or recovery verification occurs.
   - Enforces the `AUTH_MFA_VERIFY` (`5 hits / 300s`) policy across the shared principal bucket and returns RFC 7807 `429 RATE_LIMITED` with `Retry-After` header.
2. **Cryptographic & Database Binding of `enrollment_id` (`_validate_enrollment_id_binding`):**
   - When `body.enrollment_id` is supplied to `confirm_totp`, validates non-empty trimmed length (`<= 64`), strict UUID parsing, constant-time `hmac.compare_digest(enrollment_uuid.bytes, principal.session_id.bytes)`, `principal.mfa_pending == True`, and `principal.aal_level < AAL2_ELEVATED_LEVEL`.
   - Performs live DB checks via `kb_auth.session_get_metadata(:sid)` (session exists, unrevoked, `aal_level < 2`) and `kb_auth.totp_get_pending(:p_id)` (active pending TOTP factor exists) prior to `TotpService.confirm()`, failing closed with RFC 7807 `403 INVALID_ENROLLMENT_ID` and zero TOTP activation, AAL2 elevation, or recovery-code mutations on any mismatch.
3. **Verification Proof (`docs/qa/KAN-824/`):**
   - `test_sec_auth_009.py`: `4 passed in 35.15s` (`0` warnings); 8-suite regression (including aligned `test_sec_auth_008.py` `7/7`): `72 passed in 308.82s`; coverage: `kanban/api/v1/auth_mfa.py` `97%`, combined `98%`. All static gates (`ruff`, `mypy`, `lint-imports`, `check_no_dashes`) exit `0`.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-824/api-specialist-review.md`.
