## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/auth/identity_service.py` | `L7-L13, L23-L29, L486-L506, L527-L533` | Primary Source |
| `kanban/auth/ldap/router.py` | `L35-L41, L213-L227` | Primary Source |
| `kanban/auth/oidc/flow.py` | `L40-L46, L864-L886` | Primary Source |

---

# KAN-690 Forensic Proof Packet (SEC-AUTH-006 / CWE-287)

Ticket: KAN-690 (`[SEC-AUTH-006][CRITICAL] OIDC/OAuth2 Callback Unconditionally Issues AAL2 Sessions with mfa_pending=False, Bypassing Enrolled MFA and AAL2 Step-Up`)
Branch: `fix/KAN-690-oidc-aal-mfa-pending` (branched directly from `fix/KAN-689-idp-ldap-admin-allowlist`)

## Root Cause Closed

1. `OidcFlow.callback()` (`kanban/auth/oidc/flow.py`) previously ignored `resolved_login.aal_level` and `resolved_login.mfa_pending` returned by `DatabaseIdentityResolver`, hardcoding `aal_level=2, mfa_pending=False` in `create_after_login()` and omitting `existing_cookie` revocation.
2. `DatabaseIdentityResolver._resolve_bound_login()` (`kanban/auth/identity_service.py`) previously computed `mfa_pending=is_admin` without checking `kb_auth.mfa_status(:p_id)` for non-admin principals who have enrolled local TOTP or WebAuthn factors.
3. `_handle_ldap_login()` (`kanban/auth/ldap/router.py`) previously omitted `existing_cookie` extraction and passing to `create_after_login()`, leaving pre-existing cookies unrevoked on login (session fixation).

## Implementation & Evidence Mapping

1. **OIDC/OAuth2 Callback Honors Resolved AAL & MFA State + Fixation Defense (`kanban/auth/oidc/flow.py` L41-44, L856-870)**
   - Imported `extract_session_cookie` from `kanban.auth.sessions.cookies` (`L41-44`).
   - Extracted `existing_cookie = extract_session_cookie(request.headers.get("cookie"))` when `request is not None` (`L856-860`).
   - Passed `aal_level=resolved_login.aal_level`, `mfa_pending=resolved_login.mfa_pending`, and `existing_cookie=existing_cookie` into `self._session_service.create_after_login(...)` (`L861-870`), preserving AAL1/non-MFA user sign-in while blocking AAL2 bypass for admins and MFA-enrolled users.

2. **Enrolled MFA Enforcement on Bound External Login (`kanban/auth/identity_service.py` L488-531)**
   - For bound logins where `not is_admin`, queries `kb_auth.mfa_status(:p_id)` and sets `has_enrolled_mfa = has_active_totp or (webauthn_credential_count > 0)` (`L488-499`).
   - Sets `require_mfa = is_admin or has_enrolled_mfa` (`L501`) and returns `ResolvedLogin(..., aal_level=1, mfa_pending=require_mfa)` (`L526-531`).

3. **LDAP Login Session Fixation Defense (`kanban/auth/ldap/router.py` L36-39, L215-226)**
   - Imported `extract_session_cookie` (`L36-39`).
   - Extracted `existing_cookie = extract_session_cookie(request.headers.get("cookie"))` and passed `existing_cookie=existing_cookie` into `session_service.create_after_login(...)` (`L215-226`).

4. **Security & Non-Regression Tests (`kanban/tests/api/test_sec_auth_006.py`)**
   - `test_case_1_authorized_happy_path_non_regression`: Non-admin user with zero enrolled MFA factors signs in via OIDC cleanly at `aal_level=1, mfa_pending=False`.
   - `test_case_2_exploit_bypass_closure_sec_auth_006`: Verifies admin OIDC callback issues `aal_level=1, mfa_pending=True, aal2_verified_at=None` (never AAL2), non-admin with enrolled TOTP gets `aal_level=1, mfa_pending=True`, and pre-existing session cookies are revoked on both `OidcFlow.callback` and `_handle_ldap_login`.
   - `test_case_3_environment_and_mode_compatibility_parity`: Verifies plain HTTP `http://127.0.0.1` fallback `kb_session` cookie fixation revocation, `request=None` parity, and non-admin WebAuthn-only MFA step-up.
   - `test_case_4_resource_concurrency_and_boundary_limits`: Verifies concurrent mixed MFA vs non-MFA bound logins stay isolated and forged/malformed `Cookie` headers fail safely without 500s on both OIDC and LDAP login.

## Verification Proof Index

- `docs/qa/KAN-690/git-diff.patch`: Unified diff scoped strictly against `fix/KAN-689-idp-ldap-admin-allowlist`.
- `docs/qa/KAN-690/build-check.txt` & `docs/qa/KAN-690/build-or-typecheck.txt`: `ruff check .`, `ruff format --check .` (3792 files), `mypy` (1584 source files, 0 issues), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` - all exited `0`.
- `docs/qa/KAN-690/unit-test-results.txt`:
  - `pytest kanban/tests/api/test_sec_auth_006.py -q -W error`: `4 passed in 0.81s` (0 warnings).
  - `pytest kanban/tests/api/test_sec_auth_006.py kanban/tests/api/test_sec_auth_005.py kanban/tests/api/test_sec_auth_001.py kanban/tests/auth/ -n 8 -q --cov=...`: `375 passed in 58.35s`; touched files: `kanban/auth/oidc/flow.py` `97%`, `kanban/auth/identity_service.py` `98%`, `kanban/auth/ldap/router.py` `99%`, `kanban/tests/api/test_sec_auth_006.py` `100%` (`98%` total).
- `docs/qa/KAN-690/contract-sample.json`: Authorized vs hardened `SEC-AUTH-006` session contract examples.
- `docs/qa/KAN-690/changed-files-manifest.txt`: `sha256sum` over all changed files and proof artifacts, verified with `sha256sum -c`.
