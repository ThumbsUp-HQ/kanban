# KAN-914 Verification Handoff

Ticket: `KAN-914` (`[KB-AUDIT-SEC-AUTH-03]`)
Base commit: `1f4a241c`

## Summary of Changes

1. **Strong `If-Match` Enforcement (`kanban/workflows/engine.py`):** Rejected weak `W/` and `w/` `If-Match` headers in `TransitionEngine.execute_transition` with `ProblemException(code="PRECONDITION_FAILED", status=412)` per RFC 9110 Section 13.1.1 instead of stripping `W/`. Coordinator (`#234`) approved updating `kanban/tests/workflows/test_transition_engine.py:1254-1270` from asserting `200` on `W/"{desc_sha}"` to asserting `412 PRECONDITION_FAILED` on weak `W/` and `200` on strong `"{desc_sha}"` as an intentional RFC 9110 Section 13.1.1 contract update.
2. **Fail-Closed MFA & WebAuthn Key Custody (`kanban/api/v1/auth_mfa.py`, `kanban/api/v1/auth_webauthn.py`):** Removed hardcoded symmetric key fallbacks (`b"k" * 32`, `b"p" * 32`, `b"s" * 32`, `b"\x00" * 32`). `_get_kek_provider`, `_get_auth_pepper`, and `_get_session_hmac_key` now fail closed with `KeyMaterialError` when unconfigured, and `auth_webauthn._get_session_hmac_key` delegates to `auth_mfa._get_session_hmac_key`. Updated existing fallback assertions in `test_sec_auth_008.py`, `test_sec_auth_009.py`, and `test_sec_auth_020.py` to assert `KeyMaterialError`.
3. **Group-Granted Admin `LAST_FACTOR` Enforcement (`kanban/api/v1/auth_mfa.py`, `kanban/api/v1/auth_webauthn.py`):** Added shared `_has_admin_role_binding` checking `(principal_id = :p_id OR principal_id = ANY(app_effective_principal_set()))` for `delete_totp` and `delete_credential` so group-granted admins cannot bypass `409 LAST_FACTOR`.
4. **Setup Token Regex Anchoring (`kanban/auth/setup.py`):** Updated `SETUP_TOKEN_REGEX` from `^...$` to `\Akb_setup_[A-Za-z0-9_-]{43}\Z` so trailing newlines cannot match.

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `kanban/workflows/engine.py` | `#L377-L408` | Reject weak `W/` / `w/` `If-Match` headers with `412 PRECONDITION_FAILED` |
| `kanban/api/v1/auth_mfa.py` | `#L75-L165`, `#L166-L196`, `#L672-L708` | Fail-closed KEK/pepper/HMAC resolvers, `_has_admin_role_binding`, and `delete_totp` guard |
| `kanban/api/v1/auth_webauthn.py` | `#L24-L32`, `#L180-L195`, `#L1101-L1139` | Delegate `_get_session_hmac_key` and enforce group-admin `LAST_FACTOR` in `delete_credential` |
| `kanban/auth/setup.py` | `#L38-L47` | Anchor `SETUP_TOKEN_REGEX` with `\A...\Z` against trailing newlines |
| `kanban/tests/workflows/test_if_match_strong_etag.py` | `#L24-L115` | Weak `W/`/`w/` `412` rejection and strong/omitted `If-Match` `200` tests |
| `kanban/tests/api/test_auth_mfa_fail_closed.py` | `#L56-L148`, `#L150-L220`, `#L252-L343` | Fail-closed key custody, `\A...\Z` setup regex, and PG group-admin `LAST_FACTOR` tests |
