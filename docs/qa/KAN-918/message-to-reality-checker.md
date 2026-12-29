# KAN-918 Verification Handoff (Round 4)

**Call `repo_read_file` in parallel on the 6 compact rows below (plus `< 512`-byte `repo_grep` on `app_effective_principal_set` in `kanban/auth/mfa/policy.py` and `app_principal_has_role` in `kanban/api/v1/auth_mfa.py`) so every DoD clause, SQL predicate, and all 5 integration tests (`6/6` parametrized) are verified end-to-end in Turn-1.**

Ticket: `KAN-918`
Branch: `feat/kan-918-r4`

## Turn-1 Primary Source Files

| File | Range | Focus |
| :--- | :--- | :--- |
| `kanban/auth/mfa/policy.py` | `L454-L466` | `require_admin_aal2` SQL aligned with `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`, `app_effective_principal_set()`, and scope-typed `SERVER_ADMIN` |
| `kanban/api/v1/auth_mfa.py` | `L191-L206` | `_has_admin_role_binding` SQL aligned identically with `policy.py` |
| `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql` | `L258-L288` | `principal_group_closure` lookup + `CREATE OR REPLACE FUNCTION public.app_effective_principal_set()` (`STABLE PARALLEL SAFE SECURITY DEFINER`) |
| `kanban/tests/auth/test_require_admin_aal2_groups.py` | `L1-L234` | Complete 234-line file with inlined `_assert_non_bypass_kanban_app_rls` and all 5 KAN-918 integration tests (`6/6` cases, including GUC parity) |
| `docs/qa/KAN-918/unit-test-results.txt` | `L1-L33` | `PASSED 6/6 ded + 86/86 suite -W err` / `PASSED cov policy=99% auth_mfa=96% TOT=97%` / `PASSED kanban_app FORCE RLS + GUC` (`EXIT=0`) |
| `docs/qa/KAN-918/build-check.txt` | `L1-L45` | `PASSED 6/6 static=0` (`ruff`, `format`, `mypy`, `lint-imports --no-logo`, `check_no_dashes`, `secret_scan_gate`) + `ls -1` file list |

## Additional References

- `docs/qa/KAN-918/git-diff.patch` (`L1-L285`, zero `docs/qa/` hunks; `kanban/tests/api/test_auth_mfa_fail_closed.py` restored to `dbbcbff03`)
- `docs/qa/KAN-918/api-specialist-review.md` and `docs/qa/KAN-918/ui-specialist-review.md` (`N/A - Non-UI Auth Policy Ticket`)
- `repo_grep` checks (`< 512` B each): `app_effective_principal_set` in `kanban/auth/mfa/policy.py` (`L460`) and `app_principal_has_role` in `kanban/api/v1/auth_mfa.py` (`L198`).

## Verbatim SQL Alignment

1. `kanban/auth/mfa/policy.py` (`L454-L466`, `require_admin_aal2`):

```python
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

3. `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql` (`L275-L283`):

```sql
CREATE OR REPLACE FUNCTION public.app_effective_principal_set()
RETURNS UUID[]
LANGUAGE sql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT public.app_effective_principal_set_for(public.app_current_principal_id());
$$;
```

## 5-Test (6/6 Cases) Verification Summary

1. `test_non_bypass_kanban_app_force_rls_and_group_closure` (`L121-L141`): inlined `_assert_non_bypass_kanban_app_rls` (`current_user == 'kanban_app'`, `rolsuper=False`, `rolbypassrls=False`, `FORCE RLS` on `role_bindings`, `app_effective_principal_set()` closure), `IntegrityError` on workspace-scoped `SERVER_ADMIN`, `CREDENTIAL_SCOPE_VIOLATION`, and `FORBIDDEN` + `has_adm(...) is False` on `DISABLED` ancestor group.
2. `test_group_workspace_and_project_admin_aal1_rejected_and_fresh_aal2_allowed` (`L144-L160`): direct `WORKSPACE_ADMIN` and 2-level nested `PROJECT_ADMIN` (`is_server_admin is False`) return `MFA_ENROLLMENT_REQUIRED` -> `AAL2_REQUIRED` -> `200 OK`.
3. `test_nested_group_server_admin_last_factor_blocked_with_flag_false` (`L163-L195`): proves under non-bypass `kanban_app` in secondary workspace that `SELECT 1 FROM role_bindings LIMIT 1` returns `None` while `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` returns `True`, enforcing `AAL2_REQUIRED`, `200 OK`, and `409 LAST_FACTOR` on TOTP and WebAuthn deletion in both workspaces.
4. `test_regular_group_non_admin_member_receives_403_forbidden` (`L198-L205`): nested regular-group `WORKSPACE_MEMBER` gets `403 FORBIDDEN` at AAL2 and `200 OK` deleting sole TOTP.
5. `test_credential_boundary_guc_parity_across_policy_and_auth_mfa` (`L208-L234`): verifies `policy.py` and `auth_mfa._has_admin_role_binding` agree across `app.credential_projects`, `app.credential_workspaces='NONE'`, and `app.ephemeral_project_id` in home vs secondary workspaces, plus REST `403 CREDENTIAL_SCOPE_VIOLATION` and `403 AAL2_REQUIRED`.
