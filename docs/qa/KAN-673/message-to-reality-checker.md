## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/attachments/pdf.py` | `L1-L1581` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_017.py` | `L1-L1038` | Test |

---
# KAN-673 (SEC-CNTWEB-017) Verification Proof Packet for Reality Checker

## Summary of Changes

Ticket: `KAN-673` (`SEC-CNTWEB-017`, CWE-434) - PDF Active-Content Scanner Bypasses (Non-Flate Filters, Pre-Stream Comments, Indirect URI) and Unbounded Subprocesses.

Branch: `fix/KAN-673-sec`

Target & Modified Files:
- `kanban/attachments/pdf.py`
- `kanban/tests/api/test_sec_cntweb_017.py`
- `docs/qa/KAN-673/`

## Security Controls Implemented

1. **Pre-Stream & Inline PDF Comment Handling (`_find_stream_spans` / `_find_stream_blocks`)**
   - Replaced naive backward `>>` scanning with a forward PDF-syntax-aware scanner (`_find_stream_spans`) that tracks balanced `<< ... >>` dictionaries, skips `%...` comments inside dictionaries and between `>>` and `stream`, skips literal `(...)` and hex `<...>` strings (including `<4142>>>`), and recovers safely from unclosed `(`.
   - Verified `/Length N` exact stream bounds when confirmed by `endstream`, with safe fallback to `endstream`.

2. **Non-Flate Filter Chain Decoding & Fail-Closed Rejection**
   - Implemented pure-Python stdlib decoders (`zlib`, `base64.a85decode`, `bytes.fromhex`) for all five standard PDF stream filters and their abbreviations:
     - `/FlateDecode` (`/Fl`)
     - `/ASCIIHexDecode` (`/AHx`)
     - `/ASCII85Decode` (`/A85`)
     - `/RunLengthDecode` (`/RL`)
     - `/LZWDecode` (`/LZW`, MSB-first, supporting both `EarlyChange=1` PDF default and `/DecodeParms << /EarlyChange 0 >>`)
   - Supports filter chains (`[ /ASCIIHexDecode /FlateDecode ]`, indirect `/Filter N M R`, and `#XX` hex-encoded filter names) up to `MAX_FILTER_CHAIN_DEPTH = 4`.
   - Rejects unsupported or unknown filters (e.g. `/Crypt`, `/DCTDecode`, `/JBIG2Decode`, unknown names), overly deep chains (`> 4`), and malformed streams fail-closed with HTTP 422 `UNSAFE_PDF_CONTENT`.
   - Enforces decompression bomb defenses (`50 MiB` per stream, `100 MiB` total decompressed, `100x` per-step and overall expansion ratio, and `MAX_DECODE_STEPS = 1_000_000`) across all decoded filters.

3. **Indirect `/URI N M R` Resolution (Direct + `/ObjStm`)**
   - Built `_extract_direct_objects` (ignoring `obj`/`endobj` tokens inside stream byte spans) and `_unpack_objstm_into_map` (unpacking `/ObjStm` `/N` and `/First` headers after filter decoding).
   - Updated `scan_buffer_for_active_content` to skip `%...` comments after `/URI` and resolve indirect `/URI N M R` targets across direct objects, `/ObjStm` objects, chained references (up to `MAX_INDIRECT_REF_DEPTH = 8` with cycle detection), and incremental-update shadowed object definitions.
   - Fails closed with HTTP 422 `UNSAFE_PDF_CONTENT` on unsafe schemes (`javascript:`, `file:`, `data:`, `http:`, UNC), unresolvable/circular/empty/non-string targets, and malformed `/ObjStm` headers.

4. **Thread-Safe Subprocess Execution & Concurrency Bounds**
   - Removed `preexec_fn` from `subprocess.run(...)` in `_execute_subprocess` (relying on `_set_posix_limits()` invoked inside `_run_subprocess_worker`). Retained ignored `preexec_fn` keyword parameter only for existing test call-site signature compatibility (`test_pdf_resource_limits.py`) and verified `preexec_fn` is never passed to `subprocess.run`.
   - Added `_PDF_SEMAPHORE = asyncio.Semaphore(4)` guarding `sanitize_and_validate_pdf` (matching `kanban/attachments/raster.py`) and `_SUBPROCESS_SEMAPHORE = threading.BoundedSemaphore(4)` inside `_execute_subprocess`.

## Verification Evidence

- **Unit & Security Tests (`docs/qa/KAN-673/unit-test-results.txt`):**
  - Command: `uv run pytest kanban/tests/api/test_sec_cntweb_017.py kanban/tests/content/ --cov=kanban.attachments.pdf --cov-report=term-missing -W error -v`
  - Result: 288 passed, 0 failed, 0 warnings (`-W error`), `95%` coverage on `kanban/attachments/pdf.py`.
- **Static Checks (`docs/qa/KAN-673/build-check.txt`):**
  - `uv run ruff check .` -> passed (0 errors)
  - `uv run ruff format --check .` -> passed (4182 files already formatted)
  - `uv run mypy` -> passed (0 errors across 1702 source files)
  - `uv run lint-imports` -> passed (2 contracts kept, 0 broken)
  - `uv run python -m scripts.check_no_dashes --all` -> passed (0 violations)
- **Diff & Checksums:**
  - `docs/qa/KAN-673/git-diff.patch`
  - `docs/qa/KAN-673/changed-files-manifest.txt`
