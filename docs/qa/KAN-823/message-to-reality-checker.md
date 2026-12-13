## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/auth_mfa.py` | `L8-L14, L20-L26, L242-L328, L347-L354, L407-L418` | Primary Source |
| `kanban/auth/mfa/webauthn.py` | `L809-L818` | Primary Source |
| `kanban/tests/api/test_sec_auth_008.py` | `L1-L482` | Test |

---

# Verification Proof Packet: KAN-823 (SEC-AUTH-008)

- **Branch:** `fix/KAN-823-mfa-aal2-freshness-lock` (branched from `40e445b4`)
- **Ticket:** `KAN-823` (`[SEC-AUTH-008][HIGH] Stale AAL2 Factor Overwrite in enroll_totp and Concurrent Last-Factor Deletion Race for Admins`)

## Requirement-to-Proof Mapping

| Requirement | Implementation Location | Verification Proof |
| :--- | :--- | :--- |
| Enforce fresh AAL2 verification (`aal2_verified_at <= 900s`) when active MFA exists in `enroll_totp` and `confirm_totp` | `kanban/api/v1/auth_mfa.py` (`_enrolled_methods_from_session`, `_assert_fresh_aal2_for_totp_overwrite`, `enroll_totp`, `confirm_totp`): preserves `403 AAL2_REQUIRED` for `mfa_pending` / `aal_level < 2`, rejects missing or expired (`> 900s`) `aal2_verified_at` with `403 AAL2_STALE` (with `methods` and `preferred_method`), and preserves initial `mfa_pending` enrollment when `has_active == False` | `kanban/tests/api/test_sec_auth_008.py`: `test_positive_totp_lifecycle_and_non_last_delete`, `test_stale_aal2_totp_overwrite_closed`, `test_mode_parity_pending_naive_dt_and_helper_branches`, `test_freshness_threshold_bounds_and_multiway_webauthn_race` (`7 passed in 41.13s`, `-q -W error`) |
| Serialize per-principal MFA factor deletions across TOTP and WebAuthn to close `CWE-362` race | `kanban/api/v1/auth_mfa.py` (`delete_totp`) and `kanban/auth/mfa/webauthn.py` (`WebauthnService.delete_credential`): both acquire `SELECT pg_advisory_xact_lock(hashtext(:lock_key))` with shared key `f"mfa_factor_delete:{principal_id}"` prior to `kb_auth.mfa_status(:p_id)` last-factor enforcement and deletion | `test_concurrent_admin_last_factor_deletion_race_closed` (`asyncio.gather` on concurrent `DELETE /totp` + `DELETE /webauthn/credentials/{id}` produces `[200, 409 LAST_FACTOR]` and retains `>= 1` active factor) & `test_freshness_threshold_bounds_and_multiway_webauthn_race` (4-way concurrent race) |
| Preserve existing TOTP, WebAuthn, recovery, and personal settings behavior | `kanban/api/v1/auth_mfa.py`, `kanban/auth/mfa/webauthn.py` | `95 passed in 473.20s` across 9 suites (`test_sec_auth_008.py`, `test_totp_re_enrollment_protection.py`, `test_totp.py`, `test_webauthn.py`, `test_kan24_fido2_enrollment_and_guards.py`, `test_websudo_sliding_aal2.py`, `test_recovery_codes.py`, `test_kan27_targeted_coverage.py`, `test_user_personal_settings.py`) |

## Verification Summary

- **Target suite (`-q -W error`):** `kanban/tests/api/test_sec_auth_008.py` -> `7 passed in 41.13s`, `0` warnings.
- **Full regression + branch coverage (`95 passed in 473.20s`, 9 suites):**
  - `kanban/api/v1/auth_mfa.py`: `97%` (`276` stmts, `6` miss, `82` branches, `6` partial)
  - `kanban/auth/mfa/webauthn.py`: `96%` (`243` stmts, `9` miss, `64` branches, `3` partial)
  - `kanban/tests/api/test_sec_auth_008.py`: `100%` (`202` stmts, `0` miss, `8` branches, `0` partial)
  - Total: `97%`
- **Static Gates (all exit `0`):** `ruff check .`, `ruff format --check .` (4048 files), `mypy` (3 files), `lint-imports` (1472 files, 2 kept / 0 broken), `python -m scripts.check_no_dashes --all`.
- **Proof Artifacts (`docs/qa/KAN-823/`):** `git-diff.patch` (diffed strictly against `40e445b4`), `unit-test-results.txt`, `build-check.txt`, `build-or-typecheck.txt`, `contract-sample.json`, `message-to-reality-checker.md`, `changed-files-manifest.txt`.
