## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/admin/principal_service.py` | `L22-L1544` | Primary Source |
| `kanban/tests/api/test_sec_rbac_005.py` | `L1-L430` | Test |

---

# Reality-Checker Forensic Proof Packet - KAN-708 (SEC-RBAC-005)

## Summary
- **Ticket:** `KAN-708` (`[SEC-RBAC-005][HIGH] WORKSPACE_ADMIN Can Take Over, Deactivate, or Unbind SERVER_ADMIN Accounts and Escalate via Group Injection`, `CWE-269`, `A01:2021`)
- **Branch:** `fix/KAN-708-principal-tier-dominance` (branched cleanly from `22393015`)
- **Primary Modified Files:**
  - `kanban/admin/principal_service.py`
  - `kanban/tests/api/test_sec_rbac_005.py`

## Traceability Matrix (Requirement -> Code -> Test Proof)

1. **Caller-Tier Dominance Helpers (`kanban/admin/principal_service.py`):**
   - `_is_verified_workspace_or_server_admin` (`L82-L110`): Checks whether `actor_id` is `ACTIVE` and holds an `ALLOW` `SERVER_ADMIN` or `WORKSPACE_ADMIN` role binding (directly or via `PrincipalGroupClosure`), plus a verified human credential (`human_verify_level > 0`) for non-system human accounts.
   - `_principal_group_closure_ids` (`L113-L130`): Resolves the transitive group closure for a principal via `PrincipalGroupClosure`.
   - `_principal_holds_server_admin` (`L133-L163`): Determines whether a target principal holds `SERVER_ADMIN` either via `RoleBinding` (`rbac_role == RbacRole.SERVER_ADMIN`) or via transitive `PrincipalRoleLabel` -> `RbacRoleModel` -> `RbacRolePermission` (`ALLOW` wildcard `*` or `workspace:*`).
   - `_require_server_admin_for_target` (`L166-L181`): Raises `PermissionError` if the target holds `SERVER_ADMIN` (directly or via groups) and the caller does not satisfy `is_verified_server_admin`.
   - `_require_group_dominance` (`L184-L248`): Enforces caller-tier dominance when adding a member to a target group by checking all ancestor groups (`PrincipalGroupClosure`) for `SERVER_ADMIN` or `workspace:*` `ALLOW` role labels (requiring `is_verified_server_admin`) and `WORKSPACE_ADMIN` role bindings/labels (requiring `_is_verified_workspace_or_server_admin`).

2. **Password Reset Dominance Guard (`reset_password` in `kanban/admin/principal_service.py`):**
   - Calls `_require_server_admin_for_target(session, workspace_id, actor_id, target_id)` prior to `get_auth_pepper()`, `kb_auth.local_set_password_hash`, or `SET LOCAL app.is_setup_claim = 'true'` + `kb_auth.local_admin_create`.
   - **Test Proof:** `test_workspace_admin_cannot_reset_server_admin_password` in `kanban/tests/api/test_sec_rbac_005.py` (verifies `403`, unchanged password hash, and `SERVER_ADMIN` can still authenticate with original credentials).

3. **Principal Update / Deactivation Dominance Guard (`update_principal` in `kanban/admin/principal_service.py`):**
   - Calls `_require_server_admin_for_target` at `L1019-L1024` before updating `display_name`, mutating `status` (`DISABLED`/`ACTIVE`), or revoking sessions/MCP API keys.
   - **Test Proof:** `test_workspace_admin_cannot_deactivate_or_modify_server_admin` in `kanban/tests/api/test_sec_rbac_005.py` (verifies `403`, `SERVER_ADMIN` remains `ACTIVE`, display name unchanged, and sessions remain intact).

4. **Group Injection Dominance Guard (`add_group_member` in `kanban/admin/principal_service.py`):**
   - Calls `_require_group_dominance(session, workspace_id, actor_id, group_id)` before inserting `PrincipalGroupEdge`, blocking non-`SERVER_ADMIN` actors from adding principals to any group (or child group) whose ancestor closure carries `SERVER_ADMIN` or `workspace:*` `ALLOW` permissions, and verifying `WORKSPACE_ADMIN` dominance for `WORKSPACE_ADMIN` groups.
   - **Test Proof:** `test_workspace_admin_cannot_inject_into_server_admin_group` in `kanban/tests/api/test_sec_rbac_005.py` (verifies `403` on both direct and nested subgroup membership injection, and no `PrincipalGroupEdge` row created).

5. **Role Unbind Dominance Guard (`unbind_role` in `kanban/admin/principal_service.py`):**
   - Checks `is_verified_server_admin` when `rbac_role == RbacRole.SERVER_ADMIN` (`L1455-L1462`) and calls `_require_server_admin_for_target` (`L1463-L1468`) prior to the `admin_count == 0` anti-lockout check (`L1471-L1485`) and `delete(RoleBinding)`.
   - **Test Proof:** `test_workspace_admin_cannot_unbind_server_admin_role` in `kanban/tests/api/test_sec_rbac_005.py` (verifies `403` even when multiple `SERVER_ADMIN` accounts exist, and target `RoleBinding` remains intact).

## Verification Results

### Unit & Regression Tests (`docs/qa/KAN-708/unit-test-results.txt`)
- Targeted strict run (`pytest kanban/tests/api/test_sec_rbac_005.py -W error -q`): **`4 passed in 2.31s`** (`0` warnings).
- Combined regression + security run (`test_sec_rbac_005.py`, `test_sec_rbac_004.py`, `test_admin_principals.py`, `test_granular_rbac_api.py`, `test_auth_use_cases.py`, `kanban/tests/security/`): **`378 passed in 129.58s (0:02:09)`**.
- Coverage on touched modules:
  - `kanban/admin/principal_service.py`: **`96%`** (`484` stmts, `10` miss, `184` branches, `12` partial)
  - `kanban/tests/api/test_sec_rbac_005.py`: **`99%`** (`169` stmts, `0` miss, `10` branches, `2` partial)
  - Combined `TOTAL`: **`97%`**

### Static Gates (`docs/qa/KAN-708/build-or-typecheck.txt` & `docs/qa/KAN-708/build-check.txt`)
- `uv run ruff check .` -> exit `0`
- `uv run ruff format --check .` -> `3790 files already formatted`, exit `0`
- `uv run mypy` -> `Success: no issues found in 1583 source files`, exit `0`
- `uv run lint-imports` -> `Contracts: 2 kept, 0 broken` (`1394` files), exit `0`
- `uv run python -m scripts.check_no_dashes --all` -> exit `0`

## Proof Packet Files (`docs/qa/KAN-708/`)
- `docs/qa/KAN-708/git-diff.patch`
- `docs/qa/KAN-708/unit-test-results.txt`
- `docs/qa/KAN-708/build-check.txt`
- `docs/qa/KAN-708/build-or-typecheck.txt`
- `docs/qa/KAN-708/contract-sample.json`
- `docs/qa/KAN-708/message-to-reality-checker.md`
- `docs/qa/KAN-708/changed-files-manifest.txt`

## Specialist Review Note
