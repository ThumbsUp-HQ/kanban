# UI/UX Specialist Gate Audit - KAN-669 (SEC-DOMAIN-014 / CWE-1236)

- **Ticket:** `KAN-669` (`[SEC-DOMAIN-014][MEDIUM] CSV/XLSX Formula Injection Bypasses (Leading Whitespace and Unsanitized Workspace Name) and Weak 4-Char Report AES-ZIP Password Policy`)
- **Weakness Classification:** `CWE-1236` (Improper Neutralization of Formula Elements in a CSV File)
- **Evaluated Commit:** `b2ca36159817c17f6ecef3176c8af13f654d8dc3` (`main`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX - Native Read-Only Subagent)
- **Verdict:** **APPROVED**

---

## 1. Scope & Zero UI Component/Style Regression Verification

Direct inspection of `docs/qa/KAN-669/git-diff.patch` (lines 1-852) confirms that commit `b2ca36159817c17f6ecef3176c8af13f654d8dc3` modifies strictly five backend/test files in exact accordance with `KAN-669`'s non-UI target scope:

1. `kanban/reports/renderers.py` (lines 32-69, 441-452) - Adds `_FORMULA_WHITESPACE` and `_needs_formula_neutralization()` for leading-whitespace and multiline formula detection in `neutralize_formula()`, and wraps `context.workspace_name` and `Date: {context.generated_at}` in `render_xlsx()` Sheet 1.
2. `kanban/csv/issue_csv.py` (lines 62-63, 137-171) - Adds identical `_FORMULA_WHITESPACE` and `_needs_formula_neutralization()` logic to `sanitize_cell_for_export()` and symmetric unquoting in `desanitize_cell_from_import()`.
3. `kanban/api/v1/schemas/reports.py` (line 107) - Raises `ReportGenerateRequest.zip_password` `min_length` from `4` to `12` (`max_length=128`).
4. `kanban/tests/api/test_sec_domain_003.py` (line 210) - Updates existing report ZIP test fixture password from 11 chars (`ZipSecret!1`) to 12 chars (`ZipSecret!12`).
5. `kanban/tests/api/test_sec_domain_014.py` (lines 1-708) - Full 4-category regression, exploit-closure, parity, and `SAVEPOINT` `FORCE RLS` boundary test suite.

**UI Surface Impact:** Zero files under `kanban/web/` (React components, CSS tokens, layout stylesheets, or TypeScript bundles) were modified. There are zero visual, layout, theme, typography, or style regressions.

---

## 2. Frontend/UX Consumption & Export/Import Workflow Audit

### 2.1 Multi-Format Reports & CSV Export Download Contract Parity
- **Reports Export Flow (`kanban/web/src/features/reports/ReportExportModal.tsx` & `reportsApi.ts`):**
  - `generateReport()` (`kanban/web/src/features/reports/reportsApi.ts` lines 214-250) posts `GenerateReportParams` (`template_ref`, `format`, `parameters`, `issue_ids`, `filter_query`, `zip_password`) to `/api/v1/projects/{projectRef}/reports/generate` or `/api/v1/workspaces/{workspaceRef}/reports/generate` and streams the resulting binary `Blob` + `Content-Disposition` filename.
  - Across all 7 supported formats (`PDF`, `XLSX`, `CSV`, `DOCX`, `ODT`, `HTML`, `MD` in `kanban/reports/renderers.py` lines 917-955) and AES-256 ZIP archives (`application/zip` when `zip_password` has 12-128 characters), HTTP status codes (`200 OK`), MIME types, UTF-8 BOM (`b"\xef\xbb\xbf"` on CSV, line 315), OOXML worksheet structure, and response headers remain 100% unchanged (`kanban/tests/api/test_sec_domain_014.py` lines 310-353, 394-414; `docs/qa/KAN-669/contract-sample.json` lines 33-46).
- **Issue CSV Import/Export Modal Flow (`kanban/web/src/features/views/CsvImportExportModal.tsx`):**
  - `CsvImportExportModal` (`CsvImportExportModal.tsx` lines 137-241, 251-317) consumes `/issues/import-template.csv`, `/issues/export`, and `/issues/import?dry_run=true|false` with 100% unchanged `CSV_COLUMNS` (`kanban/csv/issue_csv.py` lines 43-60) and `CsvImportDiffReport` JSON fields (`total_rows`, `creates_count`, `updates_count`, `error_count`, `items`, `errors` at lines 108-125).

