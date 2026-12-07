# API Specialist Review - KAN-820 (SEC-DOMAIN-006)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-820` (`[SEC-DOMAIN-006][HIGH] Zip-Bomb OOM Before Size Check, Unbounded CSV Upload/Export DoS, and Query-String ZIP Password Leakage`)
- **Commit Reviewed:** `e0efb1f0` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/csv/aes_zip.py](file:///home/adamoutler/kanban/kanban/csv/aes_zip.py)
- [kanban/api/v1/issue_csv.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_csv.py)
- [docs/qa/KAN-820/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-820/git-diff.patch)
- [docs/qa/KAN-820/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-820/unit-test-results.txt)
- [docs/qa/KAN-820/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-820/build-check.txt)

## Architecture & Security Evaluation

1. **Bounded In-Memory Decompression & WinZip AES Framing (`kanban/csv/aes_zip.py`):**
   - Adds `_decompress_bounded(data, max_bytes, entry_name)` calling `decomp.decompress(data, max_bytes + 1)` and raising `ZipBombError` if `len(content) > max_bytes` or `decomp.unconsumed_tail` is non-empty, preventing OOM allocation prior to size verification.
   - Tracks cumulative `total_uncompressed` across all archive entries via `remaining_budget = MAX_UNCOMPRESSED_SIZE - total_uncompressed` for both stored (`_verify_uncompressed_budget`) and deflated (encrypted and unencrypted) entries.
   - Enforces `MIN_WINZIP_AES_ENTRY_BYTES = 28` (`16` salt + `2` pwd_verify + `10` auth_tag) before slicing encrypted entry buffers, raising `CorruptZipError` on truncated payloads.

2. **Bounded CSV Upload/Export & Credential Hygiene (`kanban/api/v1/issue_csv.py`):**
   - Rejects `zip_password` in URL query parameters with HTTP `422 VALIDATION_FAILED`, accepting decryption passwords only via multipart POST form data or `X-ZIP-Password` header so secrets never enter access logs or browser history.
   - Replaces unbounded `await request.body()` with streaming `_read_bounded_csv_body(request, MAX_CSV_UPLOAD_BYTES)` (`10 MiB` cap), failing closed with HTTP `413 PAYLOAD_TOO_LARGE` on both `Content-Length` pre-check and chunked streaming.
   - Enforces `MAX_CSV_IMPORT_ROWS = 5000` (`422 CSV_ROW_LIMIT_EXCEEDED`) prior to DB mutation.
   - Hardens `_execute_export_query()` with `build_ilike_substring_pattern(req.q)` (`escape="\\"`) and `.limit(MAX_CSV_EXPORT_ROWS)` (`10_000`).

3. **Wire Compatibility:**
   - Preserves multipart CSV/AES-ZIP import, `X-ZIP-Password`, dry-run diff reports, and CSV export schemas for all legitimate payloads.

## Verification & Quality Gates
- **Standalone Security Suite (`test_sec_domain_006.py -q -W error`):** `4 passed in 3.02s`
- **Combined CSV/AES-ZIP Regression + Coverage (`-q -W error`):** `39 passed in 31.55s`
- **Coverage:** `kanban/api/v1/issue_csv.py` **95%**, `kanban/csv/aes_zip.py` **98%**, `test_sec_domain_006.py` **100%** (combined **97%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3968` files), `mypy` (`1635` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all clean with exit code `0`.
