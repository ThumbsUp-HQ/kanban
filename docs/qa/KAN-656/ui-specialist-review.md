# UI Specialist Review - KAN-656 (`SEC-AUTH-002`)

- **Ticket:** KAN-656 (`[SEC-AUTH-002][CRITICAL] Bearer Tokens Can Mint Unrestricted Long-Lived MCP API Keys via POST /api/v1/mcp-keys (Plus Fail-Open AAL2 Default)`)
- **Commit Reviewed:** `a433d905` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/api/v1/mcp_keys.py`, `kanban/security/mcp_keys.py`, and `kanban/tests/api/test_sec_auth_002.py`.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## MCP Access Studio (`McpAccessStudio.tsx`) Compatibility Verification
1. **Interactive Browser Session & Fresh AAL2 Step-Up Flow (`McpAccessStudio.tsx` & `settingsApi.ts`):**
   - `mintUnifiedMcpKey` (`kanban/web/src/features/settings/settingsApi.ts:111-117`) calls `POST /api/v1/mcp-keys` via `apiFetch` using interactive browser session cookies and CSRF protection (never Bearer credentials).
   - `mint_unified_mcp_key` (`kanban/api/v1/mcp_keys.py`) now enforces `require_aal2(max_age_seconds=900)` on interactive browser sessions, returning canonical `403 AAL2_REQUIRED` / `403 AAL2_STALE` when step-up is needed.
   - `apiFetch` automatically intercepts `AAL2_REQUIRED` / `AAL2_STALE`, invokes the global AAL2 step-up modal, and replays the mint request seamlessly once verified; `McpAccessStudio.tsx` already imports and handles `isAal2StepUpCancelled` (`McpAccessStudio.tsx:26`), ensuring clean cancellation UX without spurious error banners.
2. **Response DTO & Input Bound Parity:**
   - `UnifiedMcpKeyMintResponse` (`201`, `Location` header, `raw_key`, `key_prefix`, `scope_tier`, `allowed_projects`, etc.) is 100% unchanged, preserving the one-time key reveal modal and `McpConfigSnippetModal.tsx` onboarding flow.
   - New request array bounds (`MAX_KEY_SCOPES = 16`, `MAX_KEY_CIDRS = 64`, `MAX_KEY_PROJECTS = 256`, `MAX_KEY_TOOLS = 256`) sit well above normal UI selections (`SURFACE_TOOLS` defines 7 to 11 tools per surface) and return standard Pydantic `422` validation errors when exceeded.
   - Fixing the fail-open AAL2 fallback in `mint_mcp_api_key` (`effective_aal = 1` instead of `2` when `app.aal_level` is unset or errors) has zero impact on authenticated AAL2 browser sessions.

## Verdict
**APPROVED** - Commit `a433d905` introduces zero frontend regressions and integrates seamlessly with `McpAccessStudio.tsx` and the global AAL2 step-up flow.
