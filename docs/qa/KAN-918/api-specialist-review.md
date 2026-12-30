# API & Backend Architecture Specialist Review - KAN-918

- **Ticket:** `KAN-918` (Commit `a83a2047934a5028c82e773be937104a332079d5`)
- **Reviewer:** backend-architect (Native Custom Subagent)
- **Verdict: APPROVED**

## 1. Evidence & Primary Source Verification

- **SQL Predicate Parity:** `kanban/auth/mfa/policy.py:453-467` (`require_admin_aal2`) and `kanban/api/v1/auth_mfa.py:191-206` (`_has_admin_role_binding`, invoked by `DELETE /api/v1/auth/mfa/totp` at `auth_mfa.py:701` and `DELETE /api/v1/auth/webauthn/credentials/{id}` at `auth_webauthn.py:1128`) execute the identical predicate: `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) OR EXISTS (SELECT 1 FROM role_bindings WHERE (principal_id = :p_id OR principal_id = ANY(app_effective_principal_set())) AND ((role = 'SERVER_ADMIN' AND scope_type = 'server') OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))) LIMIT 1`.
- **SQL Helper Contracts Verified:** `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql:55-201` defines `app_principal_has_role(uuid, text[])` (`STABLE SECURITY DEFINER`; `L122-L145` resolves direct + `ACTIVE` `principal_group_closure` `SERVER_ADMIN` bindings with `scope_type = 'server'` when `p_project_id IS NULL`; granted to `kanban_app` at `L311`). `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql:275-287` defines `public.app_effective_principal_set()` (`STABLE PARALLEL SAFE SECURITY DEFINER`; granted to `kanban_app` at `L286-L287`).
- **Commit-Scoped Diff:** `docs/qa/KAN-918/git-diff.patch` (`L1-L341`) modifies only `kanban/api/v1/auth_mfa.py`, `kanban/auth/mfa/policy.py`, and `kanban/tests/auth/test_require_admin_aal2_groups.py` (zero `docs/qa/` hunks; `kanban/tests/api/test_auth_mfa_fail_closed.py` untouched at `dbbcbff03` baseline).

## 2. Non-Bypass `kanban_app` FORCE RLS & Differential Test Suite (`test_require_admin_aal2_groups.py:1-290`)

1. `_assert_non_bypass_kanban_app_rls` (`L51-L62`): asserts `current_user == 'kanban_app'`, `rolsuper is False`, `rolbypassrls is False`, `relforcerowsecurity is True` on `role_bindings`, and `app_effective_principal_set()` closure membership via real `RLSSessionFactory`.
2. `test_non_bypass_kanban_app_force_rls_and_group_closure` (`L127-L149`): verifies `IntegrityError` on workspace-scoped `SERVER_ADMIN`, `CREDENTIAL_SCOPE_VIOLATION` on cross-workspace boundary, and `403 FORBIDDEN` + `_has_admin_role_binding` `False` when ancestor group is `DISABLED`.
3. `test_group_workspace_and_project_admin_aal1_rejected_and_fresh_aal2_allowed` (`L151-L167`, 2 cases): direct `WORKSPACE_ADMIN` and 2-level nested `PROJECT_ADMIN` (`is_server_admin is False`) enforce `403 MFA_ENROLLMENT_REQUIRED` -> `403 AAL2_REQUIRED` -> `200 OK` at fresh AAL2.
4. `test_nested_group_server_admin_last_factor_blocked_with_flag_false` (`L170-L196`): proves `SELECT 1 FROM role_bindings LIMIT 1` returns `None` under `FORCE RLS` in a secondary workspace while `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` returns `True`, enforcing `AAL2_REQUIRED`, `200 OK`, and `409 LAST_FACTOR` across TOTP and WebAuthn deletion in both home and secondary workspaces.
5. `test_regular_group_non_admin_member_receives_403_forbidden` (`L199-L207`): nested regular-group `WORKSPACE_MEMBER` receives `403 FORBIDDEN` on admin route at AAL2 and `200 OK` deleting sole TOTP factor.
6. `test_credential_boundary_guc_parity_across_policy_and_auth_mfa` (`L210-L239`): proves `policy.py` and `auth_mfa._has_admin_role_binding` agree across `app.credential_projects`, `app.credential_workspaces='NONE'`, and `app.ephemeral_project_id` in home vs secondary workspaces, plus REST `403 CREDENTIAL_SCOPE_VIOLATION` and `403 AAL2_REQUIRED`.
7. `test_differential_prefix_vs_kan918_predicate_for_group_admins` (`L242-L290`, 2 cases): under non-bypass `kanban_app` `FORCE RLS` with `direct_cnt == 0` and `group_cnt >= 1`, proves pre-fix predicate (`_PRE_FIX_POL`) returns `None` while KAN-918 predicate (`_POL`) returns `1` and `_has_admin_role_binding` returns `True`.

## 3. Test Coverage, Static Gates & Packet Line-Bound Audit

- **Unit Tests & Branch Coverage (`docs/qa/KAN-918/unit-test-results.txt`, `L1-L207`):** `17 passed in 4.74s` (`EXIT=0`) under `pytest -v -W error` across `test_require_admin_aal2_groups.py` (`8/8`) and `test_auth_mfa_fail_closed.py` (`9/9`); 17-file branch coverage run passed `155/155` in `97.19s` (`EXIT=0`) with `kanban/auth/mfa/policy.py` at `99%`, `kanban/api/v1/auth_mfa.py` at `96%`, and `TOTAL` at `97%` (`REPORT_EXIT=0`).
- **Static & Security Gates (`docs/qa/KAN-918/build-check.txt`, `L1-L29`):** `ruff check`, `ruff format --check`, `mypy`, `lint-imports --no-logo` (`2 kept, 0 broken`), `scripts.check_no_dashes --all`, and `scripts/ci/secret_scan_gate.py --full-history` all exited `0` (`EXIT=0`).
- **Traceability Line Bounds (`docs/qa/KAN-918/message-to-reality-checker.md`, `L1-L131`):** Verified all cited line ranges fall strictly within EOF bounds (`policy.py` 682 lines, `auth_mfa.py` 913 lines, `p6_45` 1409 lines, `p6_57` 1385 lines, `test_require_admin_aal2_groups.py` 290 lines, `unit-test-results.txt` 207 lines, `build-check.txt` 29 lines).

## 4. Security Architecture Sign-Off

- Zero cross-tenant leakage: secondary-workspace `role_bindings` rows remain invisible under `FORCE RLS` while server-scoped `SERVER_ADMIN` group closure resolves safely via `SECURITY DEFINER` `app_principal_has_role`.
- Fail-closed parity: credential boundary GUCs, ephemeral project tokens, and `DISABLED` group ancestors deny admin elevation identically across `require_admin_aal2` and `_has_admin_role_binding`.

**Verdict: APPROVED**
