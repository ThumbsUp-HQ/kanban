# KAN-586 Verification Packet for reality-checker

- Ticket: KAN-586 (`[KB-MCP-BEARER-AND-OAUTH2-VERIFICATION] Harden & Unit-Test MCP Bearer (agy) and OAuth 2.0/2.1 (Google Gemini App) Auth Workflows End-to-End`)
- Branch: `feat/KAN-586-mcp-bearer-oauth2`
- Base Commit: `c96dba24`

## Summary of Implemented Changes
1. Stateless HMAC `Mcp-Session-Id` Recovery (`mcp/protocol.py`, `kanban/storage_contracts.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`):
   - Registered `mcp/session-v1` in `SESSION_HMAC_HKDF_PURPOSES` (`CRYP-03`) with KAT vector preserved.
   - Minted HMAC-SHA256 signed `mcss1.<payload>.<sig>` session IDs binding `surface`, `protocol_version`, `token_sha256`, `scope_fingerprint`, and `issued_at` using `hmac.compare_digest`, paired with a `DELETE` tombstone set, `touch_session`, and `session.surface == self.surface` check.
2. Slashless & Trailing-Slash `/mcp` Routing + `202 Accepted` (`kanban/app.py`, `mcp/app.py`, `deploy/caddy/Caddyfile`, `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, `kanban/standalone/export_service.py`):
   - Added `_ExactPathAsgiRoute("/mcp", proxy)` and `redirect_slashes=False` with trailing-slash normalization (zero `405`/`307` redirects).
   - Returned `202 Accepted` on JSON-RPC notifications (`notifications/initialized`).
   - Updated Caddyfile (`@mcp path /mcp /mcp/*`), exported Caddyfile (`/.well-known/*`, `/oauth/*`), and `mcp-server` entrypoint (`uvicorn mcp.app:create_mcp_app --factory`).
3. Bearer Keys & Tool Capabilities (`kanban/api/v1/mcp_keys.py`, `auth_mcp_keys.py`, `admin/mcp_keys.py`, `kanban/security/mcp_keys.py`, `mcp/auth.py`, `mcp/scoping.py`, `mcp/protocol.py`):
   - Defaulted developer agent `capability_mask` to `31` (`VIEW|COMMENT|EDIT|TRANSITION|LINK`).
   - Registered `update_workpad` (`agent:write`, `Capability.EDIT`) and filtered `tools/list` by `capability_mask`.
   - Fixed workload JWT and server-tier OAuth JWT introspection in `introspect_subject_token`.
4. OAuth 2.0/2.1 & Reverse Proxy Hardening (`mcp/metadata.py`, `mcp/auth.py`, `kanban/oauth/server.py`, `kanban/oauth/jwt.py`, `kanban/oauth/device.py`, `kanban/api/v1/oauth.py`, `kanban/security/headers.py`, `deploy/standalone/entrypoint.py`, `database/models/oauth.py`, `database/migrations/versions/p6_31_oauth_grant_resource_and_pkce_enforce.py`):
   - Honored `KB_PUBLIC_ORIGIN` (+ aliases) and `trusted_proxies` before `X-Forwarded-*`; fixed `--forwarded-allow-ips=` quote bug in `entrypoint.py`.
   - Added `Vary` + `Access-Control-Allow-Origin: *` + `OPTIONS` on `/.well-known/*` and `/oauth/*`; emitted `Cross-Origin-Opener-Policy: unsafe-none` on `/oauth/authorize*` and `/login?next=/oauth/...`.
   - Enforced `iss` + `aud` in `verify_access_token`; added `scopes_supported` and removed unimplemented `private_key_jwt` from `/.well-known/oauth-authorization-server`; returned exact `.../mcp` `resource` on `/.well-known/oauth-protected-resource/mcp`.
   - Preserved `scope_tier` and `resource` across `refresh_token` and `device_code` via `p6_31_oauth_grant_resource_and_pkce_enforce`; enforced PKCE `S256` for public clients, `pkce_enforce=True`, or when `code_challenge` is sent; returned RFC 6749 `400` (never `422`) on `/oauth/authorize`; ignored benign meta-scopes (`offline_access`, `openid`, `email`, `profile`); inferred surface from scopes when `resource` omitted; returned `WWW-Authenticate: Basic` on `401 invalid_client`; fixed cross-workspace `OAuthClient` lookup in `/oauth/authorize/decision`; evicted `IntrospectionCache` in `0ms` on `/oauth/revoke`.
5. Client Snippets & OpenAPI Sync (`McpConfigSnippetModal.tsx`, `McpConfigSnippetModal.css`, `ConnectOAuthAppModal.tsx`, `McpAccessStudio.tsx`, `kanban/ops/llms_txt.py`, `openapi.json`, `schema.gen.ts`).

## Verification Artifacts
- `docs/qa/KAN-586/unit-test-results.txt`
- `docs/qa/KAN-586/build-check.txt`
- `docs/qa/KAN-586/agy-bearer-e2e.txt`
- `docs/qa/KAN-586/gemini-oauth-e2e.txt`
- `docs/qa/KAN-586/screenshots/` (9 zero-mock Playwright screenshots + `playwright-report.json` with `page_errors_count: 0`, `csp_violations_count: 0`)
- `docs/qa/KAN-586/api-specialist-review.md`
- `docs/qa/KAN-586/ui-specialist-review.md`
- `docs/qa/KAN-586/git-diff.patch`
- `docs/qa/KAN-586/changed-files-manifest.txt`
