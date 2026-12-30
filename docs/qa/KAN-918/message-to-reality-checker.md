# KAN-918 Verification Handoff (Round 5)

**Call `repo_read_file` in parallel on the Turn-1 Primary Source Files below so every DoD clause, SQL helper definition, `FORCE RLS` differential proof, full verbatim test output, and full verbatim static gate output are verified end-to-end in Turn-1.**

Ticket: `KAN-918`
Branch: `feat/KAN-918`
Pre-KAN-918 Base Commit: `dbbcbff03` (`1dec9f879~1`)

## Turn-1 Primary Source Files

| File | Range | Focus |
| :--- | :--- | :--- |
| `kanban/auth/mfa/policy.py` | `L450-L476` | Full `require_admin_aal2` query showing `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` OR `EXISTS (SELECT 1 FROM role_bindings WHERE (principal_id = :p_id OR principal_id = ANY(app_effective_principal_set())) AND ((role = 'SERVER_ADMIN' AND scope_type = 'server') OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))) LIMIT 1` plus `FORBIDDEN` fail-closed handling |
| `kanban/api/v1/auth_mfa.py` | `L190-L220` | Full `_has_admin_role_binding` function aligned identically with `policy.py` (`app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` AND `OR EXISTS (... principal_id = ANY(app_effective_principal_set()) ...)`) |
| `kanban/api/v1/auth_mfa.py` | `L694-L718` | `DELETE /api/v1/auth/mfa/totp` caller invoking `is_admin = await _has_admin_role_binding(session, principal)` and enforcing `409 LAST_FACTOR` |
| `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql` | `L55-L201` | Latest `CREATE OR REPLACE FUNCTION app_principal_has_role(p_project_id uuid, p_roles text[])` (`STABLE SECURITY DEFINER`, no `public.` prefix). Lines `L122-L145` prove `'SERVER_ADMIN'` checks direct + active `principal_group_closure` ancestors with `scope_type = 'server'` even when `p_project_id` is `NULL` |
| `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql` | `L308-L312` | `GRANT EXECUTE ON FUNCTION app_principal_has_role(uuid, text[]) TO kanban_app, app_rls_reader, kanban_migrator;` at `L311` |
| `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql` | `L275-L287` | Latest `CREATE OR REPLACE FUNCTION public.app_effective_principal_set()` (`STABLE PARALLEL SAFE SECURITY DEFINER`) + `GRANT EXECUTE ... TO kanban_app, app_rls_reader, kb_auth_owner, kanban_migrator` |
| `kanban/tests/auth/test_require_admin_aal2_groups.py` | `L1-L290` | Complete 290-line test file containing all 6 test functions (`8/8` parametrized cases) including non-bypass `kanban_app` `FORCE RLS` checks and the explicit differential test (`_PRE_FIX_POL` vs `_POL`) |
| `docs/qa/KAN-918/unit-test-results.txt` | `L1-L207` | Full raw verbatim stdout: `17/17` `-v -W error` run on `test_require_admin_aal2_groups.py` + `test_auth_mfa_fail_closed.py` (`EXIT=0`) plus full 17-file `coverage run --branch` run (`155 passed`, `EXIT=0`, `auth_mfa.py=96%`, `policy.py=99%`, `TOTAL=97%`, `REPORT_EXIT=0`) |
| `docs/qa/KAN-918/build-check.txt` | `L1-L29` | Full raw verbatim stdout and `EXIT=0` for all 6 gates: `ruff check`, `ruff format --check`, `mypy`, `lint-imports --no-logo`, `scripts.check_no_dashes --all`, and `scripts/ci/secret_scan_gate.py --full-history` |
| `docs/qa/KAN-918/api-specialist-review.md` | `L1-L34` | Backend/API specialist audit (`Verdict: APPROVED`) |

## Additional References

- `docs/qa/KAN-918/git-diff.patch` (`L1-L341`, generated via `git diff dbbcbff03 -- kanban/auth/mfa/policy.py kanban/api/v1/auth_mfa.py kanban/tests/auth/test_require_admin_aal2_groups.py`; zero `docs/qa/` hunks)
- `docs/qa/KAN-918/ui-specialist-review.md` (`N/A - Non-UI Auth Policy Ticket`)
- `docs/qa/KAN-918/changed-files-manifest.txt` (SHA-256 manifest of all source, test, SQL, and QA packet files)

## Verbatim SQL Alignment

1. `kanban/auth/mfa/policy.py` (`L453-L467`, `require_admin_aal2`):

```python
    async with session_factory.session(rls_ctx) as db_session:
        admin_res = await db_session.execute(
            text(
                "SELECT 1 "
                "WHERE app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) "
                "OR EXISTS (SELECT 1 FROM role_bindings "
                "WHERE (principal_id = :p_id "
                "OR principal_id = ANY(app_effective_principal_set())) "
                "AND ((role = 'SERVER_ADMIN' AND scope_type = 'server') "
                "OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))) "
                "LIMIT 1"
            ),
            {"p_id": principal.principal_id},
        )
        is_admin = admin_res.scalar_one_or_none() is not None
```

2. `kanban/api/v1/auth_mfa.py` (`L191-L206`, `_has_admin_role_binding`):

