# API & Backend Specialist Review: KAN-918

- **Ticket:** `KAN-918`
- **Branch / Base:** `feat/kan-918` (`dbbcbff03f10afd1d07cdd5f2fc085ce06e92649`)
- **Reviewer:** Backend Architect (read-only post-implementation review)
- **Artifacts Reviewed:**
  - `docs/qa/KAN-918/git-diff.patch` (`L1-L631`)
  - `docs/qa/KAN-918/unit-test-results.txt` (`L1-L12`)
  - `docs/qa/KAN-918/build-check.txt` (`L1-L40`)
  - `docs/qa/KAN-918/message-to-reality-checker.md` (`L1-L52`)
  - `kanban/auth/mfa/policy.py` (`L420-L520`)
  - `kanban/api/v1/auth_mfa.py` (`L180-L230`)

## Contract & SQL Alignment Verification

1. **Exact SQL Parity (`policy.py` `L454-L473`, `auth_mfa.py` `L195-L214`):** Both `require_admin_aal2` and `_has_admin_role_binding` now execute the identical PostgreSQL predicate:
   ```sql
   SELECT 1
   WHERE app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
      OR EXISTS (
          SELECT 1 FROM role_bindings
          WHERE (
              principal_id = :p_id
              OR principal_id = ANY(app_effective_principal_set())
          )
            AND (
                (role = 'SERVER_ADMIN' AND scope_type = 'server')
                OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN')
            )
      )
   LIMIT 1
   ```
2. **Group-Inherited Admin Resolution:** Adding `OR principal_id = ANY(app_effective_principal_set())` in `require_admin_aal2` closes the mismatch where direct and nested group-granted `WORKSPACE_ADMIN` / `PROJECT_ADMIN` principals were recognized by `_has_admin_role_binding` during MFA deletion (`LAST_FACTOR`) but rejected with `403 FORBIDDEN` by `require_admin_aal2`.
3. **Cross-Workspace `SERVER_ADMIN` Consistency:** Adding `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` in `_has_admin_role_binding` closes the gap where a nested-group `SERVER_ADMIN` with `is_server_admin=False` operating in a secondary workspace had home-workspace `role_bindings` hidden by `role_bindings_select_rls`, bypassing `LAST_FACTOR` protection.
4. **Scope-Typed `SERVER_ADMIN` Predicate:** Restricting the `role_bindings` branch to `(role = 'SERVER_ADMIN' AND scope_type = 'server') OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN')` matches the database `CHECK` constraint (tested via `IntegrityError` in `test_group_admin_fail_closed_liveness_scope_and_credential_boundary`).
5. **Security & Boundary Invariants:**
   - `require_admin_aal2` continues to reject `is_mcp_credential` / `credential_boundary` callers lacking `surface == "admin"` and `has_aal2_provenance` prior to executing the SQL query.
   - `DISABLED` principals, `DISABLED` ancestor groups, and `CredentialBoundary` `workspace_allowlist` mismatches all fail closed (`403 FORBIDDEN` / `403 CREDENTIAL_SCOPE_VIOLATION` and `_has_admin_role_binding(...) is False`) under non-bypass `kanban_app` with `FORCE ROW LEVEL SECURITY` active (`KANBA-162`).
   - `_has_admin_role_binding`'s existing `principal.is_server_admin` short-circuit only tightens `LAST_FACTOR` factor-deletion checks (fail-closed, never grants administrative route access).
   - No new dependencies, schema changes, or layer violations introduced (`lint-imports`: `2 kept, 0 broken`).

## Test & Static Gate Verification

- **Pytest + Branch Coverage (`unit-test-results.txt`):** `87 passed in 67.93s` with `-W error`, `EXIT=0`.
  - `kanban/auth/mfa/policy.py`: `99%` (`230` stmts, `1` miss, `112` branches, `3` partial; uncovered lines are outside `L454-L473`).
  - `kanban/api/v1/auth_mfa.py`: `96%` (`377` stmts, `9` miss, `122` branches, `7` partial; uncovered lines are outside `L191-L214`).
  - Combined: `97%` (`607` stmts, `10` miss, `234` branches, `10` partial).
- **Test Quality:** Tests enforce `current_user == 'kanban_app'`, non-superuser, `NOBYPASSRLS`, and `FORCE ROW LEVEL SECURITY`; cover direct and 2-level nested groups for `WORKSPACE_ADMIN`, `PROJECT_ADMIN`, and `SERVER_ADMIN`; verify regular-group `403 FORBIDDEN`; verify cross-workspace `SERVER_ADMIN` behavior where `role_bindings` returns zero rows while `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` returns `True`; and properly normalize `scope_type`/`project_id` on role downgrade.
- **Static & Security Gates (`build-check.txt`):** `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes.py --all`, and `secret_scan_gate.py --full-history` all exited `0`.

## Non-Blocking Notes

- `principal_id = :p_id` alongside `principal_id = ANY(app_effective_principal_set())` is redundant for active callers; negative tests confirm `DISABLED` users and mismatched `CredentialBoundary` contexts still fail closed via `role_bindings_select_rls`, but a future hardening pass can verify whether `:p_id` can be dropped entirely if `app_effective_principal_set()` always includes the active principal.
- The 4 out-of-scope follow-ups documented in `message-to-reality-checker.md` (cross-workspace `WORKSPACE_ADMIN`/`PROJECT_ADMIN` `LAST_FACTOR`, intermediate-group inactive status check in `p6_57`, `rp_id`-scoped WebAuthn count in `delete_totp`, and mock escape hatch cleanup in `kanban/api/deps.py`) are accurately scoped outside KAN-918.

## Verdict

APPROVED
