# API Specialist Gate Review - KAN-669 (SEC-DOMAIN-014 / CWE-1236)

- **Ticket:** `KAN-669` (`[SEC-DOMAIN-014][MEDIUM] CSV/XLSX Formula Injection Bypasses (Leading Whitespace and Unsanitized Workspace Name) and Weak 4-Char Report AES-ZIP Password Policy`)
- **Vulnerability Class:** `CWE-1236` (Improper Neutralization of Formula Elements in a CSV File)
- **Reviewed Commit:** `b2ca36159817c17f6ecef3176c8af13f654d8dc3` (`main`)
- **Specialist Role:** Backend Architect (`backend-architect`)
- **Verdict:** **APPROVED**

---

## 1. Scope & Evidence Inspected

The following production modules, test suites, and forensic QA artifacts were read directly from disk and cross-checked against `git-diff.patch` at commit `b2ca36159817c17f6ecef3176c8af13f654d8dc3`:

1. `kanban/reports/renderers.py` (lines 1-955)
2. `kanban/csv/issue_csv.py` (lines 1-570)
3. `kanban/api/v1/schemas/reports.py` (lines 1-107)
4. `kanban/tests/api/test_sec_domain_014.py` (lines 1-708)
5. `docs/qa/KAN-669/git-diff.patch` (lines 1-852)
6. `docs/qa/KAN-669/unit-test-results.txt` (lines 1-112)
7. `docs/qa/KAN-669/contract-sample.json` (lines 1-78)
8. Supporting cryptographic packaging modules verified for alignment: `kanban/csv/aes_zip.py` (`MIN_PASSWORD_LENGTH = 12` at line 36) and `kanban/reports/zip_packaging.py` (lines 26-90).

---

## 2. Fail-Closed Security Verification (SEC-DOMAIN-014 / CWE-1236)

### 2.1 Leading-Whitespace, Control-Character & Multiline Formula Neutralization

Prior to commit `b2ca36159817c17f6ecef3176c8af13f654d8dc3`, both `kanban/reports/renderers.py:neutralize_formula` and `kanban/csv/issue_csv.py:sanitize_cell_for_export` inspected only character index `0` (`str_val[0] in _FORMULA_PREFIXES` / `text_val[0] in FORMULA_TRIGGERS`), allowing payloads prefixed with leading whitespace or control characters (`" =CMD()"`, `"\n=1+1"`, `"\x0b=1+1"`, `"\x0c@SUM(A1:A10)"`) or embedded after CR/LF line breaks (`"line1\n=HYPERLINK(...)"`) to bypass neutralization (`docs/qa/KAN-669/git-diff.patch`, lines 52-60, 107).

Direct source audit confirms unified, fail-closed CWE-1236 neutralization across both subsystems:

- **Report Renderers (`kanban/reports/renderers.py`, lines 32-68):**
  - Defines `_FORMULA_PREFIXES: Final[frozenset[str]] = frozenset({"=", "+", "-", "@", "\t", "\r"})` (line 32) and `_FORMULA_WHITESPACE: Final[str] = " \t\r\n\x0b\x0c"` (line 33).
  - `_needs_formula_neutralization(text_val: str) -> bool` (lines 36-53) returns `True` when:
    1. `text_val[0] in _FORMULA_PREFIXES` (lines 40-41), or
    2. `text_val.lstrip(_FORMULA_WHITESPACE)` begins with a character in `_FORMULA_PREFIXES` (lines 42-44), or
    3. Any non-empty line in `text_val.splitlines()` begins (raw at lines 48-49 or after `.lstrip(_FORMULA_WHITESPACE)` at lines 50-52) with a character in `_FORMULA_PREFIXES`.
  - `neutralize_formula(value: Any) -> str` (lines 56-68) prepends a literal single quote (`f"'{str_val}"`) whenever `_needs_formula_neutralization(str_val)` is `True`, while returning `""` for `None` and preserving benign single-line, indented, or multiline prose unchanged.
- **Issue CSV Import/Export (`kanban/csv/issue_csv.py`, lines 62-64, 137-172):**
  - Implements identical `_FORMULA_WHITESPACE: Final[str] = " \t\r\n\x0b\x0c"` (line 63) and `_needs_formula_neutralization(text_val: str) -> bool` (lines 137-154) over `FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")` (line 62).
  - `sanitize_cell_for_export(val: object) -> str` (lines 157-164) serializes collection cells (`"; ".join(...)`) and prepends `'` whenever `_needs_formula_neutralization(text_val)` holds.
  - `desanitize_cell_from_import(val: str) -> str` (lines 167-171) symmetrically checks `val.startswith("'") and len(val) > 1 and _needs_formula_neutralization(val[1:])`, stripping only the defensive quote on CSV re-import without corrupting legitimate leading apostrophes (`"'"`, `"'safe"`).

