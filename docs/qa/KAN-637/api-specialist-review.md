# API Specialist Gate Review - KAN-637 (SEC-DOMAIN-012 / CWE-639)

- **Ticket:** `KAN-637` (`[SEC-DOMAIN-012][MEDIUM] Cross-Project Issue Key Confusion on CSV Import Update and Bare Sequence-ID Filter on Workspace CSV Export`)
- **Vulnerability Class:** `CWE-639` (Authorization Bypass Through User-Controlled Key)
- **Reviewed Commit:** `f05bb58a68465491c111db9a4588b892fed094a1` (`main`)
- **Specialist Role:** Backend Architect (`backend-architect`)
- **Verdict:** **APPROVED**

---

## 1. Scope & Evidence Inspected

The following production modules, test suites, and forensic QA artifacts were read directly from disk and cross-checked against `git-diff.patch` at commit `f05bb58a68465491c111db9a4588b892fed094a1`:

1. `kanban/csv/issue_csv.py` (lines 1-549)
2. `kanban/api/v1/issue_csv.py` (lines 1-867)
3. `kanban/tests/api/test_sec_domain_012.py` (lines 1-811)
4. `docs/qa/KAN-637/git-diff.patch` (lines 1-1090)
5. `docs/qa/KAN-637/unit-test-results.txt` (lines 1-26)
6. `docs/qa/KAN-637/contract-sample.json` (lines 1-53)
7. Supporting service contract verified for alignment: `kanban/services/issues.py` (`update_issue`, lines 2085-2200).

---

## 2. Fail-Closed Security Verification (SEC-DOMAIN-012 / CWE-639)

### 2.1 CSV Import Target-Project Prefix Enforcement & UUID-Bound Update (`kanban/csv/issue_csv.py`)

Prior to commit `f05bb58a68465491c111db9a4588b892fed094a1`, `process_issue_import` extracted only the trailing integer `int(issue_key.split("-")[-1])` to look up `Issue.sequence_id` within `project.id`, and then passed the raw unvalidated CSV `issue_key` string (for example, `"PROJB-1"` uploaded to `/api/v1/projects/PROJA/issues/import`) to `issue_svc.update_issue`, creating a cross-project key confusion vector (`docs/qa/KAN-637/git-diff.patch`, lines 227-270).

Direct source audit of `kanban/csv/issue_csv.py` confirms complete fail-closed closure:

- **Strict Project Key Parser (`lines 63-94`):**
  - `_parse_project_issue_key(issue_key: str, project_identifier: str)` rejects missing hyphens (`lines 71-75`), splits via `issue_key.rsplit("-", 1)` (`line 76`), and enforces exact project prefix equality `if key_prefix != project_identifier:` (`lines 77-81`), returning `f"Issue key '{issue_key}' does not belong to project '{project_identifier}'"`.
  - Validates that `key_seq.isdigit()` (`lines 82-86`) and bounds `seq_val` strictly within PostgreSQL 32-bit signed integer limits `1 <= seq_val <= _MAX_PG_INT32` (`_MAX_PG_INT32 = 2_147_483_647`, `lines 63, 87-92`), preventing integer overflow `DataError` exceptions.
- **Atomic Batch Rollback on Cross-Project or Malformed Keys (`lines 321, 441-460, 544-547`):**
  - Inside `process_issue_import`, every non-empty `issue_key` is validated through `_parse_project_issue_key(issue_key, project.identifier)` (`line 442`) prior to executing `select(Issue).where(Issue.project_id == project.id, Issue.sequence_id == seq_val)` (`lines 453-459`).
  - Any prefix mismatch or invalid key records an `ImportRowError(row=idx, row_number=idx, column="key", message=key_err or "Invalid issue key")` (`lines 444-452`), and `if dry_run or report.errors: await savepoint.rollback()` (`lines 544-545`) rolls back the nested `SAVEPOINT` opened at line 321, guaranteeing zero mutations in either the target project or any sibling project.
- **UUID-Bound Service Update (`lines 461-495`):**
  - When `existing_issue` is matched in `project.id`, `process_issue_import` computes `canonical_key = f"{project.identifier}-{existing_issue.sequence_id}"` (`line 462`) and invokes `await issue_svc.update_issue(session, caller, str(existing_issue.id), patch_payload, if_match=if_match)` (`lines 481-483`).
  - Passing `str(existing_issue.id)` rather than the raw CSV `issue_key` binds the mutation directly to the primary-key UUID already verified to belong to `project.id`, eliminating any downstream identifier-resolution ambiguity.

