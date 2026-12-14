## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/reports/renderers.py` | `L32-L68, L441-L450` | Primary Source |
| `kanban/csv/issue_csv.py` | `L62-L64, L137-L171` | Primary Source |
| `kanban/api/v1/schemas/reports.py` | `L97-L107` | Primary Source |
| `kanban/tests/api/test_sec_domain_014.py` | `L1-L658` | Test |
| `kanban/tests/api/test_sec_domain_003.py` | `L203-L214` | Test (updated zip_password to 12 chars) |

---

# Verification Packet for KAN-669 (SEC-DOMAIN-014)

- **Branch:** `fix/KAN-669-sec`
- **Vulnerability:** `SEC-DOMAIN-014` (`CWE-1236`) - CSV/XLSX formula injection bypasses (leading whitespace and unsanitized `workspace_name`) and weak 4-character report AES-ZIP password policy.

## Implemented Fixes

1. **Leading-Whitespace and Multiline Formula Neutralization (`kanban/reports/renderers.py`, `kanban/csv/issue_csv.py`):**
   - Added `_needs_formula_neutralization(text_val)` checking:
     - `text_val[0]` against formula triggers (`=`, `+`, `-`, `@`, `\t`, `\r`);
     - `text_val.lstrip(" \t\r\n\x0b\x0c")` leading character against formula triggers;
     - every line in `text_val.splitlines()` (both raw `line[0]` and `line.lstrip(" \t\r\n\x0b\x0c")`) against formula triggers so leading spaces, tabs, vertical tabs (`\x0b`), form feeds (`\x0c`), CR (`\r`), or LF (`\n`) before triggers or on subsequent lines cannot bypass neutralization.
   - Updated `neutralize_formula` (`kanban/reports/renderers.py`) and `sanitize_cell_for_export` / `desanitize_cell_from_import` (`kanban/csv/issue_csv.py`) to use `_needs_formula_neutralization`, keeping KAN-637's `process_issue_import` changes 100% intact.

2. **XLSX Metadata Formula Neutralization (`kanban/reports/renderers.py`):**
   - Wrapped `context.workspace_name` and `f"Date: {context.generated_at}"` in `neutralize_formula(...)` in `render_xlsx` Sheet 1 (`Executive Summary`). Audited all other CSV and XLSX cells in `render_csv` and `render_xlsx` (headers, custom columns, mission, boilerplate, executive summary, issue rows, appendix); all are neutralized.

3. **Report AES-ZIP Password Minimum Length Policy (`kanban/api/v1/schemas/reports.py`):**
   - Raised `ReportGenerateRequest.zip_password` `min_length` from `4` to `12` (`max_length=128`), aligning with `kanban/csv/aes_zip.py` (`MIN_PASSWORD_LENGTH = 12`).
   - With coordinator approval (board #48), updated the existing 11-character test password `"ZipSecret!1"` to `"ZipSecret!12"` at `kanban/tests/api/test_sec_domain_003.py:210`.

4. **Security Regression & Boundary Suite (`kanban/tests/api/test_sec_domain_014.py`):**
   - Case 1: Authorized non-regression across benign strings/multiline Markdown, `render_csv`, `render_xlsx`, `render_report_bundle`, CSV export/import round-trip, and >=12-char AES-ZIP report generation.
   - Case 2: Exploit closure for leading whitespace (`' '`, `\t`, `\r`, `\n`, `\x0b`, `\x0c`) and multiline payloads (`" =CMD()"`, `"\n=1+1"`, `"\t+cmd"`, `"line1\n=HYPERLINK(...)"`), hostile `workspace_name` / `generated_at` in `render_xlsx`, `422` rejection for 1..11-char `zip_password` on `ReportGenerateRequest` and workspace/project `/reports/generate` endpoints, and KAN-637 cross-project `process_issue_import` integrity.
   - Case 3: Mode compatibility parity across `neutralize_formula`, `sanitize_cell_for_export`, `render_report_bundle`, and ASGI workspace/project report exports.
   - Case 4: `SAVEPOINT`-isolated `kanban_app` `FORCE RLS` verification, `zip_password` boundary lengths (11/12/128/129), whitespace-only/empty/1000-line payloads, and renderer/CSV branch coverage.

## Verification Summary

- **SEC-DOMAIN-014 + SEC-DOMAIN-012 + SEC-DOMAIN-003 (`-W error`):** `12 passed in 20.69s`
- **Existing Report & CSV Regression Suite (`test_jinja_reports.py`, `test_issue_csv_import_export.py`, `test_sec_domain_006.py`, `test_sec_domain_009.py`, `-W error`):** `67 passed in 19.37s`
- **Branch + Statement Coverage (`docs/qa/KAN-669/unit-test-results.txt`):**
  - `kanban/api/v1/schemas/reports.py`: `100%`
  - `kanban/csv/issue_csv.py`: `97%`
  - `kanban/reports/renderers.py`: `96%`
  - Combined TOTAL: `97%`
- **Static Gates (`docs/qa/KAN-669/build-check.txt`):** `ruff check .`, `ruff format --check .`, `mypy` (1709 source files), `lint-imports` (2 contracts kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exit `0`.