### 2.2 Lossless CSV Export/Import Roundtrip Ergonomics (`desanitize_cell_from_import`)
- **Benign Indented & Multi-Line Markdown Preservation (`kanban/csv/issue_csv.py` lines 137-171):**
  - Benign multi-line Markdown headings/paragraphs (`"## Objective\nConfigure OIDC PKCE flow cleanly."`), indented prose (`"   indented benign text"`), release titles with internal hyphens (`"Release v2.0.0 - Q4"`), and whitespace-only strings (`"   "`, `"\n\n"`) do not trigger `_needs_formula_neutralization()` and are exported verbatim without spurious leading quotes (`test_sec_domain_014.py` lines 250-256, 292-304).
  - Literal user single quotes before benign text (for example `"'safe"`) are preserved on import because `_needs_formula_neutralization("safe")` evaluates to `False` (`issue_csv.py` lines 169-171; `test_sec_domain_014.py` line 256).
- **Symmetric Roundtrip for Multi-Line / Leading-Whitespace Formula Triggers:**
  - Cells containing formula triggers after leading whitespace (`" =CMD()"`, `"\t+cmd"`, `"\x0b=1+1"`) or after line breaks (such as Markdown bullet lists `"- item"` on subsequent lines or `"line1\n=HYPERLINK(...)"`) are prefixed with `'` on export (`sanitize_cell_for_export`, lines 157-164) so Excel/LibreOffice Calc treat the cell as literal text rather than an executable formula.
  - Because `sanitize_cell_for_export` places `'` at index `0`, `parse_issues_from_csv()` (`cell_val.strip()` at line 296 followed by `desanitize_cell_from_import()` at lines 167-171) preserves any intentional leading whitespace behind the defense quote and strips the single leading `'` cleanly, restoring the exact original string on re-import (`test_sec_domain_014.py` lines 428-454).

### 2.3 12-Character AES-ZIP Password Policy & RFC 7807 `422` Error Handling
- **Cross-Surface Password Policy Consistency:**
  - Raising `ReportGenerateRequest.zip_password` to `min_length=12, max_length=128` (`kanban/api/v1/schemas/reports.py` line 107) aligns the Reports engine with `MIN_PASSWORD_LENGTH = 12` in `kanban/csv/aes_zip.py` (line 36), `IssueExportRequest.zip_password` in `kanban/api/v1/issue_csv.py` (lines 98-100), and `CsvImportExportModal.tsx` (`exportPassword.length >= 12` at lines 129, 437, 450-456).
- **Deterministic Fail-Closed `422 VALIDATION_FAILED` Response:**
  - Submitting a 1..11 character `zip_password` to either `/api/v1/workspaces/{workspace_id}/reports/generate` or `/api/v1/projects/{project_id}/reports/generate` returns standard RFC 7807 `422 VALIDATION_FAILED` (`application/problem+json` via `validation_exception_handler` in `kanban/api/problems.py` lines 432-475) with `errors: [{"path": "zip_password", ...}]` and zero raw password echoing (`test_sec_domain_014.py` lines 213-232, 246-248, 459-466; `docs/qa/KAN-669/contract-sample.json` lines 72-76).
  - In `ReportExportModal.tsx` (lines 216-221, 269-273) and `reportsApi.ts` (lines 234-238), a `422` response is caught cleanly without unhandled exceptions or modal dismissal, rendering `errorBody.detail` inside `.reports-error-banner`.

---

## 3. Final Gate Determination

- **Frontend/UX DTO & Roundtrip Compatibility:** PASS (100% export/download wire parity across all 7 report formats, CSV issue exports/templates, and `>= 12`-char AES-256 ZIP archives; lossless `sanitize_cell_for_export` / `desanitize_cell_from_import` roundtrip; standard non-leaking RFC 7807 `422 VALIDATION_FAILED` on `< 12`-char `zip_password`).
- **UI Component & Style Non-Regression:** PASS (zero frontend component, stylesheet, or token modifications).
- **ASCII Punctuation Compliance:** PASS (strict ASCII hyphens only).

**Gate Status:** **APPROVED**