### 2.2 XLSX Executive Summary Metadata Neutralization (`kanban/reports/renderers.py`)

Prior to commit `b2ca36159817c17f6ecef3176c8af13f654d8dc3`, `render_xlsx` wrote `context.workspace_name` and `f"Date: {context.generated_at}"` into Sheet 1 (`xl/worksheets/sheet1.xml`) Row 1 without calling `neutralize_formula` (`docs/qa/KAN-669/git-diff.patch`, line 116).

- `kanban/reports/renderers.py` lines 442-449 now wrap both Sheet 1 header metadata cells in `neutralize_formula`:
  - `neutralize_formula(context.workspace_name)` (line 446)
  - `neutralize_formula(f"Date: {context.generated_at}")` (line 447)
- All remaining workbook text cells across Sheet 1 (`context.mission`, `context.boilerplate`, `context.executive_summary` at lines 450-452), Sheet 2 (`iss.key`, `iss.summary`, `iss.state`, `iss.priority`, `assignees`, `iss.created_date` at lines 481-486), and Sheet 3 (`context.appendix` at line 497) pass through `neutralize_formula` and `xml_escape` (`line 513`), and every generated OOXML part is verified via `DefusedET.fromstring` (`lines 374, 384, 397, 412, 436, 464, 491, 500`).

### 2.3 Report AES-256 ZIP Minimum Password Length Enforcement (`kanban/api/v1/schemas/reports.py`)

Prior to commit `b2ca36159817c17f6ecef3176c8af13f654d8dc3`, `ReportGenerateRequest.zip_password` permitted 4-character passwords (`min_length=4`), exposing WinZip AE-2 archives (which use 1,000-iteration PBKDF2-HMAC-SHA1 per `kanban/reports/zip_packaging.py:30`) to offline brute-force attacks and diverging from `MIN_PASSWORD_LENGTH = 12` in `kanban/csv/aes_zip.py:36`.

- `kanban/api/v1/schemas/reports.py` line 107 now enforces:
  ```python
  zip_password: str | None = Field(default=None, min_length=12, max_length=128)
  ```
- Both `POST /api/v1/workspaces/{workspace_ref}/reports/generate` and `POST /api/v1/projects/{project_ref}/reports/generate` reject any non-null `zip_password` shorter than 12 characters (or longer than 128 characters) fail-closed at the request schema boundary with HTTP `422 VALIDATION_FAILED`.

### 2.4 Preservation of `KAN-637` (`SEC-DOMAIN-012`) Hardening in `kanban/csv/issue_csv.py`

Direct inspection of `kanban/csv/issue_csv.py` confirms 100% non-regression of `KAN-637`'s cross-project import safeguards:

- `_MAX_PG_INT32: Final[int] = 2_147_483_647` (line 64) and `_parse_project_issue_key` (lines 67-95) remain completely intact.
- `process_issue_import` continues to validate target-project key prefixes prior to lookup (`lines 462-480`), enforce `SAVEPOINT` rollback on any row error (`lines 342, 565-566`), and pass `str(existing_issue.id)` UUIDs to `issue_svc.update_issue` (`lines 502-504`).

---

## 3. Wire Contract Stability & Non-Regression Audit

