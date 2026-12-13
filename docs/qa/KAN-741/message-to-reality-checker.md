## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/admin/principals.py` | `L23-L29, L499-L536` | Primary Source |
| `kanban/api/v1/admin/rbac.py` | `L30-L36, L184-L192, L231-L250, L261-L279, L479-L485` | Primary Source |
| `kanban/security/granular_permissions.py` | `L209-L218, L346-L353` | Primary Source |
| `kanban/tests/api/test_sec_rbac_008.py` | `L1-L340` | Test |

---

# Reality-Checker Forensic Proof Packet - KAN-741 (SEC-RBAC-008)

## Summary
- **Ticket:** `KAN-741` (`[SEC-RBAC-008][HIGH] WORKSPACE_ADMIN Can Mint ALL_PERMISSIONS via Custom Role Slug Hijacking ('SERVER_ADMIN')`, `CWE-269`, `A01:2021`)
- **Branch:** `fix/KAN-741-rbac-reserved-slug-escalation` (branched directly from `fix/KAN-740-rbac-role-labels-escalation` at `c6a72d4f`)
- **Primary Modified Files:**
  - `kanban/api/v1/admin/rbac.py`
  - `kanban/api/v1/admin/principals.py`
  - `kanban/security/granular_permissions.py`
  - `kanban/tests/api/test_sec_rbac_008.py`

## Traceability Matrix (Requirement -> Code -> Test Proof)

1. **Restrict `DEFAULT_BUILTIN_ROLE_PERMISSIONS` Fallback to `is_system=True` (`kanban/security/granular_permissions.py` & `kanban/api/v1/admin/rbac.py`):**
   - Added `RESERVED_BUILTIN_ROLE_SLUGS` (`L209-L211` in `kanban/security/granular_permissions.py`) covering all lowercased keys in `DEFAULT_BUILTIN_ROLE_PERMISSIONS` plus `"server-admin"` and `"system_admin"`.
   - Updated `_evaluate_single_principal_permissions` (`L306-L312` in `kanban/security/granular_permissions.py`) to skip non-system roles (`if not role_obj.is_system: continue`) before consulting `DEFAULT_BUILTIN_ROLE_PERMISSIONS`.
   - Updated `list_roles_endpoint`, `create_role_endpoint` (`L264-L269`), and `get_role_permissions_endpoint` in `kanban/api/v1/admin/rbac.py` to also gate `DEFAULT_BUILTIN_ROLE_PERMISSIONS` fallback strictly on `is_system=True`.
   - **Test Proof:** `test_case_1_authorized_happy_path_non_regression`, `test_case_2_reserved_slug_hijacking_and_non_system_fallback_closed`, and `test_case_3_mode_parity_list_and_get_permissions_is_system_gate` in `kanban/tests/api/test_sec_rbac_008.py`.

2. **Reject Reserved Built-In Slugs Case-Insensitively in `create_role_endpoint` (`kanban/api/v1/admin/rbac.py` `L234-L246`, `L276`):**
   - Normalizes `raw_slug = body.slug.strip() if body.slug is not None else _slugify(body.name)` and `normalized_slug = raw_slug.lower()`.
   - Rejects empty slugs and any case/hyphen/underscore variant matching `RESERVED_BUILTIN_ROLE_SLUGS` (`422 RESERVED_ROLE_SLUG`) before creating `new_role`, and persists `base_slug = normalized_slug`.
   - **Test Proof:** `test_case_2_reserved_slug_hijacking_and_non_system_fallback_closed` and `test_case_4_slug_boundary_limits_and_rls_rollback_safety` in `kanban/tests/api/test_sec_rbac_008.py`.

3. **Enforce Built-In Effective Permissions and Server Slug Matching in `_check_role_label_escalation` (`kanban/api/v1/admin/principals.py` `L498-L542`):**
   - Normalizes `role.slug.lower()` against `{"system-admin", "server_admin", "server-admin"}` and `(role.system_role or "").upper() == "SERVER_ADMIN"` (`L502-L512`).
   - When `role.is_system` is `True` and caller is not `SERVER_ADMIN`, checks `DEFAULT_BUILTIN_ROLE_PERMISSIONS` for `role.slug` and `role.system_role` and blocks assignment/unbinding whenever any effective built-in permission starts with `"workspace:"` or equals `"*"` (`L513-L527`), alongside explicit DB `ALLOW` `workspace:%` / `*` rows (`L528-L542`).
   - **Test Proof:** `test_case_1_authorized_happy_path_non_regression` and `test_case_2_reserved_slug_hijacking_and_non_system_fallback_closed` in `kanban/tests/api/test_sec_rbac_008.py`.

## Verification Results

### Unit & Regression Tests (`docs/qa/KAN-741/unit-test-results.txt`)
- Targeted strict run (`pytest kanban/tests/api/test_sec_rbac_008.py -q -W error`): **`4 passed in 3.23s`** (`0` warnings).
- Combined regression + security run (`test_sec_rbac_008.py`, `test_sec_rbac_007.py`, `test_sec_rbac_004.py`, `test_sec_rbac_003.py`, `test_granular_rbac_api.py`, `test_admin_principals.py`, `test_workspaces_api.py`, `kanban/tests/security/`): **`394 passed in 118.95s (0:01:58)`**.
- Coverage on touched modules:
  - `kanban/api/v1/admin/principals.py`: **`96%`** (`207` stmts, `4` miss, `52` branch, `6` partial)
  - `kanban/api/v1/admin/rbac.py`: **`98%`** (`220` stmts, `1` miss, `74` branch, `6` partial)
  - `kanban/security/granular_permissions.py`: **`97%`** (`210` stmts, `3` miss, `112` branch, `7` partial)
  - `kanban/tests/api/test_sec_rbac_008.py`: **`98%`** (`118` stmts, `0` miss, `8` branch, `2` partial)
  - Combined `TOTAL`: **`97%`**

### Static Gates (`docs/qa/KAN-741/build-check.txt`)
- `uv run ruff check .` -> exit `0`
- `uv run ruff format --check .` -> `3792 files already formatted`, exit `0`
- `uv run mypy` -> `Success: no issues found in 1584 source files`, exit `0`
- `uv run lint-imports` -> `Contracts: 2 kept, 0 broken` (`1395` files), exit `0`
- `uv run python -m scripts.check_no_dashes --all` -> exit `0`

## Proof Packet Files (`docs/qa/KAN-741/`)
- `docs/qa/KAN-741/git-diff.patch` (diffed strictly against `fix/KAN-740-rbac-role-labels-escalation` `c6a72d4f`)
- `docs/qa/KAN-741/unit-test-results.txt`
- `docs/qa/KAN-741/build-check.txt`
- `docs/qa/KAN-741/contract-sample.json`
- `docs/qa/KAN-741/message-to-reality-checker.md`
- `docs/qa/KAN-741/changed-files-manifest.txt`

## Specialist Review Note
