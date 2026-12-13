## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/tests/security/test_sec_perim_004.py` | `L1-L266` | Test |
| `kanban/web_static.py` | `L7-L523` | Primary Source |

---

# Verification Proof Packet: KAN-727 (SEC-PERIM-004)

- **Ticket:** KAN-727 (`SEC-PERIM-004`, High, `CWE-59`)
- **Branch:** `fix/KAN-727-web-static-precompressed-bounds` (cleanly branched from `2bb29ef2`)

## Requirement-to-Implementation Mapping

1. **Pre-Compressed Variant Symlink Containment and 50 MiB Size Cap (`kanban/web_static.py`):**
   - Added `_validate_variant(candidate, dist_root)` called by `_select_encoding()` for both `.br` and `.gz` variants.
   - Resolves each variant with `resolve(strict=True)`, enforces `resolved.is_relative_to(dist_root)`, and enforces `resolved.stat().st_size <= _MAX_FILE_SIZE` (falling back safely to valid `.gz` or identity asset when `.br`/`.gz` escapes `dist_dir`, is broken, or exceeds 50 MiB).
   - Verified in `kanban/tests/security/test_sec_perim_004.py::test_sec_perim_004_variant_symlink_escape_and_size_cap_blocked`.

2. **Percent-Encoded Reserved Prefix Check in SPA Fallback (`kanban/web_static.py`):**
   - Updated `_resolve_spa_fallback()` to test both `unquoted_path` and `raw_path` against `disallowed_prefixes`, blocking `/%61pi/foo`, `/%6dcp/...`, `/%77s/...`, `/%73se/...`, `/%6fauth/token`, `/%69nternal/...`, `/%2ewell-known/...`, and `/%6clms.txt` (`404 Not Found`) while preserving `/oauth/device` (`/%6fauth/device`) SPA fallback.
   - Verified in `kanban/tests/security/test_sec_perim_004.py::test_sec_perim_004_percent_encoded_reserved_prefixes_rejected`.

3. **Non-Blocking I/O, Bounded ETag Cache, and Chunked Streaming (`kanban/web_static.py`):**
   - Added bounded FIFO `_etag_cache` (`_MAX_ETAG_CACHE_ENTRIES = 2048`) keyed by `(resolved_path, encoding_tag)` storing `(st_mtime_ns, file_size, etag)`, `_compute_sha16_chunked()`, `_resolve_etag_and_small_body()`, `_serve_large_file()`, and `_stream_200_from_handle()`.
   - `HEAD` and `304 If-None-Match` hit the ETag cache with zero disk body reads (and cache misses hash in 64 KiB chunks via `asyncio.to_thread`).
   - Large `GET` responses (`> 64 KiB`) stream 64 KiB chunks off the event loop via `asyncio.to_thread`, failing closed with `404` on pre-header `OSError`, while preserving `Path.read_bytes` error semantics for small files.
   - Verified in `kanban/tests/security/test_sec_perim_004.py::test_sec_perim_004_happy_path_and_chunked_large_asset`, `test_sec_perim_004_etag_cache_zero_reread_and_eviction`, and `test_sec_perim_004_concurrency_and_toctou_fail_closed`.

## Verification Evidence Summary

- **Feature Gate (`test_sec_perim_004.py -q -W error`):** Verified clean pass with 0 warnings.
- **Storage & URL Contracts (`test_storage_and_url_contracts.py -q`):** Verified clean pass.
- **Web Static & App Routing Regression (`test_sec_perim_004.py`, `test_web_static.py`, `test_app.py`):** Verified clean pass with `>=95%` branch+statement coverage on `kanban/web_static.py` and `100%` on `kanban/tests/security/test_sec_perim_004.py`.
- **Static Gates (`docs/qa/KAN-727/build-check.txt` and `build-or-typecheck.txt`):** `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`, and `uv run python -m scripts.check_no_dashes --all` all exit 0 with zero errors or warnings.
