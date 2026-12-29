# API / Backend Specialist Review: KAN-918 (Round 3)

**Reviewer:** `backend-architect` (read-only audit)
**Scope:** `kanban/auth/mfa/policy.py:454-466`, `kanban/api/v1/auth_mfa.py:191-206`, `kanban/tests/auth/test_require_admin_aal2_groups.py:1-208`, and baseline preservation of `kanban/tests/api/test_auth_mfa_fail_closed.py`.

## Evidence Verified

- `docs/qa/KAN-918/git-diff.patch` (`259` lines total; touches only `policy.py`, `auth_mfa.py`, and `test_require_admin_aal2_groups.py`)
- `docs/qa/KAN-918/unit-test-results.txt` (`14 passed in 4.22s` with `-o log_cli=false -v -W error` explicit `PASSED` lines; 13-file branch coverage suite `85 passed in 66.30s`, `policy.py=99%`, `auth_mfa.py=96%`, `TOTAL=97%`, `EXIT=0`)
- `docs/qa/KAN-918/build-check.txt` (`ALL_6_GATES_PASSED: ruff=EXIT_0 format=EXIT_0 mypy=EXIT_0 lint_imports=EXIT_0 check_no_dashes=EXIT_0 secret_scan=EXIT_0`)
- `docs/qa/KAN-918/message-to-reality-checker.md` and live read-only inspection of all 3 modified/added files plus `_assert_non_bypass_kanban_app_rls` in `kanban/tests/api/test_auth_mfa_fail_closed.py:270-319`

## Verification Findings

1. **Identical SQL Alignment - PASS**
   - `kanban/auth/mfa/policy.py:454-466` (`require_admin_aal2`) and `kanban/api/v1/auth_mfa.py:191-206` (`_has_admin_role_binding`) execute the identical predicate: `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` OR `EXISTS` in `role_bindings` matching `(principal_id = :p_id OR principal_id = ANY(app_effective_principal_set()))` AND `((role = 'SERVER_ADMIN' AND scope_type = 'server') OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))`.
   - Eliminates both direct-only `role_bindings` misses and non-`server`-scoped `SERVER_ADMIN` bypasses across nested groups and secondary workspaces.

2. **Clean Baseline Separation - PASS**
   - `kanban/tests/api/test_auth_mfa_fail_closed.py` is absent from `docs/qa/KAN-918/git-diff.patch` (restored to `dbbcbff03` baseline per handoff).
   - Shared helper `_assert_non_bypass_kanban_app_rls` (`test_auth_mfa_fail_closed.py:270-319`) executes as `kanban_app` and asserts `current_user == 'kanban_app'`, `rolsuper is False`, `rolbypassrls is False`, `relforcerowsecurity is True` on `role_bindings`, and `app_effective_principal_set()` membership closure.

3. **All 4 Dedicated Integration Tests (`test_require_admin_aal2_groups.py:1-208`) - PASS**
   - `test_non_bypass_kanban_app_force_rls_and_group_closure` (`L104-L131`): calls `_assert_non_bypass_kanban_app_rls`, verifies `IntegrityError` on workspace-scoped `SERVER_ADMIN`, `CREDENTIAL_SCOPE_VIOLATION` on mismatched boundary, and `FORBIDDEN` + `_has_admin_role_binding(...) is False` after disabling the ancestor group.
   - `test_group_workspace_and_project_admin_aal1_rejected_and_fresh_aal2_allowed` (`L134-L154`): calls `_assert_non_bypass_kanban_app_rls` for direct `WORKSPACE_ADMIN` and 2-level nested `PROJECT_ADMIN` (`is_server_admin is False`), verifying `MFA_ENROLLMENT_REQUIRED` -> `AAL2_REQUIRED` -> `200 OK`.
   - `test_nested_group_server_admin_last_factor_blocked_with_flag_false` (`L157-L190`): calls `_assert_non_bypass_kanban_app_rls`, proves `SELECT 1 FROM role_bindings LIMIT 1` returns `None` while `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` returns `True` in the secondary workspace, and asserts `AAL2_REQUIRED`, `200 OK`, and `409 LAST_FACTOR` for TOTP and WebAuthn deletion in both workspaces with `is_server_admin is False`.
   - `test_regular_group_non_admin_member_receives_403_forbidden` (`L193-L208`): calls `_assert_non_bypass_kanban_app_rls`, verifies `403 FORBIDDEN` at AAL2 and `200 OK` on deleting the sole TOTP factor.

4. **Compression-Safe Logs and Static Gates - PASS**
   - All `pytest -o log_cli=false -v -W error` items log explicit `PASSED` status with zero warnings, and all 6 static/security gates exit `0`.

## Verdict

APPROVED
