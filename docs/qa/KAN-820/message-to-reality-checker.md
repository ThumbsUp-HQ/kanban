## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/issue_csv.py` | `L7-L770` | Primary Source |
| `kanban/csv/aes_zip.py` | `L36-L448` | Primary Source |
| `kanban/tests/api/test_sec_domain_006.py` | `L1-L687` | Test |

---

# Verification Packet for KAN-820 (SEC-DOMAIN-006)

- **Branch:** `fix/KAN-820-csv-aes-zip-bounds` (branched cleanly from `b1f30469`)
- **Vulnerability:** `SEC-DOMAIN-006` (`CWE-409`) - Zip-bomb OOM before size check, unbounded CSV upload/export DoS, and query-string ZIP password leakage.

## Implemented Fixes

1. **Bounded WinZip AES-256 & Deflate Extraction (`kanban/csv/aes_zip.py`):**
   - Added `_verify_uncompressed_budget` and `_decompress_bounded` using `zlib.decompressobj(wbits=-15).decompress(raw_deflate, remaining_budget + 1)` with `decomp.unconsumed_tail` / size-budget validation to stop decompression in RAM before reaching `MAX_UNCOMPRESSED_SIZE + 1`.
   - Tracked cumulative `total_uncompressed` across stored and deflated archive entries (both encrypted and unencrypted).
   - Added `MIN_WINZIP_AES_ENTRY_BYTES = 28` check before slicing salt, password verifier, ciphertext, and authentication tag in WinZip AES-256 entries.

2. **Streaming Upload Caps, Row Caps, Password Hygiene & Export Escaping (`kanban/api/v1/issue_csv.py`):**
   - Added `MAX_CSV_UPLOAD_BYTES = 10 * 1024 * 1024`, `_read_bounded_csv_body` (Content-Length pre-check + streaming `request.stream()` check raising HTTP `413 PAYLOAD_TOO_LARGE`), and `_extract_multipart_upload`.
   - Rejected `zip_password` supplied in query parameters (`422 VALIDATION_FAILED`), restricting password delivery to multipart form data or `X-ZIP-Password`.
   - Enforced `MAX_CSV_IMPORT_ROWS = 5000` (`422 CSV_ROW_LIMIT_EXCEEDED`) before database mutation.
   - Escaped export `q` ILIKE wildcards (`%`, `_`, `\`) via `build_ilike_substring_pattern(req.q)` + `.ilike(search_pattern, escape="\\")` and bounded `_execute_export_query` with `.limit(MAX_CSV_EXPORT_ROWS)` (`10000`).
   - Fixed `export_workspace_issues` `record_activity(..., object_id=None)` so workspace-level CSV/ZIP exports succeed instead of raising `ActivityObjectNotFound` on the non-`objects` workspace UUID.

3. **Security Regression Suite (`kanban/tests/api/test_sec_domain_006.py`):**
   - Added 4 standalone tests (`4 passed in 3.02s`, `-W error`) covering Happy Path CSV/ZIP import & workspace/project export, Exploit Closure (zip-bomb OOM guard, `<28B` AES slice rejection, query `zip_password` rejection, `413` Content-Length & chunked stream caps, `422` row cap, escaped ILIKE & export LIMIT), Standalone/Production ASGI Mode Parity, and Exact Threshold Boundaries + Atomic RLS Rollback.

## Verification Summary

- **Standalone suite:** `uv run pytest kanban/tests/api/test_sec_domain_006.py -q -W error` -> `4 passed in 3.02s`
- **Combined regression suite (`unit-test-results.txt`):** `39 passed in 31.55s` (`test_sec_domain_006.py`, `test_issue_csv_import_export.py`, `test_sec_domain_003.py`) with 0 warnings
- **Branch + Statement Coverage:**
  - `kanban/api/v1/issue_csv.py`: `95%`
  - `kanban/csv/aes_zip.py`: `98%`
  - `kanban/tests/api/test_sec_domain_006.py`: `100%`
  - Combined TOTAL: `97%`
- **Static Gates (`build-check.txt` / `build-or-typecheck.txt`):** `ruff check .` (All checks passed), `ruff format --check .` (3968 files formatted), `mypy` (1635 source files, 0 issues), `lint-imports` (2 kept, 0 broken), `python -m scripts.check_no_dashes --all` (exit 0).