### 2.2 Workspace Membership Verification & Composite Key / UUID Export Filter (`kanban/api/v1/issue_csv.py`)

Prior to commit `f05bb58a68465491c111db9a4588b892fed094a1`, `_execute_export_query` filtered `req.issue_ids` by bare `Issue.sequence_id.in_(seqs)` (leaking `PROJB-1` whenever `PROJA-1` was requested in a workspace export, or exporting `PROJA-1` when `PROJB-1` was requested in a `PROJA` project export, while failing to match `Issue.id` UUIDs) and relied implicitly on `caller.workspace_id` without explicit `ws_id` propagation or active membership checks (`docs/qa/KAN-637/git-diff.patch`, lines 125-180).

Direct source audit of `kanban/api/v1/issue_csv.py` confirms complete fail-closed closure:

- **Explicit Workspace Membership & Credential-Boundary Guard (`lines 314-356`):**
  - `_verify_workspace_membership(session, caller, workspace_id)` enforces `caller.credential_boundary.allows_workspace(workspace_id)` (`lines 320-328`), verifies active membership in `role_bindings` via `principal_id = :pid OR principal_id = ANY(app_effective_principal_set())` (`lines 330-340`), permits global `SERVER_ADMIN` via `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` (`lines 342-348`), and fails closed with uniform anti-enumerating `404 WORKSPACE_NOT_FOUND` (`lines 323-328, 349-355`).
- **Explicit `workspace_id` Propagation (`lines 389-419, 548-550, 623-637`):**
  - `export_project_issues` passes `workspace_id=project.workspace_id` (`lines 548-550`), constraining `stmt` by both `Issue.project_id == project_id` and `Issue.workspace_id == workspace_id` (`lines 411-414`).
  - `export_workspace_issues` resolves `ws_id = ws_row["id"]` (`line 631`), calls `await _verify_workspace_membership(session, caller, ws_id)` (`line 633`) and `await _check_export_governance(session, caller, ws_id)` (`line 634`), and passes `workspace_id=ws_id` explicitly to `_execute_export_query` (`line 636`).
  - `_execute_export_query` re-verifies `_verify_workspace_membership(session, caller, target_ws_id)` (`lines 416-417`) when `project_id is None` and filters `Issue.workspace_id == target_ws_id` (`line 418`), avoiding implicit substitution of `caller.workspace_id`.
- **Exact UUID & `(Project.identifier, Issue.sequence_id)` Tuple Filter (`lines 358-387, 441-442`):**
  - `_build_issue_ids_filter(issue_ids)` parses valid UUIDs first via `uuid.UUID(ref)` into `Issue.id.in_(uuid_filters)` (`lines 366-371, 380-381`), ensuring a UUID with a numeric final segment is never misparsed as a `<PROJECT>-<SEQ>` key.
  - Parses `<PROJECT>-<SEQ>` references via `ref.rsplit("-", 1)` (`lines 372-377`) with `1 <= seq_num <= _MAX_PG_INT32` bounds into `tuple_(Project.identifier, Issue.sequence_id).in_(key_tuples)` (`lines 382-383`), evaluated against the joined `Project` row (`line 405`).
  - When `req.issue_ids` is non-empty (`line 441`) but contains zero valid UUIDs or valid `<PROJECT>-<int32>` keys, `if not clauses: return false()` (`lines 384-385`) fails closed and returns zero rows instead of dropping the filter.

---

## 3. Wire Contract Stability & Non-Regression Audit

1. **Endpoint & Schema Stability:** All five REST endpoints in `kanban/api/v1/issue_csv.py` (`GET /projects/{project_ref}/issues/import-template.csv`, `GET /workspaces/{workspace_ref}/issues/import-template.csv`, `POST /projects/{project_ref}/issues/export`, `POST /workspaces/{workspace_ref}/issues/export`, and `POST /projects/{project_ref}/issues/import`) retain 100% identical URLs, query parameters, `IssueExportRequest` fields (`ConfigDict(extra="forbid")`), `CsvImportDiffReport` / `ImportRowError` response fields, and `CSV_COLUMNS` RFC 4180 16-column layout. Verified against `docs/qa/KAN-637/contract-sample.json` (lines 1-53).
2. **Defense-in-Depth Preservation:** Retains `timing_floor(floor_ms=25.0)` across all endpoints, streaming `10 MiB` upload cap (`_read_bounded_csv_body`), `5,000`-row import cap, `10,000`-row export cap, query-string `zip_password` rejection (`422`), WinZip AES-256 encryption (`>= 12`-char password), CWE-1236 formula-trigger quoting (`sanitize_cell_for_export`), UTF-16 lone-surrogate rejection (`validate_no_surrogates`), secret push protection (`PushProtectionMode.BLOCK`), 3-tier governance checks, and immutable `ActivityEventType.ISSUE_BULK_IMPORTED` / `ISSUE_BULK_EXPORTED` audit records.

