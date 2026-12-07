# UI Specialist Review - KAN-680 (SEC-MCP-004)

- **Ticket:** `KAN-680` (`[SEC-MCP-004][HIGH] Fail-Open Default Settings (auth_enabled=False, allowed_origins=[]) and Unwired Rate Limiter with Static HMAC Key`)
- **Commit Reviewed:** `c4174199` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate for MCP Changes)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-680` is a pure backend MCP server configuration and middleware hardening change scoped to:
- `mcp/settings.py`
- `mcp/app.py`
- `mcp/protocol.py`
- `mcp/tests/test_sec_mcp_004.py`, `mcp/tests/test_lod_help.py`, `mcp/tests/test_protocol.py`

Zero frontend files, CSS tokens, MCP tool schemas, LOD projections, or REST response DTOs were modified.

---

## 2. Frontend & MCP Client UX Compatibility Audit

- **MCP Config Snippets (`kanban/web/src/features/settings/McpConfigSnippetModal.tsx`):** All generated CLI/IDE configuration snippets (Claude Code, Cursor, Gemini CLI, Antigravity, OpenAI Codex, OAuth 2.1) include explicit `Authorization: Bearer <token>` or OAuth 2.1 authentication. Defaulting `McpSettings.auth_enabled = True` (`mcp/settings.py:L35`) aligns server defaults with all UI-generated MCP configs.
- **Origin DNS-Rebinding Guard (`mcp/protocol.py:L510-L516`):** Non-browser CLI/stdio MCP clients that omit the `Origin` header continue working unchanged, while browser-originated requests with an unlisted or empty `Origin` receive deterministic `403 Forbidden Origin`.
- **Default Rate Limiter Wiring (`mcp/app.py:L30-L95, L347-L355`):** Automatically wiring `app.state.rate_limiter` (reusing `kanban_app.state.rate_limiter` / PG / Valkey or `InMemorySlidingWindowRateLimiter`) and replacing static `b"\x01" * 32` with `_resolve_rate_limit_hmac_key` enforces canonical `429 RATE_LIMITED` + `Retry-After` responses on abusive bursts with zero impact on normal UI or MCP client workflows.

---

## 3. Final Verdict

**`APPROVED`** - Fail-closed MCP defaults, Origin validation, default rate-limiter wiring, and HKDF/CSPRNG rate-limit HMAC keys in commit `c4174199` (`mcp/settings.py`, `mcp/app.py`, `mcp/protocol.py`) introduce zero frontend/UI regressions and preserve 100% compatibility with `McpConfigSnippetModal.tsx` and `McpAccessStudio.tsx`.
