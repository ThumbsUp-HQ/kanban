# KAN-918 Verification Handoff (Round 2 - Proof Complete)

**IMPORTANT: Call `repo_read_file` in parallel on ONLY the 6 compact rows below so every DoD clause and SQL function contract is verified directly from primary source well within Turn-1 context budgets.**

Ticket: `KAN-918`
Branch: `feat/kan-918` (merged at `628ba70fa312e48c7e3f89f197b362c3a118e659`; fresh checks at `1076efa7729fe103a6c311b88461d82abeb8f512`)

## Turn-1 Primary Source Files

| File | Range | Focus |
| :--- | :--- | :--- |
| `kanban/auth/mfa/policy.py` | `L454-L473` | `require_admin_aal2` SQL aligned with `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`, `app_effective_principal_set()`, and scope-typed `SERVER_ADMIN` |
| `kanban/api/v1/auth_mfa.py` | `L191-L214` | `_has_admin_role_binding` SQL aligned identically with `policy.py` |
| `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql` | `L190-L287` | `CREATE OR REPLACE FUNCTION public.app_effective_principal_set_for(UUID)` and `app_effective_principal_set()` proving recursive `principal_group_closure` + active status + workspace allowlist fail-closed behavior |
| `kanban/tests/api/test_auth_mfa_fail_closed.py` | `L281-L365` | `_assert_non_bypass_kanban_app_rls` (`current_user == 'kanban_app'`, `rolsuper=False`, `rolbypassrls=False`, `FORCE RLS`) and `_seed_group_role_hierarchy` binding roles exclusively to `parent_group_id` (plus `L630-L715` cross-workspace `role_bindings` empty + `app_principal_has_role == True`) |
| `docs/qa/KAN-918/unit-test-results.txt` | `L1-L110` | Verbatim `pytest -v -W error` (every test uppercase `PASSED`, `87 passed`, `0` warnings, `EXIT=0`) and branch coverage (`policy.py` `99%`, `auth_mfa.py` `96%`, combined `97%`) |
| `docs/qa/KAN-918/build-check.txt` | `L1-L36` | Verbatim pure-ASCII (`lint-imports --no-logo`) static & security gates with `# [PASSED]` headers: `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `secret_scan_gate --full-history` (all `EXIT=0`) |

### Additional Modified and Test Files

Additional contract reference (not modified by KAN-918): `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql` (`L55-L120`, `CREATE OR REPLACE FUNCTION app_principal_has_role(uuid, text[])`).
Full commit-scoped diff: `docs/qa/KAN-918/git-diff.patch` (`L1-L631`).
Specialist reviews: `docs/qa/KAN-918/api-specialist-review.md` (native `backend-architect` `APPROVED`) and `docs/qa/KAN-918/ui-specialist-review.md` (`N/A - Non-UI Auth Policy Ticket`).

<details>
<summary>Manifest index only (do not open in Turn-1)</summary>

- `kanban/tests/api/test_auth_mfa_fail_closed.py`

</details>

## Direct Proof That Both New SQL Clauses Are Load-Bearing

1. **Group-closure clause (`OR principal_id = ANY(app_effective_principal_set())`):**
   - `p6_57_restrictive_rls_and_secdef_hardening.up.sql:L259-L266` queries `public.principal_group_closure` joined to `public.principals gp ON gp.id = pgc.ancestor_group_id AND gp.status = 'ACTIVE'` and returns `ARRAY[p_principal_id] || v_groups`.
   - `_seed_group_role_hierarchy` (`test_auth_mfa_fail_closed.py:L335-L364`) binds `WORKSPACE_ADMIN`, `PROJECT_ADMIN`, or `SERVER_ADMIN` exclusively to `parent_group_id`, NEVER directly to `user_id`. Therefore `principal_id = :p_id` alone matches 0 rows, and the tests asserting `403 MFA_ENROLLMENT_REQUIRED` / `403 AAL2_REQUIRED` / `200 OK` / `409 LAST_FACTOR` directly fail if the `OR principal_id = ANY(app_effective_principal_set())` clause is removed.
2. **Server-admin clause (`app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`):**
   - `test_nested_group_server_admin_cross_workspace_last_factor_and_aal2` (`test_auth_mfa_fail_closed.py:L668-L680`) asserts directly under non-bypass `kanban_app` in `secondary_ws_id` that `SELECT 1 FROM role_bindings LIMIT 1` returns `None` while `SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` returns `True` (with `principal.is_server_admin is False`).

## Summary of Changes & Exact Ticket Scope Boundary

- **Implemented strictly per `KAN-918` Scoped Technical Actions:**
  1. `kanban/auth/mfa/policy.py` (`L454-L473`, `require_admin_aal2`) includes `OR principal_id = ANY(app_effective_principal_set())` and scope-typed `((role = 'SERVER_ADMIN' AND scope_type = 'server') OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))`.
  2. `kanban/api/v1/auth_mfa.py` (`L191-L214`, `_has_admin_role_binding`) checks `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` alongside direct and group `role_bindings` with the identical scope-typed predicate.
- **Explicit Scope Boundary:** `KAN-918` covers aligning `require_admin_aal2` (`policy.py:454-466`) and `_has_admin_role_binding` (`auth_mfa.py:178-194`). Separate architectural enhancements discovered during read-only threat modeling (changing `delete_totp`'s workspace-binding semantics for non-`SERVER_ADMIN` admins holding roles in a different workspace than `principal.workspace_id`, intermediate-hop group status filtering inside migration `p6_57`, `rp_id`-scoped `domain_webauthn_credential_count` in `delete_totp`, and mock-escape-hatch cleanup in `kanban/api/deps.py`) are outside `KAN-918`'s scoped files and are NOT defects in the two modified functions.