---

## 4. Automated Test & Coverage Audit

From `docs/qa/KAN-637/unit-test-results.txt` (lines 1-26):

- **Dedicated `SEC-DOMAIN-012` Test Suite (`lines 1-15`):**
  - Command: `pytest -v -W error kanban/tests/api/test_sec_domain_012.py`
  - Result: **4 passed in 3.40s**, **0 warnings** (`-W error`), **0 failures**:
    1. `test_sec_domain_012_authorized_happy_path_csv_import_and_export` (`lines 263-330`: authorized same-project CSV dry-run and committed import update/create, template downloads, filtered workspace CSV export by key + UUID, and AES-256 `zip_csv` multi-project export)
    2. `test_sec_domain_012_exploit_closure_cross_project_key_and_export_filter` (`lines 458-539`: cross-project `PROJB-1` import into `PROJA` rejected with `column="key"` error and full `SAVEPOINT` rollback leaving `PROJA-1` and `PROJB-1` untouched; spy verification that `issue_svc.update_issue` receives `str(a1_id)` UUID; workspace export `issue_ids=["PROJA-1"]` excludes `PROJB-1`; UUID export returns `PROJB-2`; project export `PROJA` with `issue_ids=["PROJB-1"]` returns empty; unbound/foreign/credential-bounded principals rejected with `404 WORKSPACE_NOT_FOUND`; explicit `workspace_id` overrides `caller.workspace_id`)
    3. `test_sec_domain_012_mode_parity_standalone_and_production` (`lines 546-626`: full ASGI `standalone` and `production` mode parity running under `kanban_app` role with `FORCE ROW LEVEL SECURITY`)
    4. `test_sec_domain_012_savepoint_rls_and_boundary_limits` (`lines 714-811`: direct `RLSSessionFactory` `kanban_app` session testing malformed/zero/int32-overflow keys, invalid `issue_ids` fail-closed `false()` clause, `SERVER_ADMIN` cross-workspace export authorization, and HTTP `413`/`422`/`404` upload and ZIP boundaries)
- **Combined CSV & Domain Security Regression + Branch Coverage Suite (`lines 17-26`):**
  - Result: **43 passed in 36.17s**, **0 warnings** (`-W error`), **0 failures** (47 total passing test executions across both runs).
  - Branch Coverage across touched modules (`>=95%` mandate):
    - `kanban/csv/issue_csv.py`: **99%** (224 stmts, 0 miss, 66 branches, 2 partial)
    - `kanban/api/v1/issue_csv.py`: **98%** (316 stmts, 2 miss, 132 branches, 9 partial)
    - `kanban/tests/api/test_sec_domain_012.py`: **100%** (285 stmts, 0 miss, 6 branches, 0 partial)
    - **Aggregate Total:** **99%** (825 stmts, 2 miss, 204 branches, 11 partial)

---

## 5. Final API Specialist Verdict

**Verdict: `APPROVED`**

Commit `f05bb58a68465491c111db9a4588b892fed094a1` closes `SEC-DOMAIN-012` (`CWE-639`) fail-closed across both CSV import and CSV export: `process_issue_import` enforces exact target-project prefix and int32 sequence validation with atomic `SAVEPOINT` rollback and passes `str(existing_issue.id)` to `issue_svc.update_issue`; `_execute_export_query` enforces explicit `workspace_id` scoping with `_verify_workspace_membership` and filters `req.issue_ids` strictly by `Issue.id` UUIDs or `(Project.identifier, Issue.sequence_id)` composite tuples; wire contracts remain 100% backward compatible for authorized operations; and branch coverage reaches 98%-99% across 43 passing regression and security tests under `-W error`.
