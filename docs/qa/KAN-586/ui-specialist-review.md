# UI/UX Specialist Review: KAN-586

- **Reviewer:** `ui-spec-4` (`ux-architect` role)
- **Target Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan586-47f5077b`
- **Branch / Commit:** `feat/KAN-586-mcp-bearer-oauth2` (`22df91f4`)
- **Status:** `APPROVED`

## 1. Snippet Accuracy & Tool List Parity

- **`kanban/web/src/features/settings/McpConfigSnippetModal.tsx`:**
  - `claude` tab updated from `type: 'sse'` to `type: 'http'` and `claude mcp add --transport http kanban ...`.
  - `gemini` (Gemini CLI) split from `antigravity`: emits `"url"` and `gemini mcp add --transport http kanban ...`.
  - `antigravity` emits `"serverUrl"`, `Authorization: Bearer ...`, and `agy mcp add --header "Authorization: Bearer ..." kanban ...`.
  - `oauth` tab removes bogus `agy mcp add ... --auth oauth` and directs Antigravity users to `agy mcp add --header "Authorization: Bearer ..." kanban ...`.
- **`kanban/web/src/features/settings/ConnectOAuthAppModal.tsx`:**
  - `antigravity` tab replaces `"auth": "oauth"` and `agy mcp add ... --auth oauth` with `"headers": { Authorization: 'Bearer <your-mcp-key>' }` and `agy mcp add --header "Authorization: Bearer <your-mcp-key>" kanban ...`.
  - `gemini` tab protocol note updated from `Streamable HTTP (SSE)` to `Streamable HTTP`.
- **`kanban/web/src/features/settings/McpAccessStudio.tsx`:**
  - `update_workpad` added to both `SURFACE_TOOLS.agent` and `WRITE_MCP_TOOLS`.

## 2. Design System, CSS & Quality Gates

- **`tokens.css` untouched:** Verified `git diff c96dba24..HEAD -- 'kanban/web/src/styles/tokens.css' '*/tokens.css'` is empty.
- **Zero JSX `style={{...}}`:** Verified across `McpConfigSnippetModal.tsx`, `ConnectOAuthAppModal.tsx`, and `McpAccessStudio.tsx`.
- **Responsive CSS (`McpConfigSnippetModal.css`):** Added mobile wrapping and `min-width: 0` rules for `.kb-snippet-modal-card`, `.kb-snippet-url-row`, `.kb-snippet-url-select`, `.kb-snippet-tabs-row`, and `.kb-snippet-llms-callout`.
- **Checks & Coverage:**
  - `npm --prefix kanban/web run check:api`: exited `0`.
  - `eslint . --max-warnings 0` and `tsc -b && vite build`: exited `0` (`docs/qa/KAN-586/build-check.txt`).
  - Vitest full suite (`docs/qa/KAN-586/unit-test-results.txt`): `309/309` test files, `4878` tests passed; global coverage `98.71%` statements, `95.03%` branches (`>=95.00%`), `98.58%` functions, `99.15%` lines.

## 3. Live Zero-Mock Playwright Visual Audit (`docs/qa/KAN-586/screenshots/`)

- `playwright-report.json`: `page_errors_count: 0`, `csp_violations_count: 0`.
- Inspected all 9 screenshots (`1440x900` Light/Dark and `390x844` Mobile):
  - `connect-oauth-modal-desktop-dark.png`, `connect-oauth-modal-desktop-light.png`, `connect-oauth-modal-mobile.png`: Clean modal hierarchy, legible Light/Dark contrast, accurate Antigravity `serverUrl` + `agy mcp add --header ...` snippet, and clean mobile wrapping without overflow.
  - `mcp-snippet-modal-desktop-dark.png`, `mcp-snippet-modal-desktop-light.png`, `mcp-snippet-modal-mobile.png`: Clean Light/Dark contrast, accurate Antigravity `serverUrl` + Bearer snippet, and responsive mobile tab/select wrapping.
  - `oauth-authorize-desktop-dark.png`, `oauth-authorize-desktop-light.png`, `oauth-authorize-mobile.png`: `/oauth/authorize` consent card (`Authorize Google Gemini App`, redirect host badge, signed-in principal, `Target MCP Surface: AGENT`, `agent:read`/`agent:write` scopes, Project Scope selector, `Deny`/`Approve` actions) renders cleanly across Desktop Dark, Desktop Light, and Mobile viewports.
