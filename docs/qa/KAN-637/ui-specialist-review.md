# UI/UX Specialist Gate Review - KAN-637 (SEC-DOMAIN-012 / CWE-639)

- **Ticket:** `KAN-637` (`[SEC-DOMAIN-012][MEDIUM] Cross-Project Issue Key Confusion on CSV Import Update and Bare Sequence-ID Filter on Workspace CSV Export`, CWE-639)
- **Evaluated Commit:** `f05bb58a68465491c111db9a4588b892fed094a1` (`main`)
- **Specialist Role:** `ux-architect` (Native Read-Only Custom Subagent - API + UI Dual Specialist Gate)
- **UI Asset / Layout Mutation Scope:** None (Backend CSV service and API router hardening only; zero `kanban/web/` files modified)
- **Verdict:** **APPROVED**

---

## 1. Artifacts Inspected Directly From Disk

1. `kanban/csv/issue_csv.py` (lines 1-549; specifically `_parse_project_issue_key` at lines 66-94, `ImportRowError` and `CsvImportDiffReport` schemas at lines 96-125, and `process_issue_import` key validation, canonical UUID update dispatch, and savepoint rollback at lines 281-549)
2. `kanban/api/v1/issue_csv.py` (lines 1-867; specifically `IssueExportRequest` at lines 68-101, `_verify_workspace_membership` at lines 314-356, `_build_issue_ids_filter` at lines 358-387, `_execute_export_query` at lines 389-530, `export_project_issues` at lines 532-601, `export_workspace_issues` at lines 603-687, and `import_project_issues` at lines 752-867)
3. `kanban/tests/api/test_sec_domain_012.py` (lines 1-811)
4. `docs/qa/KAN-637/git-diff.patch` (lines 1-1090)
5. `docs/qa/KAN-637/contract-sample.json` (lines 1-53)

---

## 2. Frontend/UX Consumption & CSV Workflow State Compatibility

### 2.1 Project CSV Import Modal & Preview/Commit UX (`POST /api/v1/projects/{project_ref}/issues/import`)
- **Cross-Project Confused-Deputy Overwrite Eliminated:** Previously (`docs/qa/KAN-637/git-diff.patch` lines 228-232, 259-271), `process_issue_import` extracted only the trailing integer sequence from `row["key"]` and forwarded the raw `issue_key` string to `issue_svc.update_issue`. Uploading a CSV containing `PROJB-1` into `PROJA` could overwrite `PROJB-1` across project boundaries and display foreign keys inside `PROJA`'s import summary.
- **Clear Row-Level Error Reporting Preserving Existing UI Table Bindings:**
  - `_parse_project_issue_key` (`kanban/csv/issue_csv.py` lines 66-94) validates `<PROJECT>-<number>` syntax, enforces `key_prefix == project.identifier`, and bounds `1 <= seq_val <= 2_147_483_647` (`_MAX_PG_INT32`).
  - Mismatched or malformed keys append an `ImportRowError` (`kanban/csv/issue_csv.py` lines 444-452) setting both `row=idx` and `row_number=idx`, `column="key"`, and an explicit human-readable message (e.g., `"Issue key 'PROJB-1' does not belong to project 'PROJA'"` or `"Invalid issue key 'NOHYPHEN': expected 'BNDA-<number>'"`). Populating both `row` and `row_number` ensures seamless consumption by frontend CSV preview error tables without schema drift (`docs/qa/KAN-637/contract-sample.json` lines 35-44; `kanban/tests/api/test_sec_domain_012.py` lines 337-361, 760-774).
  - Atomic savepoint rollback (`if dry_run or report.errors: await savepoint.rollback()`, `kanban/csv/issue_csv.py` lines 544-545) guarantees that a mixed CSV containing valid `PROJA-1` updates alongside a mistakenly included `PROJB-1` row leaves zero partial DB mutations when `dry_run=false` (`kanban/tests/api/test_sec_domain_012.py` lines 362-378).
- **Authorized Same-Project Create/Update Parity:**
  - Valid updates within `PROJA` (`key="PROJA-1"`) pass `str(existing_issue.id)` to `issue_svc.update_issue` (`kanban/csv/issue_csv.py` lines 481-483; verified in `kanban/tests/api/test_sec_domain_012.py` lines 493-526) and populate `updated_keys` and `items` with canonical `f"{project.identifier}-{existing_issue.sequence_id}"` (lines 462, 485, 490).
  - `CsvImportDiffReport` (`kanban/csv/issue_csv.py` lines 107-125) retains 100% identical field names and types (`dry_run`, `total_rows`, `to_create`, `to_update`, `creates_count`, `updates_count`, `error_count`, `unchanged`, `created_keys`, `updated_keys`, `items`, `errors`, `warnings`).

