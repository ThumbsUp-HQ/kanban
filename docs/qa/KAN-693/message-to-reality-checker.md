## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/security/granular_permissions.py` | `L22-L32, L426-L497, L561-L573, L577-L604` | Primary Source |
| `kanban/tests/api/test_sec_rbac_003.py` | `L1-L669` | Test |

---

# Forensic Verification Proof Packet - KAN-693 (SEC-RBAC-003)

**Ticket:** KAN-693 (`[SEC-RBAC-003][CRITICAL] evaluate_granular_permissions Short-Circuits SERVER_ADMIN Before OBO, Scopes, and CredentialBoundary`)
**Branch:** `fix/KAN-693-granular-perm-boundary` (stacked on `fix/KAN-692-audit-shred-authz`)

## Requirement-to-Proof Traceability Matrix

| Requirement | Implementation Location | Verified Test Proof |
| :--- | :--- | :--- |
| Remove `is_server_admin` early-return short-circuit in `evaluate_granular_permissions` | `kanban/security/granular_permissions.py` L509-L557 (`is_server_admin` only seeds `perms = set(ALL_PERMISSIONS)` at L532-L533 before OBO/scope/boundary narrowing) | `kanban/tests/api/test_sec_rbac_003.py` (`test_case_1_active_server_admin_happy_path_non_regression`, `test_case_2_*`, `test_http_api_server_admin_narrowing_enforcement`) |
| Enforce principal `ACTIVE` status for both human caller and optional OBO agent | `kanban/security/granular_permissions.py` L443-L452 (`_passes_active_principals`), called at L496 & L517 | `kanban/tests/api/test_sec_rbac_003.py::test_case_2_deactivated_admin_and_obo_deactivated_agent_fail_closed` |
| Enforce `ephemeral_project_id` single-project confinement + fail-closed when `project_id is None and object_id is None` | `kanban/security/granular_permissions.py` L455-L466 (`_passes_ephemeral_scope`), L498-L501, L550-L554 (`perms -= WORKSPACE_PERMISSIONS`) | `kanban/tests/api/test_sec_rbac_003.py::test_case_2_server_admin_ephemeral_and_boundary_confinement` |
| Enforce `CredentialBoundary` workspace allowlist, project allowlist, and object-level project allowlist | `kanban/security/granular_permissions.py` L469-L485 (`_passes_boundary_scope`), L502-L505 | `kanban/tests/api/test_sec_rbac_003.py::test_case_2_server_admin_ephemeral_and_boundary_confinement` |
| Enforce OBO delegated agent permission intersection even when human caller is `SERVER_ADMIN` | `kanban/security/granular_permissions.py` L540-L544 (`perms = perms & agent_perms`) | `kanban/tests/api/test_sec_rbac_003.py::test_case_2_server_admin_obo_intersection_narrows_to_agent_role`, `test_http_api_server_admin_narrowing_enforcement` |
| Unconditionally apply `_filter_permissions_by_token_scope` and `_filter_permissions_by_boundary`, plus `WORKSPACE_PERMISSIONS` stripping when project-scoped | `kanban/security/granular_permissions.py` L547-L554; also fixed `_filter_permissions_by_boundary` L410-L421 so `Capability.EDIT` preserves `issue:create`, `issue:move_rank`, and `issue:copy` symmetrically with L328-L333 | `kanban/tests/api/test_sec_rbac_003.py::test_case_2_server_admin_token_scopes_narrow_permissions`, `test_case_2_server_admin_ephemeral_and_boundary_confinement`, `test_http_api_server_admin_narrowing_enforcement` |
| Parity on DB `app_principal_has_role` path, exception fallback, role/group/label/ACL union, and 404/403 discipline | `kanban/security/granular_permissions.py` L524-L537, L548-L584 | `kanban/tests/api/test_sec_rbac_003.py::test_case_3_db_role_check_fallback_and_non_admin_union`, `test_case_4_require_permissions_404_and_error_codes` |

## Verification Metrics

- **Targeted SEC-RBAC-003 Suite (`-W error`):** `8 passed in 1.13s` (0 warnings) in `kanban/tests/api/test_sec_rbac_003.py`
- **Combined RBAC + Security Regression Suite:** `351 passed in 62.77s` across `kanban/tests/api/test_sec_rbac_003.py`, `kanban/tests/api/test_granular_rbac_api.py`, and `kanban/tests/security/` (recorded in `docs/qa/KAN-693/unit-test-results.txt`)
- **Statement + Branch Coverage on `kanban/security/granular_permissions.py`:** `97%` (`207 stmts, 3 miss, 110 branches, 5 partial`)
- **Static Gates (all exited 0, recorded in `docs/qa/KAN-693/build-or-typecheck.txt` and `docs/qa/KAN-693/build-check.txt`):**
  - `uv run ruff check .`
  - `uv run ruff format --check .` (3587 files already formatted)
  - `uv run mypy` (1537 source files, 0 issues)
  - `uv run lint-imports` (2 contracts kept, 0 broken)
  - `uv run python -m scripts.check_no_dashes --all`

## Proof Packet Artifacts

- `docs/qa/KAN-693/git-diff.patch`
- `docs/qa/KAN-693/unit-test-results.txt`
- `docs/qa/KAN-693/build-check.txt`
- `docs/qa/KAN-693/build-or-typecheck.txt`
- `docs/qa/KAN-693/contract-sample.json`
- `docs/qa/KAN-693/message-to-reality-checker.md`
- `docs/qa/KAN-693/changed-files-manifest.txt` (`sha256sum -c` verified)
