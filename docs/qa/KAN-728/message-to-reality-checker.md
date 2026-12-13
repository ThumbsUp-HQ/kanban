## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/middleware/json_limits.py` | `L22-L474` | Primary Source |
| `kanban/tests/security/test_sec_perim_005.py` | `L1-L369` | Test |

---

# Verification Proof Packet: KAN-728 (SEC-PERIM-005)

- **Ticket:** KAN-728 (`SEC-PERIM-005`, High, `CWE-436`)
- **Branch:** `fix/KAN-728-json-limits-middleware` (cleanly branched from `c0d3c246`)

## Requirement-to-Implementation Mapping

1. **Reject Duplicate `Content-Type` Headers (`kanban/api/middleware/json_limits.py`):**
   - Added `_extract_request_headers()` counting `content-type` headers and failing closed with HTTP `400 INVALID_HEADER` (`InvalidHeaderLimitError`) whenever duplicate `Content-Type` headers are supplied.
   - Verified in `kanban/tests/security/test_sec_perim_005.py::test_sec_perim_005_duplicate_content_type_header_rejected_400`.

2. **Enforce Lone-Surrogate and Structural Checks When `Content-Type` Is Missing on API/MCP Routes (`kanban/api/middleware/json_limits.py`):**
   - Missing `Content-Type` (`not media_type`) on non-upload `/api/` and `/mcp/` routes now buffers up to `max_bytes`, runs `_decode_utf8_no_surrogates()`, and executes `_parse_and_validate_json()` whenever the payload starts with JSON delimiters (`{`, `[`, `"`), blocking depth/key/surrogate bypasses while preserving non-JSON plain text and empty body requests.
   - Verified in `kanban/tests/security/test_sec_perim_005.py::test_sec_perim_005_missing_content_type_enforces_json_and_surrogates`.

3. **Defeat Duplicate-Key `MAX_JSON_KEYS` Bypass (`kanban/api/middleware/json_limits.py`):**
   - Updated `_parse_and_validate_json()` to parse via `json.loads(..., object_pairs_hook=_counting_pairs_hook)`, counting every raw key (including duplicates) against `MAX_JSON_KEYS` (`5000`) and scanning every raw key (even overwritten duplicate keys) for UTF-16 lone surrogates.
   - Verified in `kanban/tests/security/test_sec_perim_005.py::test_sec_perim_005_duplicate_keys_and_substring_25mib_blocked`.

4. **Strict Anchored Upload Route Matching (`kanban/api/middleware/json_limits.py`):**
   - Replaced substring checks (`"/attachments" in path or "/imports" in path`) in `is_large_upload_path()` with strict anchored `_LARGE_UPLOAD_PATH_RE` matching only canonical attachment and admin import endpoints and rejecting `..` path segments.
   - Verified in `kanban/tests/security/test_sec_perim_005.py::test_sec_perim_005_happy_path_json_and_anchored_large_routes` and `test_sec_perim_005_duplicate_keys_and_substring_25mib_blocked`.

5. **Clean `http.disconnect` Abort and Response-Started Guard on 413 (`kanban/api/middleware/json_limits.py`):**
   - Aborts cleanly without forwarding truncated buffered chunks when `http.disconnect` arrives mid-body, while preserving single initial non-request passthrough (`_make_first_message_replay_receive`).
   - Added `_handle_streaming_non_json()` with `guarded_send` tracking `response_started` so `PayloadTooLargeLimitError` never emits a conflicting second `http.response.start` (`413`) frame after downstream started streaming a response.
   - Verified in `kanban/tests/security/test_sec_perim_005.py::test_sec_perim_005_mid_stream_disconnect_and_started_response_413_guard`.

## Verification Evidence Summary

- **Feature Gate (`test_sec_perim_005.py -q -W error`):** 6 passed, 0 warnings.
- **Storage & URL Contracts (`test_storage_and_url_contracts.py -q`):** 11 passed.
- **Middleware Regression + Branch Coverage (`test_sec_perim_005.py`, `test_json_limits_middleware.py`, `test_entity_icons.py`):** 23 passed with `>=95%` coverage on `kanban/api/middleware/json_limits.py` and `kanban/tests/security/test_sec_perim_005.py`.
- **Static Gates (`docs/qa/KAN-728/build-check.txt` and `build-or-typecheck.txt`):** `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`, and `uv run python -m scripts.check_no_dashes --all` all exit 0 cleanly.
