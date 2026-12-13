## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/security/granular_permissions.py` | `L228-L633` | Primary Source |
| `kanban/tests/api/test_sec_rbac_003.py` | `L127-L140, L178-L185, L239-L286, L432-L449` | Test |
| `kanban/tests/api/test_sec_rbac_011.py` | `L1-L565` | Test |
| `kanban/tests/api/test_workspaces_api.py` | `L684-L690, L728-L734, L773-L779` | Test |
| `kanban/tests/attachments/test_attachments_api.py` | `L1107-L1113, L1133-L1139` | Test |

---

# Verification Packet for KAN-779 (SEC-RBAC-011)

## Summary of Changes

Closed `SEC-RBAC-011` (`CWE-863`, `A01:2021`) in [granular_permissions.py](../../kanban/security/granular_permissions.py), branched cleanly from `fix/KAN-741-rbac-reserved-slug-escalation` (`c9b1c96d`) onto `fix/KAN-779-granular-permissions-deny-scope`.

## Requirement-to-Proof Matrix

1. **Subtract explicit `ResourceAclEntry` `DENY` and `RbacRolePermission` `DENY` after unioning `ALLOW` sources:**
   - Extracted shared helper `_capability_mask_to_granular_permissions(mask)` (`kanban/security/granular_permissions.py#L231-L258`) and tracked both `granted` (`ALLOW` union) and `denied` (`DENY` union) across `RbacRolePermission.effect.in_(("ALLOW", "DENY"))` (`L317-L334`) and `ResourceAclEntry` (`L355-L371`), returning `granted - denied` (`L373`). Removed early `SERVER_ADMIN` return (`L285-L286`) so explicit `DENY` rules subtract cleanly even from `SERVER_ADMIN` role bindings.
   - Proven by `test_case_2a_explicit_deny_overrides_role_and_acl_allows` in `kanban/tests/api/test_sec_rbac_011.py` and Case 14 in `kanban/tests/attachments/test_attachments_api.py`.

2. **Prevent project-scoped `RoleBinding` leak when `project_id is None`:**
   - Updated `PROJECT_ADMIN`, `WORKSPACE_MEMBER`/`MEMBER`, and `VIEWER` role checks (`kanban/security/granular_permissions.py#L289-L297`) from `rb.project_id is None or project_id is None or rb.project_id == project_id` to `rb.project_id is None or rb.project_id == project_id`. Also guarded `PrincipalRoleLabel` and `RbacRolePermission` scope clauses (`L301-L314`) when `project_id is None`.
   - Proven by `test_case_2b_project_role_no_leak_and_fail_closed_scopes_boundaries` and `test_case_3_http_and_evaluator_mode_parity` (`PATCH /api/v1/workspaces/{ws_id}` returning `403` for `PROJECT_ADMIN`) in `kanban/tests/api/test_sec_rbac_011.py`.

3. **Fail closed on empty `token_scopes` and restrict `write` scopes:**
   - Updated `_filter_permissions_by_token_scope` (`kanban/security/granular_permissions.py#L385-L426`) to return `set()` on empty `token_scopes` (`L390-L391`) and excluded `_WRITE_EXCLUDED_ISSUE_PERMISSIONS` (`issue:delete`, `issue:archive`, `issue:manage_acl`, `L376-L382`) from `write`, `agent:write`, and `docs:write` (`L413-L417`).
   - Proven by `test_case_2b_project_role_no_leak_and_fail_closed_scopes_boundaries`, `test_case_3_http_and_evaluator_mode_parity` (`POST /api/v1/issues/{key}/archive` blocked with `403` under `write` scope), `kanban/tests/api/test_sec_rbac_003.py`, and aligned `token_scopes` fixtures in `kanban/tests/api/test_workspaces_api.py`.

4. **Enforce boundary workspace/project allowlists and reject unknown permission keys:**
   - Updated `_filter_permissions_by_boundary` (`kanban/security/granular_permissions.py#L429-L487`) to accept `workspace_id` and `project_id`, enforce `allows_workspace(workspace_id)` (`L439-L442`) and `allows_project(project_id)` (`L444-L447`), intersect `permissions & ALL_PERMISSIONS` when `capability_mask is None` (`L450-L451`), and remove the unknown-key passthrough (`perm not in ...`) from the bitmask filter loop (`L455-L485`). Forwarded `workspace_id` and `project_id` in `evaluate_granular_permissions` (`L595-L597`).
   - Proven by `test_case_2b_project_role_no_leak_and_fail_closed_scopes_boundaries`, `test_case_3_http_and_evaluator_mode_parity` (`POST /api/v1/projects/{proj_id}/issues` returning `404` when project missing from boundary allowlist), and `kanban/tests/api/test_sec_rbac_003.py`.

5. **Enforce anti-enumeration `404` whenever `issue:view` is missing:**
   - Updated `require_permissions` (`kanban/security/granular_permissions.py#L630-L631`) to invoke `not_found()` whenever `GranularPermission.ISSUE_VIEW.value in missing` regardless of `object_readable`.
   - Proven by `test_case_2a_explicit_deny_overrides_role_and_acl_allows` (`object_readable=True` + explicit `Capability.VIEW` `DENY` -> `404 NOT_FOUND`) and `kanban/tests/api/test_sec_rbac_003.py`.

## Verification Artifacts

- `docs/qa/KAN-779/unit-test-results.txt`: `5 passed in 1.44s` standalone (`test_sec_rbac_011.py`, `-q -W error`) and `74 passed in 79.86s` across 10 RBAC/Workspaces/Attachments suites (`-q -W error`, `98%` coverage on `granular_permissions.py`, `99%` on `test_sec_rbac_011.py`, `99%` on `test_sec_rbac_003.py`, `99%` on `test_workspaces_api.py`, `100%` on `test_attachments_api.py`).
- `docs/qa/KAN-779/build-check.txt`: All 5 static gates passed (`ruff check .`, `ruff format --check .` 3794 files, `mypy` 1585 files, `lint-imports` 2 kept / 0 broken, `python -m scripts.check_no_dashes --all`).
- `docs/qa/KAN-779/contract-sample.json`: Canonical contract specification for `SEC-RBAC-011`.
- `docs/qa/KAN-779/git-diff.patch`: Clean unified diff generated via `git diff --cached c9b1c96d`.
- `docs/qa/KAN-779/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
