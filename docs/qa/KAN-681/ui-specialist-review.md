# UI Specialist Review - KAN-681 (`SEC-MCP-005`)

- **Ticket:** KAN-681 (`[SEC-MCP-005][HIGH] Post-Buffering 1 MiB Request Body Cap and Unthrottled initialize Session Eviction DoS`)
- **Commit Reviewed:** `9cbb5263` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `mcp/protocol.py` and `mcp/tests/test_sec_mcp_005.py`.
- Because no React components, CSS tokens, or browser layouts were altered, there are zero visual, whitespace, responsive, or WCAG AA accessibility regressions.

## UI & Client Integration Compatibility Verification
1. **Streaming 1 MiB Request Body Cap (`_read_bounded_body` in `mcp/protocol.py`):**
   - Pre-validates `Content-Length` (returning `400 Invalid Content-Length` on malformed/negative values and `413 Payload Too Large` above `request_body_limit_bytes`) and enforces the same 1 MiB cap incrementally while streaming `request.stream()`.
   - Standard MCP client JSON-RPC requests generated from `kanban/web/src/features/settings/McpConfigSnippetModal.tsx` and managed via `kanban/web/src/features/settings/McpAccessStudio.tsx` remain well under 1 MiB and continue to operate without wire-schema changes.
2. **Per-Principal `initialize` Rate Limit & Concurrent Session Quota:**
   - `_handle_initialize` enforces `MCP_INITIALIZE_RATE_LIMIT` (`30` hits / `60s`, `fail_mode="closed"`) returning structured RFC 7807 `429 RATE_LIMITED` with `Retry-After` (or `503 RATE_LIMIT_UNAVAILABLE` if the limiter backend is unavailable).
   - `InMemorySessionStore` enforces `DEFAULT_MAX_SESSIONS_PER_PRINCIPAL = 32` (pruning idle-expired sessions first) and raises `SessionQuotaExceededError` mapped to `429 SESSION_QUOTA_EXCEEDED`.
   - Legitimate MCP client onboarding flows shown in `McpConfigSnippetModal.tsx` and API key cards in `McpAccessStudio.tsx` open 1 to a few concurrent sessions per principal and are completely unaffected.
   - Error responses remain standard JSON / RFC 7807 Problem Details objects compatible with `kanban/web/src/api/problem.ts`.

## Verdict
**APPROVED** - Commit `9cbb5263` introduces zero frontend regressions and preserves full compatibility with MCP onboarding and access-management UI surfaces.
