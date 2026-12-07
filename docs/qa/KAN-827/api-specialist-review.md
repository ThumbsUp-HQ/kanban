# API Specialist Review - KAN-827 (SEC-DOMAIN-008)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-827` (`[SEC-DOMAIN-008][HIGH] State Mutation on GET /docs/{project_ref} by Read-Only VIEWER and Cross-Tenant Workspace Enumeration / Timing-Floor Gaps`)
- **Commit Reviewed:** `40e445b4` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/services/docs.py](file:///home/adamoutler/kanban/kanban/services/docs.py)
- [kanban/api/v1/docs.py](file:///home/adamoutler/kanban/kanban/api/v1/docs.py)
- [kanban/api/v1/stickies.py](file:///home/adamoutler/kanban/kanban/api/v1/stickies.py)
- [kanban/api/v1/workspaces.py](file:///home/adamoutler/kanban/kanban/api/v1/workspaces.py)
- [kanban/api/v1/issue_csv.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_csv.py)
- [docs/qa/KAN-827/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-827/git-diff.patch)
- [docs/qa/KAN-827/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-827/unit-test-results.txt)
- [docs/qa/KAN-827/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-827/build-check.txt)

## Architecture & Security Evaluation

1. **Zero State Mutation on `GET` Doc Routes (`kanban/services/docs.py` & `kanban/api/v1/docs.py`):**
   - Splits read-only lookup (`_find_existing_doc_id()`) from write-authorized auto-creation in `_resolve_doc_id(..., caller=caller, allow_auto_create=...)`.
   - `get_doc()`, `update_doc()`, and `delete_doc()` pass `allow_auto_create=False`, eliminating DB writes triggered by read-only `VIEWER` callers on `GET`.
   - `get_doc_tree()` checks `require_capability(session, caller, proj_id, Capability.VIEW)` and `_ensure_doc_scope_feature()` when a project has no doc yet and returns an empty list `[]` without inserting DB rows.
   - `create_page()` passes `allow_auto_create=True`, and `_resolve_doc_id()` enforces `require_capability(session, caller, proj_id, Capability.EDIT)` before invoking `_auto_create_root_doc()`.

2. **Closure of Cross-Tenant Workspace Existence Oracles (`workspaces.py` & `issue_csv.py`):**
   - `_execute_workspace_switch_proc()` in `kanban/api/v1/workspaces.py` maps both `WORKSPACE_NOT_FOUND`/`P0002` and `FORBIDDEN`/`42501` to a uniform HTTP `404 WORKSPACE_NOT_FOUND` (`"Workspace not found."`), eliminating the `404` vs `403` workspace UUID enumeration oracle.
   - `download_workspace_import_template()` and `export_workspace_issues()` in `kanban/api/v1/issue_csv.py` verify `ws_row["id"] == caller.workspace_id` (and explicit `role_bindings` membership for the template route), returning uniform HTTP `404 WORKSPACE_NOT_FOUND`.

3. **Consistent Timing-Floor Side-Channel Protection:**
   - Wraps `list_docs`, `get_doc_tree`, `get_project_docs_tree`, `list_project_stickies`, `list_workspace_stickies`, `get_sticky`, and `switch_workspace_endpoint` in `async with timing_floor(floor_ms=25.0):`.

## Verification & Quality Gates
- **Standalone Security Suite (`test_sec_domain_008.py -q -W error`):** `4 passed in 5.20s`
- **Combined Docs/Stickies/Workspaces/CSV Regression (`-q -W error`):** `161 passed in 174.22s`
- **Coverage:** `kanban/api/v1/docs.py` **97%**, `kanban/api/v1/issue_csv.py` **95%**, `kanban/api/v1/stickies.py` **100%**, `kanban/api/v1/workspaces.py` **97%**, `kanban/services/docs.py` **95%**, `test_sec_domain_008.py` **100%** (combined **97%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3971` files), `mypy` (`1636` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all clean with exit code `0`.
