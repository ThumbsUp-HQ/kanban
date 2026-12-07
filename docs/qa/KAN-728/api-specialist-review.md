# API Specialist Review - KAN-728 (SEC-PERIM-005)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-728` (`[SEC-PERIM-005][HIGH] JsonLimitsMiddleware Bypass via Duplicate/Non-JSON Content-Type, Duplicate Keys, and Substring 25 MiB Amplification`)
- **Commit Reviewed:** `e0efb1f0` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/api/middleware/json_limits.py](file:///home/adamoutler/kanban/kanban/api/middleware/json_limits.py)
- [docs/qa/KAN-728/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-728/git-diff.patch)
- [docs/qa/KAN-728/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-728/unit-test-results.txt)
- [docs/qa/KAN-728/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-728/build-check.txt)

## Architecture & Security Evaluation

1. **Duplicate `Content-Type` Rejection & Missing-Header API Guard:**
   - `_extract_request_headers()` rejects duplicate `Content-Type` headers fail-closed with HTTP `400 INVALID_HEADER` (`InvalidHeaderLimitError`), eliminating first-header vs. last-header parser divergence with Starlette.
   - Expands JSON media type recognition (`_JSON_MEDIA_TYPES = {"application/json", "text/json", "application/x-json"}` plus `+json`) and buffers missing-`Content-Type` requests on `/api/` and `/mcp/` routes (excluding anchored upload/icon paths) to enforce UTF-16 lone-surrogate scanning and structural JSON validation whenever the payload looks JSON-like (`{`, `[`, `"`).

2. **Duplicate-Key Count & Surrogate Enforcement (`object_pairs_hook`):**
   - `_parse_and_validate_json()` passes `_counting_pairs_hook` to `json.loads(..., object_pairs_hook=...)`, counting raw object keys before dictionary deduplication so duplicate-key floods cannot bypass `MAX_JSON_KEYS` (`5000`), and scanning every key for UTF-16 lone surrogates.

3. **Anchored 25 MiB Upload Path Matching & ASGI Safety:**
   - `is_large_upload_path()` replaces broad `"/attachments" in path` / `"/imports" in path` substring checks with strict anchored `_LARGE_UPLOAD_PATH_RE` matching plus explicit `".."` segment rejection, preventing 12.5x JSON buffer amplification on arbitrary paths.
   - Aborts cleanly on mid-body `http.disconnect` without forwarding partial JSON payloads, and wraps non-JSON streaming in `_handle_streaming_non_json()` with a `response_started` guard so `413` responses are never emitted after `http.response.start`.

## Verification & Quality Gates
- **Security Suite (`test_sec_perim_005.py -q -W error`):** `6 passed in 0.10s`
- **Storage & URL Contracts (`test_storage_and_url_contracts.py`):** `11 passed in 4.28s`
- **JsonLimits & Entity Icons Regression + Coverage:** `23 passed in 12.05s`
- **Coverage:** `kanban/api/middleware/json_limits.py` **96%** (`265` stmts, `114` branches), `test_sec_perim_005.py` **96%** (combined **96%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3984` files), `mypy` (`1642` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all clean with exit code `0`.
