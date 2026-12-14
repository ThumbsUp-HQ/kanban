# UI/UX Specialist Gate Review: KAN-715 (`SEC-MCP-010`)

- **Ticket:** `KAN-715` (`[SEC-MCP-010] Reflected Host and X-Forwarded-Host Injection in RFC 9728 Metadata and WWW-Authenticate Headers`, `CWE-644`)
- **Merged `main` Commit:** `b1a47ba4353058dd306d928ba35fed1510ad6662`
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Review Scope:** MCP Access Studio client configuration snippets (Claude Desktop / Claude Code, Cursor / VS Code, Antigravity, Gemini CLI / Gemini App, OpenAI Codex), RFC 9728 / RFC 8414 OAuth 2.1 discovery URL alignment, HTTP `401 WWW-Authenticate` Bearer challenge UX, local loopback vs. reverse-proxy deployment ergonomics, and frontend UI/style regression audit
- **Verdict:** **APPROVED**

---

## 1. Artifacts & Source Files Inspected

1. `mcp/metadata.py` (lines 1-634)
2. `mcp/auth.py` (lines 29-39, 307-503, 521-681)
3. `docs/qa/KAN-715/git-diff.patch` (lines 1-1688, including `mcp/tests/test_sec_mcp_010.py`)
4. `docs/qa/KAN-715/contract-sample.json` (lines 1-150)
5. Frontend MCP Access Studio & connection snippet consumers verified for end-to-end UX parity:
   - `kanban/web/src/features/settings/McpAccessStudio.tsx` (lines 1-1150)
   - `kanban/web/src/features/settings/McpUnifiedStudio.tsx` (lines 1-700)
   - `kanban/web/src/features/settings/McpConfigSnippetModal.tsx` (lines 1-409)
   - `kanban/web/src/features/settings/ConnectOAuthAppModal.tsx` (lines 1-535)

---

## 2. MCP Studio Snippets, OAuth Discovery & `WWW-Authenticate` UX Audit

### 2.1 MCP Access Studio Client Configuration Snippets (Claude, Cursor, Antigravity, Gemini CLI, Codex)
- **Static Bearer API Key Snippets (`McpConfigSnippetModal.tsx`, lines 49-147; `McpAccessStudio.tsx`, lines 630-639):**
  - `McpConfigSnippetModal.tsx` derives `origin = window.location.origin` (line 49) and generates scoped Streamable HTTP endpoint URLs across all three scope tiers (`Project`: `/mcp/${surface}/w/${workspaceSlug}/p/${projectKey}`, `Workspace`: `/mcp/${surface}/w/${workspaceSlug}`, `Global`: `/mcp/${surface}`, lines 51-60, 299-304).
  - Verified zero friction across every generated client configuration tab:
    - **Claude Code / Claude Desktop** (`activeTab === 'claude'`, lines 63-80): `mcpServers.kanban` (`type: "http"`, `url: endpointUrl`, `Authorization: Bearer <key>`) and `claude mcp add --transport http`.
    - **Cursor** (`activeTab === 'cursor'`, lines 81-96): `mcpServers.kanban` (`url: endpointUrl`, `Authorization: Bearer <key>`).
    - **Gemini CLI** (`activeTab === 'gemini'`, lines 97-113): `mcpServers.kanban` JSON and `gemini mcp add --transport http`.
    - **Antigravity (`agy`)** (`activeTab === 'antigravity'`, lines 114-130): `mcpServers.kanban` (`serverUrl: endpointUrl`, `Authorization: Bearer <key>`) and `agy mcp add --header`.
    - **OpenAI Codex** (`activeTab === 'codex'`, lines 131-147): `mcpServers.kanban` JSON and `codex mcp add`.
  - Authenticated `kb_agt_*`, `kb_doc_*`, and `kb_adm_*` API key requests in `McpAuthMiddleware.__call__` (`mcp/auth.py`, lines 539-681) authenticate directly via SHA-256 hash lookup and `/internal/v1/mcp/introspect` with zero extra configuration required.