### 2.2 Workspace & Project CSV / AES-256 ZIP Export UX (`POST /api/v1/workspaces/{workspace_ref}/issues/export` & `POST /api/v1/projects/{project_ref}/issues/export`)
- **Exact Multi-Select Export Filtering (Keys + UUIDs):**
  - Previously (`docs/qa/KAN-637/git-diff.patch` lines 140-146), `_execute_export_query` reduced `req.issue_ids` to bare `Issue.sequence_id.in_(seqs)` integers and ignored UUID strings. Selecting `PROJA-1` in a workspace view leaked `PROJB-1` (and every other project's `#1` issue), while passing `Issue.id` UUIDs exported zero rows.
  - `_build_issue_ids_filter` (`kanban/api/v1/issue_csv.py` lines 358-387) now matches `Issue.id.in_(uuid_filters)` and SQL row-value tuples `tuple_(Project.identifier, Issue.sequence_id).in_(key_tuples)` (bounded to `1.._MAX_PG_INT32`), returning `false()` when all supplied tokens are invalid (line 385).
  - Both human-readable key selections (`issue_ids: ["PROJA-1"]`), UUID selections (`issue_ids: ["<uuid>"]`), and mixed lists now return the exact selected issues with zero cross-project sequence collision (`docs/qa/KAN-637/contract-sample.json` lines 23-32; `kanban/tests/api/test_sec_domain_012.py` lines 221-261, 388-409).
- **Workspace Scope Binding & Anti-Enumeration 404 Parity:**
  - `_execute_export_query` (`kanban/api/v1/issue_csv.py` lines 389-419, 548-550, 631-637) binds explicitly to the resolved `workspace_id` (`ws_id`) rather than `caller.workspace_id` and enforces `_verify_workspace_membership` (lines 314-356) across `CredentialBoundary`, workspace/group `role_bindings` (`app_effective_principal_set()`), and `SERVER_ADMIN`.
  - Unauthorized, unbound, or out-of-boundary workspace export requests return canonical RFC 7807 `404 WORKSPACE_NOT_FOUND` (`docs/qa/KAN-637/contract-sample.json` lines 45-51; `kanban/tests/api/test_sec_domain_012.py` lines 410-456, 527-534).
- **100% Preservation of Export Wire Formats:**
  - `IssueExportRequest` (`ConfigDict(extra="forbid")`, `kanban/api/v1/issue_csv.py` lines 68-101), the 16-column RFC 4180 `CSV_COLUMNS` header (`kanban/csv/issue_csv.py` lines 43-60), CWE-1236 spreadsheet formula neutralization (`sanitize_cell_for_export` / `desanitize_cell_from_import`, lines 136-151), `import-template.csv` downloads (`kanban/api/v1/issue_csv.py` lines 203-312), `Content-Disposition` filenames, WinZip AES-256 `zip_csv` archives, and 25.0ms `timing_floor` wrappers remain completely unchanged across both `standalone` and `production` modes (`kanban/tests/api/test_sec_domain_012.py` lines 546-626).

---

## 3. UI Component, Styling & Accessibility Non-Regression Check

- Inspection of `docs/qa/KAN-637/git-diff.patch` (lines 1-1090) confirms commit `f05bb58a68465491c111db9a4588b892fed094a1` modifies only `kanban/api/v1/issue_csv.py`, `kanban/csv/issue_csv.py`, and `kanban/tests/api/test_sec_domain_012.py`.
- Zero frontend React/TypeScript components, CSS stylesheets, design tokens, theme variables, ARIA attributes, or static SPA assets under `kanban/web/` were modified.
- Zero UI component, layout, theme, or CSP regressions exist. Visual Playwright screenshots are N/A for this backend CSV service and router hardening fix.

---

## 4. Gate Verdict

**APPROVED** - Commit `f05bb58a68465491c111db9a4588b892fed094a1` closes `SEC-DOMAIN-012` (`CWE-639`) cleanly, prevents cross-project CSV import confused-deputy overwrites with clear row-level `column="key"` diagnostics and atomic savepoint rollback, eliminates cross-project bare `sequence_id` leakage on workspace CSV exports while adding full UUID + `(project_identifier, sequence_id)` tuple support, preserves 100% of frontend request/response and CSV wire contracts, and introduces zero UI regressions.
