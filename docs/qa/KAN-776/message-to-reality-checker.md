## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/auth/mfa/webauthn.py` | `L197-L345, L400-L445, L740-L790` | Primary Source |
| `kanban/api/v1/auth_webauthn.py` | `L15-L20, L259-L318, L435-L455, L510-L535, L605-L620, L680-L695` | Primary Source |
| `kanban/settings.py` | `L100-L115` | Primary Source |
| `kanban/tests/auth/test_webauthn.py` | `L470-L525` | Updated Regression Test |
| `kanban/tests/api/test_sec_auth_016.py` | `L1-L1219` | Test |

---

# Verification Proof Packet: KAN-776 (SEC-AUTH-016)

- **Branch:** `fix/KAN-776-sec` (branched from `d98b092d`)
- **Ticket:** `KAN-776` (`[SEC-AUTH-016][MEDIUM] WebAuthn Registration and Second-Factor Authentication Hardcode require_user_verification=False`, `CWE-287`)

## Requirement-to-Proof Mapping

| Requirement | Implementation Location | Verification Proof |
| :--- | :--- | :--- |
| Default `UserVerificationRequirement.REQUIRED` and `require_user_verification=True` in `WebauthnService` | `kanban/auth/mfa/webauthn.py`: `registration_options` (`user_verification=UserVerificationRequirement.REQUIRED`), `verify_registration` (`require_user_verification=True` plus defense-in-depth `if require_user_verification and not getattr(verified, "user_verified", False)`), `authentication_options` (`user_verification=UserVerificationRequirement.REQUIRED`), and `verify_authentication` (`require_user_verification=True` matching `verify_login`) | `kanban/tests/api/test_sec_auth_016.py`: `test_sec_auth_016_positive_lifecycle_and_dto_parity`, `test_sec_auth_016_admin_uv_false_rejected_across_admin_roles`, `test_sec_auth_016_settings_toggle_and_defense_in_depth`, and `kanban/tests/auth/test_webauthn.py::test_case_4_security_uv_missing` |
| Role-aware UV policy + global toggle preserving non-admin `KAN-24` U2F compatibility | `kanban/settings.py` (`webauthn_allow_non_admin_up_only: bool = True`, env `KB_WEBAUTHN_ALLOW_NON_ADMIN_UP_ONLY`) and `kanban/api/v1/auth_webauthn.py` (`_is_admin_principal`, `_resolve_uv_policy`, `register_options`, `register_verify`, `authenticate_options`, `authenticate_verify`): enforces `REQUIRED` / `require_user_verification=True` for `SERVER_ADMIN`, `WORKSPACE_ADMIN`, `PROJECT_ADMIN`, when `webauthn_allow_non_admin_up_only=False`, or fail-closed on lookup errors; preserves `PREFERRED` / `False` only for non-admin `WORKSPACE_MEMBER` when enabled | `test_sec_auth_016_admin_uv_false_rejected_across_admin_roles[SERVER_ADMIN/WORKSPACE_ADMIN/PROJECT_ADMIN]`, `test_sec_auth_016_role_promotion_revokes_up_only_stepup`, `test_sec_auth_016_settings_toggle_and_defense_in_depth`, `test_sec_auth_016_mode_parity_standalone_production_and_challenge_consume`, and untouched `test_kan24_fido2_enrollment_and_guards.py` |
| Serialize first-enrollment check and recovery-code generation per principal | `kanban/api/v1/auth_webauthn.py` (`register_verify`): acquires `SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))` keyed by `"webauthn_first_enroll:" + str(principal.principal_id)` before `_assert_can_register` and `RecoveryCodeService.regenerate_codes` | `test_sec_auth_016_concurrent_first_enrollment_lock_and_rls_bounds` (`asyncio.gather` concurrent `mfa_pending` race yields `[200, 403 AAL2_REQUIRED]`; concurrent AAL2 0-factor race mints `recovery_codes` strictly once without overwrite under `kanban_app` non-bypass RLS) |

## Verification Summary

- **Pytest + Branch Coverage (`-W error`, `EXIT=0`):** `70 passed in 69.54s` across `test_sec_auth_016.py` (8 passed), `test_webauthn.py` (19 passed), `test_kan24_fido2_enrollment_and_guards.py` (8 passed), `test_setup_claim.py` (13 passed), `test_app.py` (11 passed), and `test_storage_and_url_contracts.py` (11 passed).
  - `kanban/api/v1/auth_webauthn.py`: `96%` (`373` stmts, `8` miss, `106` branches, `8` partial)
  - `kanban/auth/mfa/webauthn.py`: `96%` (`246` stmts, `9` miss, `66` branches, `3` partial)
  - `kanban/settings.py`: `96%` (`158` stmts, `4` miss, `60` branches, `5` partial)
  - Combined target total: `96%`
- **Static Gates (all exit `0`):** `ruff check .`, `ruff format --check .` (4262 files), `mypy` (1725 source files), `lint-imports` (1534 files, 2 kept / 0 broken), `python -m scripts.check_no_dashes --all`.
- **Proof Artifacts (`docs/qa/KAN-776/`):** `unit-test-results.txt`, `build-check.txt`, `contract-sample.json`, `message-to-reality-checker.md`, `git-diff.patch`, `changed-files-manifest.txt`.
