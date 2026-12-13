## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/auth_mfa.py` | `L5-L15, L124-L233, L391-L398, L409-L416, L678-L684` | Primary Source |
| `kanban/tests/api/test_sec_auth_008.py` | `L426-L443, L455-L466, L477-L488` | Test |
| `kanban/tests/api/test_sec_auth_009.py` | `L1-L363` | Test |

---

# Verification Proof Packet: KAN-824 (SEC-AUTH-009)

- **Branch:** `fix/KAN-824-mfa-recovery-hardening` (stacked on `fix/KAN-823-mfa-aal2-freshness-lock` at `54823c71`)
- **Ticket:** `KAN-824` (`[SEC-AUTH-009][HIGH] Missing Rate Limiting on TOTP Confirmation Endpoint and Unvalidated enrollment_id Triggering AAL2 Elevation`)

## Requirement-to-Proof Mapping

| Requirement | Implementation Location | Verification Proof |
| :--- | :--- | :--- |
| Enforce `AUTH_MFA_VERIFY` rate limiting at start of `confirm_totp` and `/totp/verify` alias | `kanban/api/v1/auth_mfa.py` (`_get_session_hmac_key`, `_enforce_mfa_verify_rate_limit`, `confirm_totp`, `verify_mfa`): shares `AUTH_MFA_VERIFY` (`5 hits / 300s`) bucket across `confirm_totp` and `verify_mfa` and returns `429 RATE_LIMITED` with `Retry-After` before `TotpService.confirm()` | `kanban/tests/api/test_sec_auth_009.py`: `test_confirm_totp_rate_limit_and_boundary_threshold`, `test_mode_parity_hmac_fallback_and_shared_verify_bucket` (`4 passed in 35.15s`, `-q -W error`) |
| Bind and cryptographically verify `body.enrollment_id` against active `mfa_pending` session and pending TOTP record before confirmation, AAL2 elevation, or recovery-code regeneration | `kanban/api/v1/auth_mfa.py` (`_raise_invalid_enrollment_id`, `_validate_enrollment_id_binding`, `confirm_totp`): enforces valid UUID syntax (`<= 64` chars), constant-time `hmac.compare_digest` equality against `principal.session_id`, `mfa_pending == True` & `aal_level < 2`, plus live DB verification via `kb_auth.session_get_metadata` (`aal_level < 2`, not revoked) and `kb_auth.totp_get_pending` before calling `service.confirm()`; fails closed with `403 INVALID_ENROLLMENT_ID` | `test_unvalidated_enrollment_id_rejected_before_confirm` (forged string, empty/whitespace, wrong UUID, non-pending session, `session_id=None`, oversized, revoked session, and no pending TOTP all rejected `403 INVALID_ENROLLMENT_ID` with 0 TOTP/recovery mutations) & `test_positive_confirm_without_and_with_bound_enrollment_id` |
| Align `KAN-823` unit test mock with `KAN-824` rate-limiter and `mfa_pending` + `enrollment_id` contract | `kanban/tests/api/test_sec_auth_008.py` (`test_confirm_enrollment_id_and_recovery_fallback`): supplies `mfa_pending=True`, `enrollment_id=str(principal.session_id)`, `session_hmac_key=b"s"*32`, and mock `rate_limiter` | `kanban/tests/api/test_sec_auth_008.py` passes `7/7` inside 8-suite regression (`72 passed in 308.82s`) |

## Verification Summary

- **Target suite (`-q -W error`):** `kanban/tests/api/test_sec_auth_009.py` -> `4 passed in 35.15s`, `0` warnings.
- **Full regression + branch coverage (`72 passed in 308.82s`, 8 suites):**
  - `kanban/api/v1/auth_mfa.py`: `97%` (`322` stmts, `6` miss, `100` branches, `7` partial)
  - `kanban/tests/api/test_sec_auth_008.py`: `100%` (`205` stmts, `0` miss, `8` branches, `0` partial)
  - `kanban/tests/api/test_sec_auth_009.py`: `100%` (`167` stmts, `0` miss, `12` branches, `0` partial)
  - Total: `98%`
- **Static Gates (all exit `0`):** `ruff check .`, `ruff format --check .` (4050 files), `mypy` (3 files), `lint-imports` (1473 files, 2 kept / 0 broken), `python -m scripts.check_no_dashes --all`.
- **Proof Artifacts (`docs/qa/KAN-824/`):** `git-diff.patch` (diffed strictly against `fix/KAN-823-mfa-aal2-freshness-lock`), `unit-test-results.txt`, `coverage-report.txt`, `static-gates.txt`, `build-check.txt`, `contract-sample.json`, `message-to-reality-checker.md`, `changed-files-manifest.txt`.
