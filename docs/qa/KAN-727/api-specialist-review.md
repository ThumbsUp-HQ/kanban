# API Specialist Review - KAN-727 (SEC-PERIM-004)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-727` (`[SEC-PERIM-004][HIGH] SPA Static Server Symlink Containment and 50 MiB Cap Bypass on .br/.gz Variants Plus Event-Loop Blocking Read`)
- **Commit Reviewed:** `e0efb1f0` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/web_static.py](file:///home/adamoutler/kanban/kanban/web_static.py)
- [docs/qa/KAN-727/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-727/git-diff.patch)
- [docs/qa/KAN-727/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-727/unit-test-results.txt)
- [docs/qa/KAN-727/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-727/build-check.txt)

## Architecture & Security Evaluation

1. **Variant Symlink Containment & 50 MiB Cap (`_validate_variant`):**
   - `PrecompressedSPAStaticApp._validate_variant()` resolves `.br` and `.gz` candidates with `resolve(strict=True)`, verifies `resolved.is_relative_to(dist_root)` and `resolved.stat().st_size <= _MAX_FILE_SIZE`, and fails closed (returning `None` to fall back to a valid `.gz` or identity asset) on symlink escapes, oversized variants, or `OSError`/`RuntimeError`.
   - `_serve_file()` also enforces `file_size <= _MAX_FILE_SIZE` on the selected `actual_file` after `stat()`.

2. **Non-Blocking Event-Loop I/O, Chunked Streaming & Bounded ETag Cache:**
   - Offloads `stat()`, `_compute_sha16_chunked()`, small-file `read_bytes()`, and `_CHUNK_SIZE` (64 KiB) streaming reads/closes to `asyncio.to_thread()`.
   - Caches ETags by `(actual_file, encoding_tag)` keyed on `(mtime_ns, file_size)` with bounded FIFO eviction (`_MAX_ETAG_CACHE_ENTRIES = 2048`), eliminating repeated disk reads on `HEAD` and `304` revalidation requests.
   - Pre-opens and reads the first chunk before emitting `http.response.start`, converting mid-request TOCTOU `OSError` into a clean `404`.

3. **Percent-Encoded Reserved Prefix Blocking (`_resolve_spa_fallback`):**
   - Checks both `unquoted_path` and `raw_path` against `disallowed_prefixes` (while preserving legitimate `/oauth/device` SPA routes), ensuring percent-encoded paths such as `/%61pi/v1/...` return `404` rather than `index.html`.

## Verification & Quality Gates
- **Security Suite (`test_sec_perim_004.py -q -W error`):** `5 passed in 0.11s`
- **Storage & URL Contracts (`test_storage_and_url_contracts.py`):** `11 passed in 5.33s`
- **Web Static Regression + Coverage (`-q -W error`):** `13 passed in 15.28s`
- **ASGI App Routing Regression (`test_app.py`):** `10 passed in 7.44s`
- **Coverage:** `kanban/web_static.py` **97%** (`266` stmts, `84` branches), `test_sec_perim_004.py` **100%** (combined **98%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3929` files), `mypy` (`1630` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all clean with exit code `0`.