```python
async def _has_admin_role_binding(session: AsyncSession, principal: PrincipalContext) -> bool:
    """Return True when principal holds an admin role directly or via group membership."""
    if bool(getattr(principal, "is_server_admin", False)):
        return True
    admin_res = await session.execute(
        text(
            "SELECT 1 "
            "WHERE app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) "
            "OR EXISTS (SELECT 1 FROM role_bindings "
            "WHERE (principal_id = :p_id OR principal_id = ANY(app_effective_principal_set())) "
            "AND ((role = 'SERVER_ADMIN' AND scope_type = 'server') "
            "OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))) LIMIT 1"
        ),
        {"p_id": principal.principal_id},
    )
    return admin_res.scalar_one_or_none() is not None
```

3. `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql` (`L55-L201`, `L122-L145` excerpt, `L311` grant):

```sql
    IF 'SERVER_ADMIN' = ANY (v_effective_roles) THEN
        v_principal_id := NULLIF(current_setting('app.principal_id', true), '')::uuid;
        IF v_principal_id IS NOT NULL THEN
            IF EXISTS (
                SELECT 1
                FROM principals p
                JOIN (
                    SELECT v_principal_id AS pid
                    UNION ALL
                    SELECT pgc.ancestor_group_id AS pid
                    FROM principal_group_closure pgc
                    JOIN principals gp ON gp.id = pgc.ancestor_group_id AND gp.status = 'ACTIVE'
                    WHERE pgc.member_id = v_principal_id
                ) eff ON true
                JOIN role_bindings rb ON rb.principal_id = eff.pid
                WHERE p.id = v_principal_id
                  AND p.status = 'ACTIVE'
                  AND rb.role::text = 'SERVER_ADMIN'
                  AND rb.scope_type = 'server'
            ) THEN
                v_human_has_role := TRUE;
            END IF;
        END IF;
    END IF;
```

```sql
GRANT EXECUTE ON FUNCTION app_principal_has_role(uuid, text[]) TO kanban_app, app_rls_reader, kanban_migrator;
```

4. `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql` (`L275-L287`):

```sql
CREATE OR REPLACE FUNCTION public.app_effective_principal_set()
RETURNS UUID[]
LANGUAGE sql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT public.app_effective_principal_set_for(public.app_current_principal_id());
$$;

ALTER FUNCTION public.app_effective_principal_set() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_effective_principal_set() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_effective_principal_set()
    TO kanban_app, app_rls_reader, kb_auth_owner, kanban_migrator;
```

## 6-Function (8/8 Cases) Verification Summary

1. `test_non_bypass_kanban_app_force_rls_and_group_closure` (`L127-L149`): asserts `current_user == 'kanban_app'`, `rolsuper=False`, `rolbypassrls=False`, `relforcerowsecurity=True` on `role_bindings`, `app_effective_principal_set()` closure, `IntegrityError` on workspace-scoped `SERVER_ADMIN`, `CREDENTIAL_SCOPE_VIOLATION`, and `FORBIDDEN` + `has_adm(...) is False` on `DISABLED` ancestor group.
2. `test_group_workspace_and_project_admin_aal1_rejected_and_fresh_aal2_allowed` (`L152-L167`): direct `WORKSPACE_ADMIN` and 2-level nested `PROJECT_ADMIN` (`is_server_admin is False`) enforce `MFA_ENROLLMENT_REQUIRED` -> `AAL2_REQUIRED` -> `200 OK`.
3. `test_nested_group_server_admin_last_factor_blocked_with_flag_false` (`L170-L196`): proves under non-bypass `kanban_app` in secondary workspace that `SELECT 1 FROM role_bindings LIMIT 1` returns `None` while `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` returns `True`, enforcing `AAL2_REQUIRED`, `200 OK`, and `409 LAST_FACTOR` on TOTP and WebAuthn deletion in both workspaces.
4. `test_regular_group_non_admin_member_receives_403_forbidden` (`L199-L207`): nested regular-group `WORKSPACE_MEMBER` gets `403 FORBIDDEN` at AAL2 and `200 OK` deleting sole TOTP.
5. `test_credential_boundary_guc_parity_across_policy_and_auth_mfa` (`L210-L239`): verifies `policy.py` and `auth_mfa._has_admin_role_binding` agree across `app.credential_projects`, `app.credential_workspaces='NONE'`, and `app.ephemeral_project_id` in home vs secondary workspaces, plus REST `403 CREDENTIAL_SCOPE_VIOLATION` and `403 AAL2_REQUIRED`.
6. `test_differential_prefix_vs_kan918_predicate_for_group_admins` (`L243-L290`, parametrized across `WORKSPACE_ADMIN` direct group and `PROJECT_ADMIN` nested group): runs strictly as non-bypass `kanban_app` (`rolsuper=False`, `rolbypassrls=False`, `relforcerowsecurity=True`), confirms `direct_cnt == 0`, `group_cnt >= 1`, `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) is False`, pre-fix predicate `_PRE_FIX_POL` returns `None`, KAN-918 predicate `_POL` returns `1`, and `auth_mfa._has_admin_role_binding` returns `True`.
