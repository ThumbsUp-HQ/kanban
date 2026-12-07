# API Specialist Review - KAN-823 (SEC-AUTH-008)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-823` (`[SEC-AUTH-008][HIGH] Stale AAL2 Factor Overwrite in enroll_totp and Concurrent Last-Factor Deletion Race for Admins`)
- **Commit Reviewed:** `64d06123` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/api/v1/auth_mfa.py`
- `kanban/auth/mfa/webauthn.py`
- `docs/qa/KAN-823/git-diff.patch`
- `docs/qa/KAN-823/message-to-reality-checker.md`

## Evaluation
1. **Fresh AAL2 Enforcement on Active TOTP Overwrite (`kanban/api/v1/auth_mfa.py`):**
   - `_assert_fresh_aal2_for_totp_overwrite()` is invoked in both `enroll_totp()` and `confirm_totp()`, preventing stale AAL2 sessions from initiating or completing active TOTP rotation (closing both direct overwrite and enroll-to-confirm TOCTOU).
   - Preserves initial `mfa_pending`/AAL1 enrollment when `has_active` is False, retains `403 AAL2_REQUIRED` for pending/AAL1 overwrite attempts, and rejects missing or expired (`> 900s`) `aal2_verified_at` with canonical RFC 7807 `403 AAL2_STALE` populated with `methods` and `preferred_method` via `_enrolled_methods_from_session()`.
2. **Per-Principal Advisory Lock Serialization on MFA Factor Deletion (`auth_mfa.py` & `webauthn.py`):**
   - Both `delete_totp()` and `WebauthnService.delete_credential()` acquire `SELECT pg_advisory_xact_lock(hashtext(:lock_key))` with the shared key `f"mfa_factor_delete:{principal_id}"` prior to checking `kb_auth.mfa_status(:p_id)` and deleting the factor, serializing concurrent cross-endpoint admin deletions so at least one active MFA factor is guaranteed to remain (`[200, 409 LAST_FACTOR]`).
3. **Verification & Quality Gates:**
   - `7 passed in 41.13s` (`test_sec_auth_008.py -q -W error`), `95 passed` across 9 MFA/WebAuthn/settings regression suites; coverage: `auth_mfa.py` 97%, `webauthn.py` 96%, `test_sec_auth_008.py` 100% (combined 97%); all static gates clean.
