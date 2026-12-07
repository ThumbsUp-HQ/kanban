# API Specialist Review - KAN-681 (`[SEC-MCP-005][HIGH]`)

- **Ticket:** `KAN-681` - Post-Buffering 1 MiB Request Body Cap and Unthrottled `initialize` Session Eviction DoS
- **Commit Reviewed:** `9cbb5263` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `9cbb5263` closes both `CWE-770` DoS vectors in `mcp/protocol.py` while preserving MCP 2025-06-18 wire contracts, chunked POST support, `DELETE` session cleanup, and strict `mcp -> kanban` layer boundaries:

1. **Streaming Pre-Allocation 1 MiB Request Body Cap (`mcp/protocol.py`):**
   - `_read_bounded_body` pre-checks `Content-Length` (rejecting non-integer or negative values with `400 Invalid Content-Length` and values exceeding `request_body_limit_bytes` with `413 Payload Too Large`) and incrementally reads `request.stream()`, aborting immediately with `413` the moment `total_bytes > limit` without buffering oversized chunked payloads in RAM.
2. **`initialize` Rate Limiting & Shared Enforcement (`mcp/protocol.py`):**
   - Introduces `MCP_INITIALIZE_RATE_LIMIT` (`limit=30`, `window_seconds=60`, `fail_mode="closed"`) and unified `_resolve_active_rate_limiter` / `_enforce_rate_limit` helpers covering both `initialize` (keyed by `principal:<id>` -> `token:<sha256>` -> `ip:<host>`) and `tools/call`. Returns `429 RATE_LIMITED` (with `Retry-After`) or `503 RATE_LIMIT_UNAVAILABLE` on fail-closed backend failure.
3. **Per-Principal Session Quotas (`InMemorySessionStore`):**
   - Tracks per-principal active session indexes (`_principal_sessions`), prunes idle-expired sessions for that principal before enforcing `DEFAULT_MAX_SESSIONS_PER_PRINCIPAL = 32`, and raises `SessionQuotaExceededError` (mapped to `429 SESSION_QUOTA_EXCEEDED` with `Retry-After: 60`) so one principal cannot evict other tenants' sessions. Cleans up per-principal indexes on LRU eviction, idle expiration, and `delete_session`.

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** `400 Invalid Content-Length`, `413 Payload Too Large`, `429 RATE_LIMITED`, `429 SESSION_QUOTA_EXCEEDED`, `503 RATE_LIMIT_UNAVAILABLE`.
- **Tests & Coverage (`docs/qa/KAN-681/unit-test-results.txt`, exit 0):**
  - `mcp/tests/test_sec_mcp_005.py` (`-W error`): **4 passed in 0.11s**.
  - Kanban storage/URL contract + live MCP mount tests: **20 passed in 7.74s**.
  - Full MCP suite (`--cov=mcp`): **518 passed, 4 warnings in 52.67s** (`TOTAL: 22147 stmts, 4848 branches -> 96%`; `mcp/protocol.py` **95%**, `mcp/tests/test_sec_mcp_005.py` **96%**).
- **Static Gates (`docs/qa/KAN-681/build-check.txt`, all exit 0):** `ruff check`, `ruff format --check` (`3588 files`), `mypy` (`1536 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `scripts.check_no_dashes --all`.

## Final Verdict

**APPROVED** - Commit `9cbb5263` cleanly closes `SEC-MCP-005` with streaming body bounds, `initialize` rate limiting, per-principal session quotas, and `95%` coverage on `mcp/protocol.py`.
