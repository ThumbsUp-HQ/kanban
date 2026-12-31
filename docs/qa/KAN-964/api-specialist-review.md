# API & Middleware Security Architecture Specialist Review - KAN-964

**Ticket:** KAN-964 (`[SEC-DEPLOY-001]` Restrict `JsonLimitsMiddleware` 25 MiB Ceiling to Multipart Uploads and Preserve Streaming 413)
**Reviewer:** backend-architect (Native Custom Subagent)
**Branch Commit Audited:** `857fe717ddcd341c2255742b4785119c095a5a26` (`feat/KAN-964` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-964/changed-files-manifest.txt`)
**Verdict: APPROVED**

## Executive Summary

All `[SEC-DEPLOY-001]` middleware/ASGI security requirements and Round-1 `kanban/app.py` coverage requirements are completely resolved at commit `857fe717ddcd341c2255742b4785119c095a5a26`. `JsonLimitsMiddleware` strictly confines elevated `25 MiB` (`LARGE_UPLOAD_MAX_BODY_BYTES`), `2 MiB + 64 KiB` (`ICON_MAX_BODY_BYTES`), and `512 MiB + 64 KiB` (`BACKUP_UPLOAD_MAX_BODY_BYTES`) ceilings to `multipart/form-data` on anchored, traversal-free upload routes while keeping raw binary `image/png|jpeg|webp` avatar/icon uploads (`<= 2 MiB`), `application/json`, and missing-`Content-Type` API/MCP requests capped at `DEFAULT_MAX_BODY_BYTES` (`2 MiB`). Malformed/duplicate `Content-Length` headers fail closed with `400 INVALID_HEADER`, chunked streaming overflows deterministically emit `413 PAYLOAD_TOO_LARGE` without downstream `500` masking, and Starlette LIFO registration in `kanban/app.py` stamps `X-Request-ID` across all early `400`/`413`/`422` problem responses.

## Requirement-by-Requirement Verification

1. **Multipart-Only Elevated Body Ceilings & Traversal-Safe Route Anchoring (`kanban/api/middleware/json_limits.py:24-40, 138-180, 458-475`) - PASS**
   - `_has_path_traversal` (`json_limits.py:138-140`) blocks literal `..` segments and case-insensitive `%2e%2e`, `%2e.`, and `.%2e` across `is_large_upload_path`, `is_icon_upload_path`, and `is_backup_upload_path` while preserving dots inside legitimate workspace/project slugs.
   - `max_body_bytes_for_path` (`L163-L177`) grants elevated body ceilings exclusively when `media_type == "multipart/form-data"`; `application/json`, missing `Content-Type` (`is_missing_ct_api` at `L472` covering all `/api/` and `/mcp/` paths with zero upload-path bypass), and raw binary `image/png|jpeg|webp` avatar uploads remain bounded by `DEFAULT_MAX_BODY_BYTES` (`2 MiB`), with `MAX_JSON_DEPTH` (`32`), `MAX_JSON_KEYS` (`5000`), and UTF-16 lone-surrogate rejection (`422 INVALID_UTF8_SURROGATE`) enforced on JSON payloads.

2. **Strict `Content-Length` Parsing & Deterministic Streaming `413` Preservation (`kanban/api/middleware/json_limits.py:362-440`) - PASS**
   - `_extract_request_headers` (`L362-L391`) rejects duplicate `Content-Type` and duplicate, non-ASCII, signed (`+`/`-`), empty, underscore-containing, or negative `Content-Length` headers with `400 INVALID_HEADER` (`application/problem+json`).
   - `_handle_streaming_non_json` (`L400-L440`) tracks `overflow_error` and `response_started` inside `limited_streaming_receive` and `guarded_send`, suppressing downstream `ServerErrorMiddleware` or handler `500` responses when a streaming upload exceeds `max_bytes` and emitting a clean `413 PAYLOAD_TOO_LARGE` `application/problem+json` response.

3. **Starlette LIFO `RequestIdMiddleware` Ordering (`kanban/app.py:866-872, 1255-1268`) - PASS**
   - Both `create_internal_app` (`app.py:869-870`) and `create_app` (`app.py:1261-1265`) register `RequestIdMiddleware` after `JsonLimitsMiddleware` (Starlette LIFO wrap order), guaranteeing `RequestIdMiddleware` executes outermost and stamps `X-Request-ID` on early `400`, `413`, and `422` rejections.

4. **Unit Test Coverage, Full-Workspace Static Checks & QA Evidence Bounds - PASS**
   - `docs/qa/KAN-964/unit-test-results.txt` (`L1-L15`): `276 passed in 366.64s` under pure unfiltered `pytest -q -W error` (`0` warnings), achieving `97%` branch coverage on `kanban/api/middleware/json_limits.py` and `96%` branch coverage on `kanban/app.py` (`TOTAL 97%`).
   - `docs/qa/KAN-964/build-check.txt` (`L1-L27`): unedited full-workspace `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run python -m scripts.check_no_dashes --all` (`4901` formatted, `1931` mypy clean, `2` contracts kept / `0` broken).
   - Every `file:Lstart-Lend` citation in `docs/qa/KAN-964/message-to-reality-checker.md` (`L13-L22`, `337` Turn-1 lines `<= 400`) is verified within actual file line bounds (`<= wc -l`).