1. **Report & CSV Endpoint Compatibility:** All report generation, report preview, report template CRUD, and CSV issue import/export routes preserve 100% identical paths, response media types (`text/csv; charset=utf-8` with UTF-8 BOM on report CSV, `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, `application/zip`, etc.), `ConfigDict(extra="forbid")` request/response DTO structures, and RFC 4180 column schemas.
2. **Intentional Security Boundary Tightening:** Only invalid `<12`-character `zip_password` values on `ReportGenerateRequest` now return `422 VALIDATION_FAILED`, aligning report ZIP encryption with the platform-wide 12-character AES-256 ZIP policy (`kanban/csv/aes_zip.py:36`). `zip_password=None` and `12..128`-character passwords operate without regression (`docs/qa/KAN-669/contract-sample.json`, lines 26-45, 72-76).
3. **Benign Data & Round-Trip Fidelity:** Benign strings (`"Normal Text"`, `"12345"`, `"Release v2.0.0 - Q4"`, `"Line 1\nLine 2\nLine 3"`, `"## Objective\nConfigure OIDC PKCE flow cleanly."`, `"   indented benign text"`) are emitted unmodified, and neutralized formula strings round-trip losslessly through `sanitize_cell_for_export` -> `desanitize_cell_from_import` (`kanban/tests/api/test_sec_domain_014.py`, lines 292-304, 448-454).

---

## 4. Automated Test & Coverage Audit

From `docs/qa/KAN-669/unit-test-results.txt` (lines 1-112):

- **Targeted Security & Coverage Suite (`lines 1-33`):**
  - Executed `kanban/tests/api/test_sec_domain_014.py` (4 tests), `kanban/tests/api/test_sec_domain_012.py` (4 tests), and `kanban/tests/api/test_sec_domain_003.py` (4 tests) with branch coverage and `-W error`.
  - Result: **12 passed in 20.69s**, **0 warnings**, **0 failures**:
    1. `test_sec_domain_014_case1_happy_path_non_regression` (`lines 285-414`: benign text preservation, default and custom-column CSV, multi-sheet XLSX, all 7 `render_report_bundle` formats `md`/`html`/`csv`/`xlsx`/`docx`/`odt`/`pdf`, CSV template/export/parse round-trip, and `>=12`-char AES-ZIP workspace/project report endpoints)
    2. `test_sec_domain_014_case2_formula_bypass_and_zip_policy_closure` (`lines 421-514`: 17 leading-whitespace, control-char, and multiline formula payloads neutralized across `neutralize_formula` and `sanitize_cell_for_export` with round-trip `desanitize_cell_from_import` parity; `render_xlsx` Sheet 1 `workspace_name` and `generated_at` neutralization; `zip_password` lengths `1..11` rejected at schema and HTTP `422` layers; `KAN-637` `process_issue_import` cross-project prefix rejection verified intact)
    3. `test_sec_domain_014_case3_mode_compatibility_parity` (`lines 521-601`: neutralization parity across `render_report_bundle`, `render_csv`, `render_xlsx`, `export_issues_to_csv`, and encrypted ZIP workspace/project `/reports/generate` routes)
    4. `test_sec_domain_014_case4_savepoint_force_rls_and_boundaries` (`lines 608-708`: `zip_password` exact boundaries `None`/`11`/`12`/`128`/`129`, 1,000-line payload neutralization, lone-surrogate rejection, PDF subprocess validation failure branch, and `SAVEPOINT`-isolated `kanban_app` session verifying `CURRENT_USER == 'kanban_app'` and `relforcerowsecurity IS TRUE` on `issues`)
  - Branch Coverage across touched modules (`>=95%` mandate):
    - `kanban/api/v1/schemas/reports.py`: **100%** (64 stmts, 0 miss, 0 branches)
    - `kanban/csv/issue_csv.py`: **97%** (242 stmts, 6 miss, 80 branches, 4 partial)
    - `kanban/reports/renderers.py`: **96%** (342 stmts, 10 miss, 128 branches, 5 partial)
    - **Aggregate Total:** **97%** (648 stmts, 16 miss, 208 branches, 9 partial)
- **Full Report & CSV Regression Suite (`lines 35-112`):**
  - Executed `kanban/tests/test_jinja_reports.py` (28 tests), `kanban/tests/test_issue_csv_import_export.py` (31 tests), `kanban/tests/api/test_sec_domain_006.py` (4 tests), and `kanban/tests/api/test_sec_domain_009.py` (4 tests) under `-W error`.
  - Result: **67 passed in 19.37s**, **0 warnings**, **0 failures**.
- **Combined Verification Total:** **79 passed, 0 failed, 0 warnings**.

---

## 5. Final API Specialist Verdict

**Verdict: `APPROVED`**

Commit `b2ca36159817c17f6ecef3176c8af13f654d8dc3` closes `SEC-DOMAIN-014` (`CWE-1236`) fail-closed across CSV and XLSX report renderers, issue CSV import/export, and report AES-256 ZIP password validation (`min_length=12`), preserves `KAN-637`'s cross-project CSV import protections without regression, maintains 100% authorized wire contract stability, and achieves 96%-100% branch coverage (97% aggregate) across 79 passing tests under `-W error`.
