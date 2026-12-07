# UI Specialist Review - KAN-682 (`SEC-MCP-006`)

- **Ticket:** KAN-682 (`[SEC-MCP-006][HIGH] Project-Pinned Connection Scope Bypasses on Batch identifiers, create_ticket Early Return, and Unchecked Parameters`)
- **Commit Reviewed:** `f1843eb6` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `mcp/scoping.py`, `mcp/surfaces/agent/complete_work.py`, and `mcp/tests/agent/test_sec_mcp_006.py`.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## MCP Project-Scoped Client UX Compatibility Verification
1. **Project-Pinned Endpoint & Snippet Parity (`kanban/web/src/features/settings/McpConfigSnippetModal.tsx` & `McpAccessStudio.tsx`):**
   - `McpConfigSnippetModal.tsx` generates Mode C project-pinned connection snippets (`/mcp/{surface}/w/{workspace}/p/{project}`) and workspace/global snippets (`/mcp/{surface}`), while `McpAccessStudio.tsx` manages workspace- and project-scoped API keys.
   - Removing the premature early return in `enforce_connection_scope_on_tool_call` (`mcp/scoping.py`) and validating all target-bearing fields (`identifier`, `identifiers[]`, `parent`, `ticket`, `id`, `source`, `target`, `issue`, `issue_key`, nested `children[]`, and `links[]`) preserves 100% of legitimate in-project tool calls and keeps all MCP tool names, input schemas, and YAML output formats unchanged.
   - `link_knowledge` explicitly exempts `source` from issue-key prefix matching because `source` is a document slug/UUID (e.g., `doc-1`), avoiding false-positive rejections during knowledge-graph linking workflows.
2. **Defense-in-Depth Batch Enforcement & Actionable Error Hints (`mcp/surfaces/agent/complete_work.py`):**
   - `complete_work` and `_complete_single` invoke `_enforce_complete_work_scope` before dispatching any upstream API calls, ensuring mixed batches like `identifiers=['ALLOWED-1', 'FOREIGN-2']` fail closed upfront with zero partial state mutations.
   - Violations emit canonical `KbMcpError(McpErrorCode.CONNECTION_SCOPE_VIOLATION)` with structured `pinned_scope` metadata and a clear onboarding `hint` (`/mcp/agent/w/{workspace}/p/{attempted}` or `/mcp/agent`) that aligns directly with the connection URLs presented in `McpConfigSnippetModal.tsx`.

## Verdict
**APPROVED** - Commit `f1843eb6` introduces zero frontend regressions and maintains full compatibility with `McpConfigSnippetModal.tsx` and `McpAccessStudio.tsx` project-pinned MCP workflows.
