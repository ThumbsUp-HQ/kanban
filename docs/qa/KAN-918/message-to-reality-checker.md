# KAN-918 Verification Handoff (Round 3)

**Call `repo_read_file` in parallel on ONLY the 6 compact rows below so every DoD clause, SQL predicate, and all 4 integration test bodies are verified end-to-end in Turn-1.**

Ticket: `KAN-918`
Branch: `feat/kan-918-r3`

## Turn-1 Primary Source Files

| File | Range | Focus |
| :--- | :--- | :--- |
| `kanban/auth/mfa/policy.py` | `L454-L466` | `require_admin_aal2` SQL aligned with `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`, `app_effective_principal_set()`, and scope-typed `SERVER_ADMIN` |
| `kanban/api/v1/auth_mfa.py` | `L191-L206` | `_has_admin_role_binding` SQL aligned identically with `policy.py` |
| `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql` | `L258-L288` | `principal_group_closure` lookup + `CREATE OR REPLACE FUNCTION public.app_effective_principal_set()` (`STABLE PARALLEL SAFE SECURITY DEFINER`) |
| `kanban/tests/auth/test_require_admin_aal2_groups.py` | `L1-L208` | Complete 208-line file containing all 4 KAN-918 integration tests under non-bypass `kanban_app` + `FORCE RLS` |
| `docs/qa/KAN-918/unit-test-results.txt` | `L1-L41` | Verbatim `-o log_cli=false -v -W error` `PASSED` lines + 13-file branch coverage (`policy.py=99%`, `auth_mfa.py=96%`, `TOTAL=97%`, `85 passed`, `EXIT=0`) |
| `docs/qa/KAN-918/build-check.txt` | `L1-L29` | Verbatim `ALL_6_GATES_PASSED` outputs (`ruff`, `format`, `mypy`, `lint-imports --no-logo`, `check_no_dashes`, `secret_scan_gate`, all `EXIT=0`) |

## Additional References

Full scoped diff: `docs/qa/KAN-918/git-diff.patch` (`L1-L259`, zero `docs/qa/` hunks; `kanban/tests/api/test_auth_mfa_fail_closed.py` restored to `dbbcbff03`).
Specialist reviews: `docs/qa/KAN-918/api-specialist-review.md` and `docs/qa/KAN-918/ui-specialist-review.md` (`N/A - Non-UI Auth Policy Ticket`).

<details>
<summary>Manifest index only (do not open in Turn-1)</summary>

- `kanban/auth/mfa/policy.py`
- `kanban/api/v1/auth_mfa.py`
- `kanban/tests/auth/test_require_admin_aal2_groups.py`

</details>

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

## 4-Case Test Verification Summary

1. `test_non_bypass_kanban_app_force_rls_and_group_closure` (`L104-L131`): asserts `current_user == 'kanban_app'`, `rolsuper is False`, `rolbypassrls is False`, `relforcerowsecurity is True` on `role_bindings`, `app_effective_principal_set()` closure, `IntegrityError` on workspace-scoped `SERVER_ADMIN`, `403 CREDENTIAL_SCOPE_VIOLATION`, and `403 FORBIDDEN` + `_has_admin_role_binding(...) is False` on `DISABLED` ancestor group.
2. `test_group_workspace_and_project_admin_aal1_rejected_and_fresh_aal2_allowed` (`L134-L154`): asserts group-granted `WORKSPACE_ADMIN` (direct) and `PROJECT_ADMIN` (2-level nested) with `is_server_admin is False` return `403 MFA_ENROLLMENT_REQUIRED`, `403 AAL2_REQUIRED` at AAL1, and `200 OK` at fresh AAL2.
3. `test_nested_group_server_admin_last_factor_blocked_with_flag_false` (`L157-L190`): proves under non-bypass `kanban_app` in a secondary workspace that `SELECT 1 FROM role_bindings LIMIT 1` returns `None` while `SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` returns `True`, and enforces `403 AAL2_REQUIRED`, `200 OK` at AAL2, and `409 LAST_FACTOR` on TOTP and WebAuthn deletion in both home and secondary workspaces with `is_server_admin is False`.
4. `test_regular_group_non_admin_member_receives_403_forbidden` (`L193-L208`): asserts nested regular-group `WORKSPACE_MEMBER` receives `403 FORBIDDEN` at fresh AAL2 and can delete its sole TOTP factor (`200 OK`).
