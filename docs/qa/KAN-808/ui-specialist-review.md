# UI Specialist Review - KAN-808 (SEC-MCP-001)

- **Ticket:** `KAN-808` (`[SEC-MCP-001][CRITICAL] Internal API Path Traversal and Query/Fragment Injection via Unencoded Tool Parameters`)
- **Commit Reviewed:** `fb041767` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate for MCP Changes)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-808` is a pure backend MCP gateway and internal-service boundary hardening change scoped to:
- `mcp/internal_client.py`
- `mcp/auth.py`
- `mcp/protocol.py`
- `mcp/help.py`
- `mcp/surfaces/admin/manage_access_policies.py`
- `mcp/surfaces/agent/add_comment.py`
- `mcp/surfaces/agent/complete_work.py`
- `mcp/surfaces/agent/create_ticket.py`
- `mcp/surfaces/agent/read_ticket.py`
- `mcp/surfaces/agent/transition_ticket.py`
- `mcp/surfaces/docs/search.py`
- `kanban/api/internal/mcp_ephemeral.py`
- `mcp/tests/agent/test_sec_mcp_001.py` (plus updated service-principal expectations in `kanban/tests/security/test_ephemeral_mcp_tokens.py` and `kanban/tests/security/test_internal_route_isolation.py`)

Zero frontend files, stylesheets, or REST response DTOs were modified.

---

## 2. Frontend & MCP Client UX Compatibility Audit

### 2.1 MCP Config Snippets & Onboarding (`kanban/web/src/features/settings/McpConfigSnippetModal.tsx`)
- `McpConfigSnippetModal.tsx` (`L51-L173`) generates client configuration snippets for Claude Code, Cursor, Gemini CLI, Antigravity (`agy`), OpenAI Codex, and OAuth 2.1 + PKCE targeting `/mcp/{surface}`, `/mcp/{surface}/w/{workspaceSlug}`, `/mcp/{surface}/w/{workspaceSlug}/p/{projectKey}`, and `/.well-known/oauth-authorization-server`.
- None of the MCP transport URLs, scope headers (`X-KB-Scope-Workspace`, `X-KB-Scope-Project`, `X-KB-Scope-Global`), or OAuth discovery flows were changed in `fb041767`. All generated UI snippets remain 100% valid and copy-paste ready.

### 2.2 MCP Access Studio Tool Catalog (`kanban/web/src/features/settings/McpAccessStudio.tsx`)
- `McpAccessStudio.tsx` (`L42-L100`) enumerates `SURFACE_TOOLS` and `WRITE_MCP_TOOLS` across `agent`, `docs`, and `admin` surfaces for tool-narrowing checkboxes.
- Zero MCP tool names, JSON-RPC input schemas, LOD tiers, or `InlineSafeDumper` YAML output formats were altered in `fb041767`.
- `encode_path_segment` (`mcp/internal_client.py:L49-L58`) preserves all legitimate canonical identifiers (e.g., `KANBA`, `KAN-808`, UUIDs, `@handle` -> `%40handle`) while rejecting path traversal (`..`, `.`), query/fragment smuggling (`?`, `#`), and ASCII control characters with clear, structured `KbMcpError(McpErrorCode.VALIDATION_FAILED, ..., field=...)` messages for MCP clients.

### 2.3 Internal Ephemeral Token Revocation (`kanban/api/internal/mcp_ephemeral.py`)
- Restricting `verify_revoke_auth` to `("agent-runtime", "kanban-api")` affects only internal service-to-service calls on `/internal/v1/mcp/ephemeral-tokens/by-execution/{execution_id}/revoke`.
- No browser/frontend view calls `/internal/v1/*`, so zero frontend views or user workflows are impacted.

---

## 3. Final Verdict

**`APPROVED`** - Backend MCP path-encoding, post-build URL verification, `/internal/v1/*` isolation, and internal service-principal hardening in commit `fb041767` introduce zero frontend/UI regressions and preserve 100% compatibility with `McpConfigSnippetModal.tsx`, `McpAccessStudio.tsx`, and all MCP client UX contracts.
