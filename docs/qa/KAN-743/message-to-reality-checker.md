## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/admin/workspace_settings.py` | `L288-L344` | Primary Source |
| `kanban/security/boundary.py` | `L169-L180` | Primary Source |
| `kanban/security/permissions.py` | `L156-L180` | Primary Source |
| `kanban/tests/api/test_sec_rbac_010.py` | `L1-L479` | Test |
| `kanban/tests/security/test_credential_boundary_rest.py` | `L808-L815` | Test |

---

# Reality-Checker Forensic Proof Packet - KAN-743 (SEC-RBAC-010)

## Summary
- **Ticket:** `KAN-743` (`[SEC-RBAC-010][HIGH] CredentialBoundary CIDR Fail-Open, Project-Allowlist Escape on Workspace Objects, and Admin API-Key Fresh-AAL2 Bypass`, `CWE-636`, `A01:2021`)
- **Branch:** `fix/KAN-743-boundary-ip-aal2-hardening` (branched cleanly from `c0d3c246`)
- **Primary Modified Files:**
  - `kanban/security/boundary.py`
  - `kanban/security/permissions.py`
  - `kanban/api/v1/admin/workspace_settings.py`
  - `kanban/tests/security/test_credential_boundary_rest.py` (aligned stale `allows_ip(None)`/`""` assertions)
  - `kanban/tests/api/test_sec_rbac_010.py`

## Traceability Matrix (Requirement -> Code -> Test Proof)

1. **`CredentialBoundary.allows_ip` Fail-Closed on Missing Client IP (`kanban/security/boundary.py` `L169-L181`):**
   - When `self.allowed_cidrs` is non-empty and `client_ip` is `None`, `""`, or whitespace (`not client_ip or not client_ip.strip()`), `allows_ip` returns `False` (`L173-L174`) instead of failing open (`True`), while preserving `True` when `allowed_cidrs` is empty (`L171-L172`) and stripping whitespace on valid IPv4/IPv6 strings (`L176-L179`).
   - **Test Proof:** `test_case_1_authorized_happy_path_non_regression`, `test_case_2_cidr_fail_closed_workspace_obj_escape_and_api_key_aal2_bypass_closed`, and `test_case_4_boundary_limits_ipv6_freshness_threshold_and_rls_isolation` in `kanban/tests/api/test_sec_rbac_010.py`, plus `kanban/tests/security/test_credential_boundary_rest.py`.

2. **Project-Scoped Boundary Denies All Workspace-Level Objects (`kanban/security/permissions.py` `L149-L177`):**
   - `_check_boundary_project_allowlist` fails closed (`return False`) when `object_id` is absent from `ObjectRecord` (`L159-L160`) and when `target_proj_id is None` for any project-scoped or project-allowlist boundary (`L164-L172`), closing workspace-object escapes across views, stickies, docs, pages, and other `project_id IS NULL` objects.
   - **Test Proof:** `test_case_2_cidr_fail_closed_workspace_obj_escape_and_api_key_aal2_bypass_closed` (`ws_doc_id`, `ws_view_id`, `ws_sticky_id`, `issue_b`, missing UUID -> `Capability.NONE`) and `test_case_4_boundary_limits_ipv6_freshness_threshold_and_rls_isolation` (`kanban_app` FORCE RLS) in `kanban/tests/api/test_sec_rbac_010.py`.

3. **Require Interactive Fresh AAL2 Session for `trash_retention_days` (`kanban/api/v1/admin/workspace_settings.py` `L288-L339`):**
   - When `retention_changed` is `True`, `update_workspace_settings` now enforces `"session" in caller.token_scopes and not caller.is_mcp_credential and caller.credential_boundary is None` (`L289-L301`, returning `403 AAL2_REQUIRED` for admin API keys/MCP credentials even if `has_aal2_provenance=True`), followed unconditionally by `caller.aal_level >= _AAL2_MIN_LEVEL` (`L302-L308`) and `aal2_verified_at` 900s freshness (`L309-L339`). Non-retention settings via admin API keys continue to operate normally.
   - **Test Proof:** `test_case_1_authorized_happy_path_non_regression`, `test_case_2_cidr_fail_closed_workspace_obj_escape_and_api_key_aal2_bypass_closed`, `test_case_3_mode_parity_api_key_non_retention_and_boundary_helpers`, and `test_case_4_boundary_limits_ipv6_freshness_threshold_and_rls_isolation` in `kanban/tests/api/test_sec_rbac_010.py`.

## Verification Results

### Unit & Regression Tests (`docs/qa/KAN-743/unit-test-results.txt`)
- Targeted strict run (`pytest kanban/tests/api/test_sec_rbac_010.py -q -W error`): **`4 passed in 2.92s`** (`0` warnings).
- Combined regression + security run (`test_sec_rbac_010.py`, `test_workspace_settings.py`, `test_sec_rbac_001.py`, `test_entity_icons.py`, `kanban/tests/security/`): **`394 passed in 88.51s (0:01:28)`**.
- Coverage on touched modules:
  - `kanban/api/v1/admin/workspace_settings.py`: **`97%`** (`226` stmts, `1` miss, `78` branch, `7` partial)
  - `kanban/security/boundary.py`: **`100%`** (`122` stmts, `0` miss, `58` branch, `0` partial)
  - `kanban/security/permissions.py`: **`96%`** (`113` stmts, `3` miss, `44` branch, `1` partial)
  - `kanban/tests/api/test_sec_rbac_010.py`: **`99%`** (`151` stmts, `0` miss, `6` branch, `1` partial)
  - Combined `TOTAL`: **`98%`**

### Static Gates (`docs/qa/KAN-743/build-check.txt`)
- `uv run ruff check .` -> exit `0`
- `uv run ruff format --check .` -> `3983 files already formatted`, exit `0`
- `uv run mypy` -> `Success: no issues found in 1642 source files`, exit `0`
- `uv run lint-imports` -> `Contracts: 2 kept, 0 broken` (`1453` files), exit `0`
- `uv run python -m scripts.check_no_dashes --all` -> exit `0`

## Proof Packet Files (`docs/qa/KAN-743/`)
- `docs/qa/KAN-743/git-diff.patch` (diffed strictly against `c0d3c246`)
- `docs/qa/KAN-743/unit-test-results.txt`
- `docs/qa/KAN-743/build-check.txt`
- `docs/qa/KAN-743/contract-sample.json`
- `docs/qa/KAN-743/message-to-reality-checker.md`
- `docs/qa/KAN-743/changed-files-manifest.txt`

## Specialist Review Note
