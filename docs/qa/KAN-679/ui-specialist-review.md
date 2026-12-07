# UI Specialist Review - KAN-679 (SEC-MCP-003)

- **Ticket:** `KAN-679` (`[SEC-MCP-003][HIGH] Workload JWT Fast Path Bypasses JTI Revocation, Audience Binding, and Optional Issuer Verification`)
- **Commit Reviewed:** `83c8da51` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate for MCP Changes)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-679` is a pure backend JWT verification and MCP gateway introspection hardening change scoped to:
- `mcp/auth.py`
- `kanban/security/mcp_keys.py`
- `kanban/oauth/jwt.py`
- `mcp/tests/agent/test_sec_mcp_003.py`, `mcp/tests/agent/test_sec_mcp_002.py`, `mcp/tests/test_workload_jwt_auth.py`

Zero frontend components, stylesheets, REST response DTOs, MCP tool names, or LOD output formats were altered.

---

## 2. Frontend & MCP Client UX Compatibility Audit

### 2.1 Workload Identity Federation UI (`kanban/web/src/features/settings/McpUnifiedStudio.tsx`)
- `WorkloadFederationSection` (`McpUnifiedStudio.tsx:L22, L81`) restricts workload identity policy surfaces strictly to `'agent' | 'docs'`, matching the backend fail-closed `token_surface not in ("agent", "docs")` guard in `mcp/auth.py:L404` and `kanban/security/mcp_keys.py:L182`.
- All `/api/v1/admin/workload-identities*` CRUD routes and DTOs consumed by `McpUnifiedStudio.tsx` are untouched.
- `introspect_subject_token` (`kanban/security/mcp_keys.py:L914-L968`) preserves both UUID `allowed_project_ids` and canonical uppercase `workload_proj_keys` and binds `key_id=jti_uuid` for deterministic revocation cache eviction.

### 2.2 MCP Config Snippets & OAuth 2.1 Onboarding (`kanban/web/src/features/settings/McpConfigSnippetModal.tsx`)
- `McpConfigSnippetModal.tsx` (`L51-L173`) generates `/mcp/{surface}`, `/mcp/{surface}/w/{workspaceSlug}`, `/mcp/{surface}/w/{workspaceSlug}/p/{projectKey}`, and `/.well-known/oauth-authorization-server` snippets across Claude Code, Cursor, Gemini CLI, Antigravity (`agy`), OpenAI Codex, and OAuth 2.1 tabs.
- `_extract_surface_from_resource_url` (`mcp/auth.py:L350-L370`) continues accepting scoped OAuth audience URLs (`/mcp/{surface}/w/{ws}...`), while workload JWTs with `aud = {origin}/mcp/{surface}` and `iss = {origin}` validate cleanly via `_resolve_jwt_expected_origin` and `/internal/v1/mcp/introspect` (cached up to `min(15s, remaining_exp)`).
- Rejected revoked/unverified JWTs return standard `401` (with RFC 9728 `WWW-Authenticate` `resource_metadata`) or `403 SURFACE_KEY_MISMATCH`, preserving 100% OAuth/MCP client compatibility.

---

## 3. Final Verdict

**`APPROVED`** - Backend workload JWT introspection, JTI revocation, audience binding, and issuer enforcement in commit `83c8da51` (`mcp/auth.py`, `kanban/security/mcp_keys.py`, `kanban/oauth/jwt.py`) introduce zero frontend/UI regressions and maintain 100% compatibility with `McpUnifiedStudio.tsx` and `McpConfigSnippetModal.tsx`.
