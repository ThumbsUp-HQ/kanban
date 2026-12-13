## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/auth/identity_service.py` | `L534-L541` | Primary Source |
| `kanban/auth/oidc/flow.py` | `L65-L94, L664-L672, L752-L762, L778-L795` | Primary Source |
| `kanban/tests/api/test_sec_auth_011.py` | `L1-L796` | Test |

---

# Reality-Checker Forensic Proof Packet: KAN-704 (SEC-AUTH-011)

- **Ticket:** `KAN-704` (`[SEC-AUTH-011][HIGH] Unverified GitHub Emails Forced to email_verified=True and String 'false' Coerced to True in OIDC/OAuth2 Callback`, CWE-287)
- **Branch:** `fix/KAN-704-oidc-email-verified-bool` (branched cleanly from `fix/KAN-690-oidc-aal-mfa-pending` / `a3154676`)
- **Diff Scoping:** `docs/qa/KAN-704/git-diff.patch` is generated strictly against `fix/KAN-690-oidc-aal-mfa-pending` and contains only `KAN-704` hunks (`kanban/auth/oidc/flow.py`, `kanban/auth/identity_service.py`, `kanban/tests/api/test_sec_auth_011.py`).

## Requirement-to-Proof Mapping

1. **Strict boolean parsing of `email_verified` claims (no string `'false'`/`'0'`/`'true'` coercion):**
   - Implementation: `kanban/auth/oidc/flow.py` lines 68-70 (`_parse_email_verified_claim`), wired into OIDC ID token claim extraction at lines 667-669 and OAuth2 userinfo extraction at lines 755-757.
   - Behavior: Accepts strictly `value is True` (`bool` `True`), rejecting `'false'`, `'False'`, `'0'`, `'true'`, `1`, `0`, `['true']`, `{'v': True}`, and `None` as `False`.
   - Verification: `kanban/tests/api/test_sec_auth_011.py::test_exploit_and_bypass_closure` (FakeIdP OIDC ID tokens + OAuth2 userinfo with spoofed values rejected with `403 EMAIL_NOT_VERIFIED`) and `test_environment_and_mode_compatibility`.

2. **GitHub `/user/emails` verified-only selection & removal of unconditional `email_verified = True`:**
   - Implementation: `kanban/auth/oidc/flow.py` lines 73-90 (`_select_verified_github_email`) and lines 780-792 (`OidcFlow.callback` GitHub email handling).
   - Behavior: Iterates `/user/emails` selecting primary+verified (`primary is True` and `verified is True`), falling back only to a verified secondary entry (`verified is True`). Never selects unverified `emails_data[0]`. Sets `email_verified = True` ONLY when `_select_verified_github_email` returns a verified address; when no verified address exists (including empty `[]`, unverified-only lists, or HTTP/network errors), synthesizes `{login}@users.noreply.github.com` with `email_verified = False`. Public `/user` `email` without `email_verified=True` stays `email_verified = False`.
   - Verification: `kanban/tests/api/test_sec_auth_011.py::test_authorized_happy_path_non_regression`, `test_exploit_and_bypass_closure`, `test_resource_and_boundary_limits`.

3. **Defense-in-depth strict `is True` check in `DatabaseIdentityResolver._validate_assertion_email`:**
   - Implementation: `kanban/auth/identity_service.py` line 538 (`if not assertion.email or assertion.email_verified is not True:`), matching `_matches_allowlist_entry` at line 101 (`assertion.email_verified is True`).
   - Behavior: Even if a truthy non-bool `email_verified` object reaches `ExternalIdentityAssertion`, `_validate_assertion_email` fails closed with `403 EMAIL_NOT_VERIFIED` and `_evaluate_card_access` refuses email allowlist matching.
   - Verification: `kanban/tests/api/test_sec_auth_011.py::test_exploit_and_bypass_closure`.

## Test & Static Gate Verification

- **Isolated `SEC-AUTH-011` Test Run (`-q -W error`):** `4 passed in 1.01s`, 0 warnings (`kanban/tests/api/test_sec_auth_011.py`).
- **Full Auth Regression + Security Suite (`-q`):** `375 passed` across `test_sec_auth_011.py`, `kanban/tests/auth/`, `test_sec_auth_005.py`, and `test_sec_auth_006.py`.
- **Branch + Statement Coverage:**
  - `kanban/auth/oidc/flow.py`: `98%` (382 statements, 2 missed, 132 branches, 8 partial)
  - `kanban/auth/identity_service.py`: `98%` (378 statements, 1 missed, 152 branches, 10 partial)
  - `kanban/tests/api/test_sec_auth_011.py`: `98%` (246 statements, 2 missed, 14 branches, 2 partial)
  - Combined: `98%` (minimum required: `95%`)
- **Static Gates (`docs/qa/KAN-704/build-or-typecheck.txt`):**
  - `ruff check .`: passed (0 errors)
  - `ruff format --check .`: `3794 files already formatted`
  - `mypy`: `Success: no issues found in 1585 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken`
  - `python -m scripts.check_no_dashes --all`: `EXIT_CODE=0`
