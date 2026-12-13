## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `mcp/protocol.py` | `L22-L1100` | Primary Source |
| `mcp/tests/test_sec_mcp_005.py` | `L1-L500` | Test |

---

# KAN-681 (SEC-MCP-005) Forensic Verification Orientation

## Summary of Hardening Changes
- **Defect Closed (`SEC-MCP-005` / `CWE-770`):** Eliminated the post-buffering 1 MiB request body DoS and unthrottled `initialize` session-eviction DoS inside `mcp/protocol.py`:
  - **Streaming Incremental Request Body Cap (`mcp/protocol.py:L647-L670`, `L748-L751`):** Added `McpProtocolHandler._read_bounded_body` (wired from `handle_request`, replacing `await request.body()`). Pre-checks `Content-Length` (rejecting malformed or negative values with `400`, and values above `request_body_limit_bytes` with `413 Payload Too Large` before reading a single chunk), then streams `request.stream()` incrementally and aborts immediately with `413` the moment `total_bytes > limit` without buffering oversized chunked payloads in memory.
  - **Unified Rate Limiting on `initialize` & `tools/call` (`mcp/protocol.py:L68-L73`, `L672-L735`, `L922-L951`, `L1060-L1066`, `L1135-L1142`):** Added `MCP_INITIALIZE_RATE_LIMIT` (`30` hits per `60s`, `fail_mode="closed"`), `_get_request_app_state`, `_resolve_active_rate_limiter`, and shared `_enforce_rate_limit`. `_handle_initialize` enforces `MCP_INITIALIZE_RATE_LIMIT` keyed by `_resolve_initialize_principal_key` (authenticated `principal_id`, else `token_sha256`, else client IP) before calling `create_session()`, returning `429 RATE_LIMITED` with `Retry-After` on bursts or `503 RATE_LIMIT_UNAVAILABLE` when a closed limiter fails.
  - **Per-Principal Session Quotas (`mcp/protocol.py:L76`, `L269`, `L397-L468`, `L953-L1080`):** Added `DEFAULT_MAX_SESSIONS_PER_PRINCIPAL = 32`, `SessionQuotaExceededError`, `Session.principal_key`, `_principal_sessions` index, `_drop_principal_index`, and `_prune_expired_principal_sessions` on `InMemorySessionStore`. Active sessions are tracked per principal, idle-expired sessions are pruned before checking quota, global LRU eviction and `delete_session` update the index cleanly, and exceeding `max_sessions_per_principal` raises `SessionQuotaExceededError` (mapped by `_handle_initialize` to `429 SESSION_QUOTA_EXCEEDED`), preventing an attacker from evicting other callers' active sessions.
- Visual screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.

## Requirement-to-Proof Mapping
1. **Authorized Happy-Path Non-Regression:** `mcp/tests/test_sec_mcp_005.py::test_case_1_authorized_happy_path_non_regression` verifies chunked streaming `initialize`, `tools/call`, and `DELETE` session cleanup succeed (`200`/`204`).
2. **Exploit / Bypass Closure (`SEC-MCP-005`):** `mcp/tests/test_sec_mcp_005.py::test_case_2_exploit_bypass_closure_sec_mcp_005` verifies: (a) `Content-Length > limit` aborts `413` with zero chunks pulled from `request.stream()`, (b) oversized chunked POST without `Content-Length` aborts `413` immediately at chunk #2 without reading trailing chunks, (c) `initialize` flood hits `429 RATE_LIMITED` at `limit + 1`, and (d) per-principal session quota hits `429 SESSION_QUOTA_EXCEEDED` while victim caller's session stays active.
3. **Environment & Mode Compatibility Parity:** `test_case_3_environment_and_mode_compatibility_parity` verifies idle-TTL pruning restores quota, global LRU eviction cleans `_principal_sessions`, `503 RATE_LIMIT_UNAVAILABLE` fail-closed handling, and custom non-`InMemorySessionStore` compatibility.
4. **Resource, Concurrency & Boundary Limits:** `test_case_4_resource_concurrency_and_boundary_limits` verifies exact `request_body_limit_bytes` vs `limit + 1` threshold (`200` vs `413`) and concurrent `asyncio.gather` `initialize` flood isolation.
5. **Static & Test Verification:**
   - All 5 static gates (`ruff check .`, `ruff format --check .`, `mypy` 1536 source files, `lint-imports` 2 kept/0 broken, `python -m scripts.check_no_dashes --all`) exited `0` (logs in `build-check.txt` and `build-or-typecheck.txt`).
   - `mcp/tests/test_sec_mcp_005.py`: 4/4 passed (`-W error`, 0 warnings, 96% cov); `kanban/tests/contracts/test_storage_and_url_contracts.py` + `kanban/tests/mcp/`: 20/20 passed; `mcp/tests/`: 518/518 passed (`mcp/protocol.py` 95%, total `mcp` 96% cov). Raw logs in `unit-test-results.txt`.