- **OAuth 2.1 + PKCE `S256` Snippets (`McpConfigSnippetModal.tsx`, lines 148-173; `ConnectOAuthAppModal.tsx`, lines 141-215, 379-492):**
  - Both `McpConfigSnippetModal.tsx` (`OAuth 2.1` tab) and `ConnectOAuthAppModal.tsx` (`Gemini App`, `Claude Code`, `VS Code / Cursor`, `Antigravity`, `Codex`, plus headless RFC 8628 `/oauth/device` at lines 509-519) build `resourceUrl` from `window.location.origin` (`/mcp/${surface}[/w/${workspaceSlug}[/p/${projectKey}]]`) and display `RFC 8414 Authorization Server` as `${origin}/.well-known/oauth-authorization-server`.
  - When `window.location.origin` matches the server's configured `KB_PUBLIC_ORIGIN` (or `KB_ALLOWED_HOSTS` / local dev loopback), the browser-copied `resourceUrl` matches the exact `resource` identifier and `authorization_servers` origin returned by `build_protected_resource_metadata()` (`mcp/metadata.py`, lines 506-539) and verified by `_validate_bearer_jwt()` (`mcp/auth.py`, lines 378-431).

### 2.2 RFC 9728 OAuth Protected Resource Discovery URLs & Caching Semantics
- **Canonical Static Origin Binding (`mcp/metadata.py`, lines 142-160, 448-460, 580-634):**
  - When `KB_PUBLIC_ORIGIN` (or `KANBAN_PUBLIC_ORIGIN`, `KB_PUBLIC_BASE_URL`, `KANBAN_PUBLIC_BASE_URL`, `settings.public_origin`, or a non-placeholder `settings.public_base_url`) is configured, `resolve_public_base_url_with_source()` returns `(configured_origin, True)` unconditionally, ignoring untrusted `Host` and `X-Forwarded-Host` headers (`docs/qa/KAN-715/contract-sample.json`, lines 5-37).
  - Static-origin responses emit `Cache-Control: public, max-age=3600` with `Vary: Origin, Host, X-Forwarded-Host, X-Forwarded-Proto` (lines 589, 626-633), enabling fast edge caching without risk of Host-header cache poisoning.
  - Browser-based OAuth clients and preflight probes continue receiving `204 No Content` with `Access-Control-Allow-Origin: *` on `OPTIONS /.well-known/oauth-protected-resource*` (lines 585-592).
- **Zero-Config Local Dev & Standalone Loopback Ergonomics (`mcp/metadata.py`, lines 58-72, 119-140, 365-376):**
  - In non-production / standalone modes (`standalone`, `standalone_inprocess`, `standalone_embedded_pg`, `dev`, `development`, `local`, `test`), `DEV_LOOPBACK_HOSTS` (`localhost`, `127.0.0.1`, `[::1]`, `testserver`, `testclient`, `test`) are automatically allowlisted on any valid TCP port (`1..65535`) with `Cache-Control: no-store` (`docs/qa/KAN-715/contract-sample.json`, lines 39-69). Developers testing local MCP integrations on `http://localhost:8000` require zero extra environment variables.
- **Trusted Proxy Hop Selection & Fail-Closed Production Rejections (`mcp/metadata.py`, lines 203-228, 378-446, 478-487, 595-601):**
  - `X-Forwarded-Host` and `X-Forwarded-Proto` are honored strictly when the ASGI peer IP matches an explicit `KB_TRUSTED_PROXIES` / `KANBAN_TRUSTED_PROXIES` / `KB_FORWARDED_ALLOW_IPS` CIDR (no longer trusting `None`, `testclient`, or unconfigured `127.0.0.1` by default), using the **rightmost** proxy-appended hop (`_extract_rightmost_forwarded_value`, lines 378-400) and validating the authority against `KB_ALLOWED_HOSTS` / `KANBAN_ALLOWED_HOSTS`.
  - Un-allowlisted `Host` headers fail closed with HTTP `421 Misdirected Request` (`{"error": "untrusted_host", "message": "Untrusted Host header"}`) and `Cache-Control: no-store` (`docs/qa/KAN-715/contract-sample.json`, lines 71-92), while syntactically malformed authorities return HTTP `400` (`no-store`).

