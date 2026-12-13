## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/admin/principals.py` | `L17-L755` | Primary Source |
| `kanban/api/v1/admin/rbac.py` | `L86-L679` | Primary Source |
| `kanban/tests/api/test_sec_rbac_007.py` | `L1-L579` | Test |

---

# Reality-Checker Forensic Proof Packet - KAN-740 (SEC-RBAC-007)

## Summary
- **Ticket:** `KAN-740` (`[SEC-RBAC-007][HIGH] Foreign role_id Escalation Bypass in Batch Role-Labels and System Role Tampering by WORKSPACE_ADMIN`, `CWE-863`, `A01:2021`)
- **Branch:** `fix/KAN-740-rbac-role-labels-escalation` (branched cleanly from `22393015`)
- **Primary Modified Files:**
  - `kanban/api/v1/admin/principals.py`
  - `kanban/api/v1/admin/rbac.py`
  - `kanban/tests/api/test_sec_rbac_007.py`

## Traceability Matrix (Requirement -> Code -> Test Proof)

1. **Workspace Ownership & Foreign `role_id` Resolution in Role-Label Endpoints (`kanban/api/v1/admin/principals.py`):**
   - Added `_require_principal_in_workspace` (`L472-L483`) failing closed with `404 NOT_FOUND` if `principal_id` is absent or belongs to another workspace, enforced across `assign_principal_role_label_endpoint` (`L583`), `batch_set_principal_role_labels_endpoint` (`L632`), and `remove_principal_role_label_endpoint` (`L730`).
   - Updated `batch_set_principal_role_labels_endpoint` (`L634-L650`) to resolve every UUID in `set(body.role_ids)` against `RbacRoleModel.workspace_id == caller.workspace_id` before any escalation check, deletion, or insertion, failing closed atomically with `404 NOT_FOUND` if any `role_id` is missing or foreign.
   - Bounded `BatchSetRoleLabelsRequest.role_ids` to `max_length=100` (`L468`).
   - **Test Proof:** `test_case_1_authorized_happy_path_non_regression`, `test_case_2_foreign_role_principal_clone_and_system_role_bypass_closed`, and `test_case_4_boundary_limits_and_rls_rollback_safety` in `kanban/tests/api/test_sec_rbac_007.py`.

2. **System Role Tampering Guards in `set_role_permissions_endpoint`, `batch_update_role_permissions_endpoint`, and `update_role_endpoint` (`kanban/api/v1/admin/rbac.py`):**
   - Added `_is_protected_system_role` (`L144-L145`) matching `role.is_system`, `role.slug == "system-admin"`, or `role.system_role == "SERVER_ADMIN"`.
   - Enforced `_is_protected_system_role` for non-`SERVER_ADMIN` callers in `update_role_endpoint` (`L347-L355`, `403 WORKSPACE_PERMISSION_LOCKED`), `set_role_permissions_endpoint` (`L489-L496`, `403 SYSTEM_ROLE_PROTECTED`), and `batch_update_role_permissions_endpoint` (`L599-L625`, `404 NOT_FOUND` if any `role_id` in `body.role_ids` is missing/foreign and `403 SYSTEM_ROLE_PROTECTED` atomically before any batch update).
   - Scoped `RbacRolePermission` queries and deletes in `list_roles_endpoint`, `set_role_permissions_endpoint`, and `batch_update_role_permissions_endpoint` by `workspace_id == caller.workspace_id`, replaced deprecated `HTTP_422_UNPROCESSABLE_ENTITY` with `HTTP_422_UNPROCESSABLE_CONTENT`, and bounded `SetRolePermissionsRequest.permissions` (`max_length=200`) and `BatchUpdatePermissionsRequest.role_ids` (`min_length=1, max_length=100`).
   - **Test Proof:** `test_case_1_authorized_happy_path_non_regression`, `test_case_2_foreign_role_principal_clone_and_system_role_bypass_closed`, `test_case_3_edge_modes_fallbacks_and_error_branches`, and `test_case_4_boundary_limits_and_rls_rollback_safety` in `kanban/tests/api/test_sec_rbac_007.py`.

3. **Workspace-Scoped `clone_from_role_id` (`kanban/api/v1/admin/rbac.py` `L233-L255`):**
   - Validates `src_role` via `session.get(RbacRoleModel, body.clone_from_role_id)` and `src_role.workspace_id == caller.workspace_id` BEFORE inserting `new_role` or flushing, failing closed with `404 NOT_FOUND` on cross-workspace or missing source roles while preserving intra-workspace cloning with `workspace:*` stripping for `WORKSPACE_ADMIN`.
   - **Test Proof:** `test_case_2_foreign_role_principal_clone_and_system_role_bypass_closed` (`res_clone_foreign` 404 + zero `cloned-foreign` rows) and `test_case_3_edge_modes_fallbacks_and_error_branches` (in-workspace built-in clone fallback).

## Verification Results

### Unit & Regression Tests (`docs/qa/KAN-740/unit-test-results.txt`)
- Targeted strict run (`pytest kanban/tests/api/test_sec_rbac_007.py -q -W error`): **`4 passed in 3.21s`** (`0` warnings).
- Combined regression + security run (`test_sec_rbac_007.py`, `test_admin_principals.py`, `test_granular_rbac_api.py`, `test_sec_rbac_004.py`, `kanban/tests/security/`): **`368 passed in 90.99s (0:01:30)`**.
- Coverage on touched modules:
  - `kanban/api/v1/admin/principals.py`: **`96%`** (`202` stmts, `4` miss, `48` branch, `6` partial)
  - `kanban/api/v1/admin/rbac.py`: **`98%`** (`216` stmts, `1` miss, `72` branch, `6` partial)
  - `kanban/tests/api/test_sec_rbac_007.py`: **`99%`** (`195` stmts, `0` miss, `6` branch, `2` partial)
  - Combined `TOTAL`: **`97%`**

### Static Gates (`docs/qa/KAN-740/build-check.txt`)
- `uv run ruff check .` -> exit `0`
- `uv run ruff format --check .` -> `3790 files already formatted`, exit `0`
- `uv run mypy` -> `Success: no issues found in 1583 source files`, exit `0`
- `uv run lint-imports` -> `Contracts: 2 kept, 0 broken` (`1394` files), exit `0`
- `uv run python -m scripts.check_no_dashes --all` -> exit `0`

## Proof Packet Files (`docs/qa/KAN-740/`)
- `docs/qa/KAN-740/git-diff.patch`
- `docs/qa/KAN-740/unit-test-results.txt`
- `docs/qa/KAN-740/build-check.txt`
- `docs/qa/KAN-740/contract-sample.json`
- `docs/qa/KAN-740/message-to-reality-checker.md`
- `docs/qa/KAN-740/changed-files-manifest.txt`

## Specialist Review Note
