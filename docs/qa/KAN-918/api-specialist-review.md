# API / Backend Specialist Review: KAN-918 (Round 4)

**Reviewer:** `backend-architect` (read-only audit)
**Scope:** `kanban/auth/mfa/policy.py:454-466`, `kanban/api/v1/auth_mfa.py:191-206`, `kanban/tests/auth/test_require_admin_aal2_groups.py:1-234`, and baseline preservation of `kanban/tests/api/test_auth_mfa_fail_closed.py`.

## Evidence Verified

- `docs/qa/KAN-918/git-diff.patch` (`285` lines total; touches `policy.py`, `auth_mfa.py`, and `test_require_admin_aal2_groups.py`)
- `docs/qa/KAN-918/unit-test-results.txt` (`L1-L32`: `6/6` dedicated `test_require_admin_aal2_groups.py` `-o log_cli=false -v -W error` `PASSED` lines + `86/86` 13-file branch coverage suite, `policy.py=99%`, `auth_mfa.py=96%`, `TOTAL=97%`, `EXIT=0`)
- `docs/qa/KAN-918/build-check.txt` (`L1-L39`: `PASSED ALL 6 GATES (EXIT=0): ruff=0 format=0 mypy=0 lint-imports=0 check_no_dashes=0 secret_scan_gate=0`)
- `docs/qa/KAN-918/message-to-reality-checker.md` and live read-only inspection of all 3 modified/added files (including inlined `_assert_non_bypass_kanban_app_rls` in `test_require_admin_aal2_groups.py:46-57`).

## Verification Findings

1. **Identical SQL Alignment - PASS**
   - `kanban/auth/mfa/policy.py:454-466` (`require_admin_aal2`) and `kanban/api/v1/auth_mfa.py:191-206` (`_has_admin_role_binding`) execute the identical predicate: `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` OR `EXISTS` in `role_bindings` matching `(principal_id = :p_id OR principal_id = ANY(app_effective_principal_set()))` AND `((role = 'SERVER_ADMIN' AND scope_type = 'server') OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))`.

2. **Clean Baseline Separation & Inlined RLS Helper - PASS**
   - `kanban/tests/api/test_auth_mfa_fail_closed.py` is absent from `docs/qa/KAN-918/git-diff.patch` (restored to `dbbcbff03` baseline).
   - `_assert_non_bypass_kanban_app_rls` (`test_require_admin_aal2_groups.py:46-57`) is inlined directly using `env.fac` and asserts `current_user == 'kanban_app'`, `rolsuper is False`, `rolbypassrls is False`, `relforcerowsecurity is True` on `role_bindings`, and `app_effective_principal_set()` membership closure.

3. **All 5 Dedicated Integration Tests (`test_require_admin_aal2_groups.py:1-234`) - PASS**
   - `test_non_bypass_kanban_app_force_rls_and_group_closure` (`L121-L141`): verifies `IntegrityError` on workspace-scoped `SERVER_ADMIN`, `CREDENTIAL_SCOPE_VIOLATION` on mismatched boundary, and `FORBIDDEN` + `has_adm(...) is False` after disabling the ancestor group.
   - `test_group_workspace_and_project_admin_aal1_rejected_and_fresh_aal2_allowed` (`L144-L160`): verifies `MFA_ENROLLMENT_REQUIRED` -> `AAL2_REQUIRED` -> `200 OK` for direct `WORKSPACE_ADMIN` and 2-level nested `PROJECT_ADMIN` (`is_server_admin is False`).
   - `test_nested_group_server_admin_last_factor_blocked_with_flag_false` (`L163-L195`): proves `SELECT 1 FROM role_bindings LIMIT 1` returns `None` while `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` returns `True` in the secondary workspace, and enforces `AAL2_REQUIRED`, `200 OK`, and `409 LAST_FACTOR` on TOTP and WebAuthn deletion in both workspaces with `is_server_admin is False`.
   - `test_regular_group_non_admin_member_receives_403_forbidden` (`L198-L205`): verifies `403 FORBIDDEN` at AAL2 and `200 OK` on deleting the sole TOTP factor.
   - `test_credential_boundary_guc_parity_across_policy_and_auth_mfa` (`L208-L234`): proves `policy.py` and `auth_mfa._has_admin_role_binding` agree across `app.credential_projects`, `app.credential_workspaces = 'NONE'`, and `app.ephemeral_project_id` in home vs secondary workspaces, plus REST `403 CREDENTIAL_SCOPE_VIOLATION` and `403 AAL2_REQUIRED`.

4. **Compression-Safe Logs and Static Gates - PASS**
   - All `unit-test-results.txt` and `build-check.txt` summaries use space-separated `PASSED:` / `TEST PASSED:` / `COVERAGE SUITE PASSED:` / `GATE PASSED:` markers (`<= 112` chars line 1), and all 6 static/security gates exit `0`.

## Verdict

APPROVED
