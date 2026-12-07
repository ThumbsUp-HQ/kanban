# API Specialist Review - KAN-680 (`[SEC-MCP-004][HIGH]`)

- **Ticket:** `KAN-680` - Fail-Open Default Settings (`auth_enabled=False`, `allowed_origins=[]`) and Unwired Rate Limiter with Static HMAC Key
- **Commit Reviewed:** `c4174199` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `c4174199` closes all four `CWE-1188` misconfiguration vectors in the MCP server while preserving existing MCP tool schemas, LOD tiers, YAML output formatting, authenticated CLI/stdio requests omitting `Origin`, and strict `mcp -> kanban` layer isolation (`uv run lint-imports` passes with `2 kept, 0 broken`):

1. **Fail-Closed Auth Default:** `McpSettings.auth_enabled` now defaults to `True` (`mcp/settings.py:L35`), causing `create_mcp_app()` (`mcp/app.py:L359-L364`) to attach `McpAuthMiddleware` by default and reject unauthenticated/spoofed `X-KB-*` requests with `401`.
2. **Fail-Closed Origin Check (DNS-Rebinding Defense):** `McpProtocolHandler._check_request_preconditions` (`mcp/protocol.py:L512-L516`) rejects any request carrying an `Origin` header (including empty string) with `403 Forbidden Origin` when `allowed_origins` is empty, while continuing to allow authenticated non-browser CLI/stdio requests that omit `Origin`.
3. **Default Rate Limiter Wiring:** `create_mcp_app()` (`mcp/app.py:L347-L354`) wires `app.state.rate_limiter` (and all three surface sub-apps `agent_app`, `docs_app`, `admin_app`) via `_resolve_default_rate_limiter` (`L74-L99`), preferring explicit override, then `kanban_app.state.rate_limiter`, then `build_rate_limiter(...)` when engine/Valkey backends exist, and falling back to a bounded `InMemorySlidingWindowRateLimiter(max_keys=10_000)` (`L35-L71`).
4. **Static Rate-Limit HMAC Key Removed:** Replaced the static `b"\x01" * 32` fallback (`mcp/protocol.py:L752`) with `McpProtocolHandler._resolve_rate_limit_hmac_key` (`L482-L508`) and expanded `_resolve_mcp_session_hmac_key` (`L189-L198`) to check `KANBAN_SESSION_HMAC_KEY`, `KB_SESSION_HMAC_KEY_B64`, and `KB_SESSION_HMAC_KEY` before falling back to per-instance CSPRNG key material.

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** Unauthenticated/spoofed requests return `401`; disallowed or empty-allowlist `Origin` headers return `403 Forbidden Origin`; rate-limited `tools/call` requests return `429` with `code: "RATE_LIMITED"` and `Retry-After >= 1`.
- **Feature & Regression Tests (`docs/qa/KAN-680/unit-test-results.txt`):**
  - `mcp/tests/test_sec_mcp_004.py` (`-W error`): **4 passed in 0.17s**.
  - Kanban MCP + storage/URL contract tests: **20 passed in 7.56s**.
  - Full MCP suite (`--cov=mcp`): **514 passed, 4 warnings in 48.33s** (`TOTAL: 21835 stmts, 4788 branches -> 96%`).
  - Touched module coverage: `mcp/settings.py` **100%**, `mcp/app.py` **98%**, `mcp/protocol.py` **95%**, `mcp/tests/test_sec_mcp_004.py` **97%**.
- **Static Gates (`docs/qa/KAN-680/build-or-typecheck.txt`, all exit 0):** `ruff check`, `ruff format --check` (`3586 files`), `mypy` (`1535 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `scripts.check_no_dashes --all`.

## Final Verdict

**APPROVED** - Commit `c4174199` satisfies all `SEC-MCP-004` security invariants, contract requirements, and `>=95%` coverage thresholds (`95%-100%` on touched modules).
