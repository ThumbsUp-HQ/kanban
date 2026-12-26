# UI, UX & AX Specialist Gate Review - KAN-844

- **Ticket:** `KAN-844` (`[KB-MCP-SESSION-LRU] Evict Caller Oldest Idle MCP Session (>=10s, 0 In-Flight) at 32-Session Cap Before Returning 429 SESSION_QUOTA_EXCEEDED`)
- **Commit Audited:** `ba4ea8d325fa69cf970a8b5be7e5ac3109504a84`
- **Reviewer:** `ux-architect` (Native Read-Only Custom Subagent)
- **Screenshots:** `N/A - Non-UI MCP Session Lifecycle Ticket` (pure `mcp/protocol.py` Streamable HTTP session lifecycle and RFC 7807 diagnostic contract change; zero frontend component or CSS edits)

## 1. Agent & CLI Caller Ergonomics (AX Contract)

- **Zero-Friction Idle Slot Reclamation (`mcp/protocol.py:703-761`):** Short-lived CLI subprocesses and multi-agent wave workers that omit explicit `DELETE /mcp/agent` teardown no longer hit avoidable `429` lockouts when older sessions sit unused. At the per-caller `32`-session ceiling (`DEFAULT_MAX_SESSIONS_PER_PRINCIPAL = 32`), `_ensure_principal_capacity()` deterministically evicts only the caller's own oldest idle session (`in_flight == 0` and idle age `>= 10.0s`), while `get_session()` and `touch_session()` maintain true per-principal LRU ordering (`_move_principal_to_end`).
- **Active Tool & Stream Lease Protection (`mcp/protocol.py:470-488, 1404-1471`):** `_dispatch_with_in_flight()` acquires and releases per-session reference counts across both standard JSON-RPC responses and async `StreamingResponse` iterators (releasing deterministically on completion, `aclose()` client disconnect, exceptions, or `asyncio.CancelledError`), preventing active agent tool calls or SSE streams from suffering mid-flight eviction.
- **Spec-Compliant `404` Re-Initialization Flow (`contract-sample.json:27-33`):** Evicted `mcss1.*` session IDs are recorded in `_local_evicted` (bounded to `max(max_sessions * 4, 65_536)` and pruned past `_stateless_max_age_s`) without advancing global `_stateless_revocation_cutoff_iat` across other principals. Subsequent probes on an evicted session receive HTTP `404` with `"Session not found or expired; please re-initialize"`, prompting MCP Streamable HTTP (`2025-06-18`) clients to re-`initialize` cleanly without stateless resurrection.

## 2. RFC 7807 `429 SESSION_QUOTA_EXCEEDED` Diagnostic Clarity & Privacy

- **Structured Machine + Human Diagnostics (`mcp/protocol.py:1645-1660`, `contract-sample.json:34-52`):** When all 32 slots are genuinely active (`in_flight > 0`) or younger than the `10.0s` grace floor, `_handle_initialize()` returns an RFC 7807 problem payload containing:
  - `code: "SESSION_QUOTA_EXCEEDED"`, `status: 429`, `title: "Session Quota Exceeded"`
  - Structured integer counters: `limit`, `in_flight_count`, `recent_grace_count`, and `retry_after_seconds`
  - Clear summary `detail`: `"Active MCP session quota exceeded for caller (limit=32, in_flight=0, recent_grace=32, retry_after_seconds=4)"`
- **Accurate `Retry-After` Header:** Computed dynamically as `max(1, math.ceil(min_idle_evict_grace_s - oldest_non_inflight_age_s))` (e.g., `"4"` at `6.2s` elapsed, or `"60"` when all 32 slots are actively in-flight) instead of a static 60-second penalty, letting automated MCP retry loops resume as soon as the oldest idle slot crosses the 10-second grace boundary.
- **Zero Session-ID or Secret Leakage:** Verified in both `mcp/protocol.py` and `test_suite_2_negative_grace_429_and_diagnostics` that `429` responses omit `Mcp-Session-Id` headers and never expose `mcss1.*` session tokens, SHA-256 token digests, or internal principal keys in response bodies.

## 3. Test, Coverage & Build Verification

- **Unit & Security Non-Regression Suites (`unit-test-results.txt`):** `31/31` targeted tests (`test_session_quota_idle_lru.py`, `test_sec_mcp_005.py`, `test_sec_mcp_011.py`, `test_protocol.py`) and `74/74` extended MCP protocol/rate-limit/scoping tests passed (`98%` coverage on `test_session_quota_idle_lru.py`, `90%` overall on `mcp/protocol.py`).
- **Static & Architecture Checks (`build-check.txt`):** `ruff check mcp`, `ruff format --check mcp`, `mypy mcp`, `lint-imports` (`mcp forbidden from importing database KEPT`), and `scripts.check_no_dashes --all` all exited `0`.

Verdict: APPROVED
