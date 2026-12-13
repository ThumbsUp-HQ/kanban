## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/docs.py` | `L44-L51, L69-L76, L118-L131, L162-L167` | Primary Source |
| `kanban/api/v1/issue_csv.py` | `L258-L264, L269-L296, L538-L549` | Primary Source |
| `kanban/api/v1/stickies.py` | `L44-L53, L91-L98, L113-L124` | Primary Source |
| `kanban/api/v1/workspaces.py` | `L444-L468, L482-L568` | Primary Source |
| `kanban/services/docs.py` | `L313-L1277` | Primary Source |
| `kanban/tests/api/test_auto_created_root_doc.py` | `L63-L69, L77-L83` | Test |
| `kanban/tests/api/test_sec_domain_008.py` | `L1-L525` | Test |
| `kanban/tests/api/test_workspaces_api.py` | `L384-L400, L592-L607, L660-L666` | Test |
| `kanban/tests/security/test_workspace_switch_isolation.py` | `L225-L232, L293-L310` | Test |

---

# Verification Packet for KAN-827 (SEC-DOMAIN-008)

- **Branch:** `fix/KAN-827-docs-switch-timing-oracle` (branched cleanly from `fix/KAN-820-csv-aes-zip-bounds` / `63945515`)
- **Vulnerability:** `SEC-DOMAIN-008` (`CWE-200`) - State mutation on `GET /docs/{project_ref}` by read-only `VIEWER` and cross-tenant workspace enumeration / timing-floor gaps.

## Implemented Fixes

1. **Zero DB Mutation on GET Requests (`kanban/services/docs.py`, `kanban/api/v1/docs.py`):**
   - Extracted `_resolve_project_ref` and `_find_existing_doc_id` in `kanban/services/docs.py` and updated `_resolve_doc_id(..., *, caller=None, allow_auto_create=True)` so read/update/delete routes (`get_doc`, `update_doc`, `delete_doc`) pass `allow_auto_create=False` and fail closed (`404 NOT_FOUND`) without calling `_auto_create_root_doc`.
   - When `allow_auto_create=True` on write path `create_page`, `_resolve_doc_id` enforces `require_capability(session, caller, proj_id, Capability.EDIT)` and `_ensure_doc_scope_feature` before calling `_auto_create_root_doc`.
   - Updated `get_doc_tree` in `kanban/services/docs.py` to resolve `(doc_id, proj_id)` via `_find_existing_doc_id`: when `proj_id` exists with zero docs, enforces `require_capability(session, caller, proj_id, Capability.VIEW)` + `_ensure_doc_scope_feature` and returns `[]` cleanly with zero DB writes.
   - Removed the redundant pre-call to `svc.get_doc(...)` in `kanban/api/v1/docs.py` `get_doc_tree` and `create_page` so `GET /api/v1/docs/{project_ref}/tree` returns `200 []` (empty tree, zero DB writes) and `POST /api/v1/docs/{project_ref}/pages` continues auto-creating the root doc only for write-capable callers.

2. **Uniform 404 Cross-Tenant Enumeration Prevention (`kanban/api/v1/workspaces.py`, `kanban/api/v1/issue_csv.py`):**
   - Updated `_execute_workspace_switch_proc` in `kanban/api/v1/workspaces.py` so both `WORKSPACE_NOT_FOUND`/`P0002` and `FORBIDDEN`/`42501` (and empty result) raise identical uniform HTTP `404 WORKSPACE_NOT_FOUND` (`detail="Workspace not found."`), eliminating the 404 vs 403 workspace existence oracle. Wrapped `switch_workspace_endpoint` in `timing_floor(floor_ms=25.0)`.
   - Updated `download_workspace_import_template` in `kanban/api/v1/issue_csv.py` to enforce `ws_row["id"] == caller.workspace_id` AND explicit membership in `role_bindings` (`WHERE workspace_id = :ws_id AND principal_id = :pid LIMIT 1`), raising uniform `404 WORKSPACE_NOT_FOUND` (`detail="Workspace not found."`) on missing, cross-tenant, or unbound principals. Also enforced `ws_row["id"] == caller.workspace_id` with uniform 404 in `export_workspace_issues`.

3. **Consistent 25ms Timing Floors (`kanban/api/v1/docs.py`, `kanban/api/v1/stickies.py`, `kanban/api/v1/workspaces.py`):**
   - Wrapped `list_docs`, `get_doc_tree`, and `get_project_docs_tree` in `kanban/api/v1/docs.py` and `list_project_stickies`, `list_workspace_stickies`, and `get_sticky` in `kanban/api/v1/stickies.py` inside `async with timing_floor(floor_ms=25.0):`.

4. **Test Alignment & Security Regression Suite (`kanban/tests/api/test_sec_domain_008.py`):**
   - Aligned stale pre-KAN-827 assertions in `test_auto_created_root_doc.py` (GET does not auto-create DB row), `test_workspaces_api.py` (3 unauthorized switch assertions updated from 403 to uniform 404), and `test_workspace_switch_isolation.py` (3 unauthorized switch assertions updated from 403 to uniform 404).
   - Added 4 standalone tests (`4 passed in 5.20s`, `-W error`) in `kanban/tests/api/test_sec_domain_008.py`.

## Verification Summary

- **Standalone suite:** `uv run pytest kanban/tests/api/test_sec_domain_008.py -q -W error` -> `4 passed in 5.20s`
- **Combined 17-suite regression (`unit-test-results.txt`):** `161 passed in 174.22s (0:02:54)` with 0 warnings (`-W error`)
- **Branch + Statement Coverage:**
  - `kanban/api/v1/docs.py`: `97%`
  - `kanban/api/v1/issue_csv.py`: `95%`
  - `kanban/api/v1/stickies.py`: `100%`
  - `kanban/api/v1/workspaces.py`: `97%`
  - `kanban/services/docs.py`: `95%`
  - `kanban/tests/api/test_sec_domain_008.py`: `100%`
  - Combined TOTAL: `97%`
- **Static Gates (`build-check.txt` / `build-or-typecheck.txt`):** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all` all exit `0`.
