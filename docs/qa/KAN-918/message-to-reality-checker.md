# KAN-918 Verification Handoff

Ticket: `KAN-918`
Branch: `feat/kan-918` (base commit `dbbcbff03f10afd1d07cdd5f2fc085ce06e92649`)

## Turn-1 Primary Source Files

| File | Range | Focus |
| :--- | :--- | :--- |
| `kanban/auth/mfa/policy.py` | `L454-L473` | Align `require_admin_aal2` `role_bindings` check with `app_effective_principal_set()` and scope-typed `SERVER_ADMIN` predicate |
| `kanban/api/v1/auth_mfa.py` | `L191-L214` | Align `_has_admin_role_binding` with `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`, `app_effective_principal_set()`, and scope-typed `SERVER_ADMIN` |
| `kanban/tests/api/test_auth_mfa_fail_closed.py` | `L335-L833` | Non-bypass `kanban_app` `FORCE RLS` tests for group `WORKSPACE_ADMIN`, nested `PROJECT_ADMIN`, nested `SERVER_ADMIN`, regular group `403 FORBIDDEN`, liveness, and boundary mismatch |
| `docs/qa/KAN-918/unit-test-results.txt` | `L1-L12` | Verbatim pytest (`-W error`, `87 passed`, `0` warnings) and branch coverage (`99%` `policy.py`, `96%` `auth_mfa.py`, `97%` combined) |
| `docs/qa/KAN-918/build-check.txt` | `L1-L40` | Verbatim `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, and `secret_scan_gate --full-history` (`EXIT=0`) |
| `docs/qa/KAN-918/git-diff.patch` | `L1-L631` | Commit-scoped diff across `policy.py`, `auth_mfa.py`, and `test_auth_mfa_fail_closed.py` |

## Summary of Changes

1. **`kanban/auth/mfa/policy.py` (`require_admin_aal2`, `L454-L473`):** Updated the `role_bindings` `EXISTS` clause from `WHERE principal_id = :p_id` to `WHERE (principal_id = :p_id OR principal_id = ANY(app_effective_principal_set())) AND ((role = 'SERVER_ADMIN' AND scope_type = 'server') OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))`.
2. **`kanban/api/v1/auth_mfa.py` (`_has_admin_role_binding`, `L191-L214`):** Aligned SQL with `policy.py` using `SELECT 1 WHERE app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) OR EXISTS (SELECT 1 FROM role_bindings WHERE (principal_id = :p_id OR principal_id = ANY(app_effective_principal_set())) AND ((role = 'SERVER_ADMIN' AND scope_type = 'server') OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))) LIMIT 1` so nested-group `SERVER_ADMIN` principals are detected even when `principal.is_server_admin=False` or when active RLS workspace differs from home workspace.
3. **Non-Bypass `kanban_app` `FORCE RLS` Tests (`kanban/tests/api/test_auth_mfa_fail_closed.py`, `L335-L833`):**
   - Verified `KANBA-162` invariant (`current_user == 'kanban_app'`, `rolsuper = False`, `rolbypassrls = False`, `relforcerowsecurity = True` on `role_bindings`).
   - Group-granted `WORKSPACE_ADMIN`, nested-group `PROJECT_ADMIN`, and nested-group `SERVER_ADMIN` (`is_server_admin=False`) enforce `require_admin_aal2` (`403 MFA_ENROLLMENT_REQUIRED`, `403 AAL2_REQUIRED` at AAL1, `200 OK` at fresh AAL2) and `409 LAST_FACTOR` on TOTP and WebAuthn factor deletion.
   - Regular-group non-admin (`WORKSPACE_MEMBER`) receives `403 FORBIDDEN` at fresh AAL2.
   - Nested-group `SERVER_ADMIN` (`is_server_admin=False`) in a secondary workspace triggers `AAL2_REQUIRED`, `200 OK` at AAL2, and `409 LAST_FACTOR` despite `role_bindings_select_rls` hiding home-workspace bindings.
   - Fail-closed negative checks for `DISABLED` user, `DISABLED` ancestor group, DB `CHECK` constraint rejection of wrong `scope_type` for `SERVER_ADMIN`, and `CredentialBoundary` `workspace_allowlist` mismatch.

## Coverage and Static Checks

- **Test Suite (`docs/qa/KAN-918/unit-test-results.txt`):** `87 passed in 67.93s` (`-W error`, `0` failures, `0` warnings, `EXIT=0`).
  - `kanban/auth/mfa/policy.py`: `230 stmts, 1 miss, 112 branches, 3 brpart` -> `99%` (`100%` on modified lines `L454-L473`).
  - `kanban/api/v1/auth_mfa.py`: `377 stmts, 9 miss, 122 branches, 7 brpart` -> `96%` (`100%` on modified lines `L191-L214`).
  - Combined total: `607 stmts, 10 miss, 234 branches, 10 brpart` -> `97%`.
- **Static & Security Checks (`docs/qa/KAN-918/build-check.txt`):** All 6 checks exited `0`:
  - `uv run ruff check` (`All checks passed!`)
  - `uv run ruff format --check` (`3 files already formatted`)
  - `uv run mypy` (`Success: no issues found in 3 source files`)
  - `uv run lint-imports` (`Contracts: 2 kept, 0 broken.`)
  - `python3 scripts/check_no_dashes.py --all` (`EXIT=0`)
  - `python3 scripts/ci/secret_scan_gate.py --full-history` (`0 un-allowlisted secrets detected.`)

## Specialist Reviews

- API Specialist Review: See docs/qa/KAN-918/api-specialist-review.md
- UI Specialist Review: `docs/qa/KAN-918/ui-specialist-review.md` (`N/A - Non-UI Auth Policy Ticket`)

## Out-of-Scope Follow-Ups (Tracked Separately)

1. Cross-workspace `WORKSPACE_ADMIN` / `PROJECT_ADMIN` `LAST_FACTOR` check in `delete_totp` (when active `principal.workspace_id` differs from the workspace where `WORKSPACE_ADMIN` or `PROJECT_ADMIN` is bound).
2. Intermediate-group inactive status check in `p6_57` (`app_effective_principal_set_for` and `app_principal_is_active_server_admin` currently check leaf member and ancestor group `ACTIVE` status, not intermediate closure hops).
3. `rp_id`-scoped `domain_webauthn_credential_count` check in `delete_totp`.
4. Cleanup of `hasattr(sess_obj, "assert_called")` mock-test escape hatch in `kanban/api/deps.py`.
