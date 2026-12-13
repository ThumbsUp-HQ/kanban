## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/csv/issue_csv.py` | `L63-L94, L437-L497` | Primary Source |
| `kanban/api/v1/issue_csv.py` | `L12-L17, L53-L59, L314-L448, L551-L553, L621-L639` | Primary Source |
| `kanban/tests/api/test_sec_domain_012.py` | `L1-L810` | Test |

---

# Verification Packet for KAN-637 (SEC-DOMAIN-012)

- **Branch:** `fix/KAN-637-sec`
- **Vulnerability:** `SEC-DOMAIN-012` (`CWE-639`) - Cross-project issue key confusion on CSV import update and bare sequence-ID filter / caller.workspace_id hardcoding on workspace CSV export.

## Implemented Fixes

1. **Project Prefix Validation and UUID Reference Binding in CSV Import (`kanban/csv/issue_csv.py`):**
   - Added `_parse_project_issue_key(issue_key, project_identifier)` to reject keys missing a hyphen, keys whose project prefix does not strictly match `project.identifier`, non-digit sequence suffixes, and out-of-range sequence IDs (`<= 0` or `> 2147483647`), appending an `ImportRowError` on column `"key"` and rolling back the batch savepoint atomically.
   - Updated `process_issue_import` to pass `str(existing_issue.id)` (canonical issue UUID) rather than the raw CSV `issue_key` to `issue_svc.update_issue`.

2. **Explicit Workspace Scope Verification and Exact Tuple/UUID Export Filtering (`kanban/api/v1/issue_csv.py`):**
   - Added `_verify_workspace_membership(session, caller, workspace_id)` checking `caller.credential_boundary.allows_workspace(workspace_id)`, active `role_bindings` membership (direct or via `app_effective_principal_set()`), or `SERVER_ADMIN` role, returning uniform 404 `WORKSPACE_NOT_FOUND` on failure.
   - Updated `export_workspace_issues` to verify membership and pass `workspace_id=ws_id` explicitly to `_execute_export_query` (and `export_project_issues` to pass `workspace_id=project.workspace_id`), removing hardcoded `caller.workspace_id` reliance when `ws_id` is resolved.
   - Added `_build_issue_ids_filter(issue_ids)` matching exact `Issue.id` UUIDs or `(Project.identifier, Issue.sequence_id)` SQL row-value tuples (and `false()` when no valid references exist) instead of bare `Issue.sequence_id.in_(seqs)`.

3. **Security Regression & Boundary Suite (`kanban/tests/api/test_sec_domain_012.py`):**
   - Case 1: Authorized positive import update/create, template downloads, and filtered CSV/ZIP exports.
   - Case 2: Exploit closure for cross-project `PROJB-1` import into `PROJA` (plus atomic multi-row rollback and `str(existing_issue.id)` spy check), workspace export `issue_ids=['PROJA-1']` not leaking `PROJB-1`, exact UUID export, unbound 404, and explicit `workspace_id` verification.
   - Case 3: Standalone and production ASGI mode parity under `kanban_app` `FORCE RLS`.
   - Case 4: `SAVEPOINT`-isolated `kanban_app` `FORCE RLS` session checks, int32 overflow / malformed key & `issue_ids` bounds, upload byte/row caps, and ZIP/UTF-8 error boundaries.

## Verification Summary

- **Standalone KAN-637 suite:** `uv run pytest kanban/tests/api/test_sec_domain_012.py -v -W error` -> `4 passed in 3.40s`
- **Combined regression + coverage:** `43 passed in 36.17s` (`test_sec_domain_012.py`, `test_issue_csv_import_export.py`, `test_sec_domain_006.py`, `test_sec_domain_008.py`, `-W error`)
- **Branch + Statement Coverage:**
  - `kanban/api/v1/issue_csv.py`: `98%`
  - `kanban/csv/issue_csv.py`: `99%`
  - `kanban/tests/api/test_sec_domain_012.py`: `100%`
  - Combined TOTAL: `99%`
- **Static Gates (`docs/qa/KAN-637/build-check.txt`):** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` all exit `0`.