### 2.3 HTTP `401 WWW-Authenticate` Bearer Challenge Flows
- **Automated OAuth 2.1 Client Handshake (`mcp/auth.py`, lines 433-502):**
  - When an unauthenticated OAuth MCP client (Claude Code, Cursor, VS Code, Codex, or Google Gemini Connected Apps) sends its initial probe to `/mcp/{surface}[/w/{workspace_slug}[/p/{project_key}]]`, `_unauthorized_response()` resolves `_resolve_unauthorized_base_url(headers, scope)`.
  - On any valid deployment origin (`KB_PUBLIC_ORIGIN`, allowlisted `KB_ALLOWED_HOSTS` direct or via `KB_TRUSTED_PROXIES`, or non-production loopback), the `401` response emits:
    `WWW-Authenticate: Bearer realm="kanban-mcp", resource_metadata="<origin>/.well-known/oauth-protected-resource/mcp/<surface>[/w/<workspace_slug>[/p/<project_key>]]"` (`docs/qa/KAN-715/contract-sample.json`, lines 121-148).
  - Scope-path suffixes (`/w/.../p/...`) selected in `McpConfigSnippetModal` or `ConnectOAuthAppModal` propagate directly into `resource_metadata`, allowing MCP clients to auto-discover surface- and project-scoped OAuth metadata seamlessly.
- **Graceful RFC 6750 Fallback on Untrusted Hosts (`mcp/auth.py`, lines 455-467, 486-488):**
  - If an unauthenticated request carries an un-allowlisted or malformed `Host` header, `_resolve_unauthorized_base_url` returns `None` and `WWW-Authenticate` degrades cleanly to `Bearer realm="kanban-mcp"` (`docs/qa/KAN-715/contract-sample.json`, lines 94-119), preventing attacker-controlled OAuth discovery redirection while remaining 100% RFC 6750 compliant.
- **JWT Expected-Origin Parity (`mcp/auth.py`, lines 311-354):**
  - `_resolve_jwt_expected_origin()` uses the identical `get_configured_public_origin`, `is_trusted_proxy_scope`, `extract_validated_request_origin`, and `is_authority_allowlisted` pipeline, guaranteeing that OAuth 2.1 and Workload OIDC JWTs issued for the discovered resource origin pass `iss` and `aud` validation without origin-mismatch regressions.

---

## 3. UI Component & Style Regression Check

- Inspection of `docs/qa/KAN-715/git-diff.patch` (lines 1-1688) confirms the commit modifies strictly six Python backend and test files:
  1. `mcp/auth.py`
  2. `mcp/metadata.py`
  3. `mcp/tests/agent/test_sec_mcp_003.py`
  4. `mcp/tests/test_docs_kan18_coverage.py`
  5. `mcp/tests/test_metadata.py`
  6. `mcp/tests/test_sec_mcp_010.py`
- **Zero `kanban/web/` files** (TypeScript components, CSS stylesheets, design tokens, themes, or modal/table layouts) were modified. Breathable whitespace, light/dark/system theme rendering, focus-trap keyboard navigation (`ConnectOAuthAppModal.tsx` line 77, `McpAccessStudio.tsx` lines 420-423), and copy-to-clipboard flows exhibit **zero visual or behavioral regressions**.

---

## 4. Final Specialist Verdict

**Verdict:** `APPROVED`

Commit `b1a47ba4353058dd306d928ba35fed1510ad6662` cleanly closes `CWE-644` (`SEC-MCP-010`) by binding RFC 9728 protected-resource metadata, HTTP `401 WWW-Authenticate` `resource_metadata` challenges, and JWT expected-origin resolution strictly to configured public origins or allowlisted authorities (with explicit trusted-proxy peer verification and rightmost hop selection), while preserving zero-friction local loopback development, full compatibility with all MCP Access Studio client configuration snippets and OAuth 2.1 PKCE flows, and zero frontend UI regressions.
