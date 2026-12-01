# API, MCP Protocol, OAuth 2.1 & Security Specialist Review - KAN-586

- **Reviewer:** `api-spec-4` (`backend-architect` persona)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan586-47f5077b`
- **Branch / Commit:** `feat/KAN-586-mcp-bearer-oauth2` (`191afba7`, off `c96dba24`)
- **Verdict:** **APPROVED**

## 1. Scope & Disjoint File Ownership Audit
- Verified `git diff --name-only $(git merge-base main HEAD)..HEAD` touches zero `KAN-587`-owned files (`README.md`, `deploy/dockerhub/`, `scripts/ci/`, `.github/workflows/ci.yml`, `.forgejo/workflows/ci.yml`, `docs/CI.md` all untouched).
- `uv run lint-imports`: **Contracts: 2 kept, 0 broken** (`agent -> mcp -> kanban -> database` and `mcp` forbidden from importing `database`).

## 2. Stateless `Mcp-Session-Id`, Routing & Bearer Capability Audit
- **Stateless HMAC Session Recovery (`mcp/protocol.py`, `kanban/storage_contracts.py`):**
  - Registered `"mcp/session-v1"` in `SESSION_HMAC_HKDF_PURPOSES` (`CRYP-03`), updated `kanban/tests/contracts/test_storage_and_url_contracts.py` length assertion and KAT coverage without altering existing KAT vectors.
  - Verified `Mcp-Session-Id` signatures via `hmac.compare_digest`, binding `surface`, `protocol_version`, `token_sha256`, `scope_fingerprint`, and `issued_at`, with TTL refresh (`touch_session`), `session.surface == self.surface` check, and explicit `DELETE` tombstone tracking.
- **Routing & Streamable HTTP (`kanban/app.py`, `mcp/app.py`, `mcp/protocol.py`, `deploy/caddy/Caddyfile`, `compose_export.py`, `export_service.py`, `docker-compose.yml`):**
  - Eliminated `405`/`307` loops on `/mcp`, `/mcp/`, and scoped trailing-slash paths; JSON-RPC notifications (`notifications/initialized`) return `202 Accepted`.
- **Bearer Capability Mask & Tool Catalog (`mcp/auth.py`, `mcp/scoping.py`, `kanban/api/v1/mcp_keys.py`, `auth_mcp_keys.py`, `admin/mcp_keys.py`, `kanban/security/mcp_keys.py`):**
  - Default developer agent key `capability_mask` set to `31` (`VIEW|COMMENT|EDIT|TRANSITION|LINK`), `update_workpad` registered with `"agent:write"` and `Capability.EDIT`, `tools/list` filtered consistently, and workload/multi-workspace OAuth principal resolution fixed.

## 3. Reverse-Proxy Origin, RFC 9728 & OAuth 2.1 Security Audit
- **Origin & Headers (`mcp/auth.py`, `mcp/metadata.py`, `kanban/oauth/server.py`, `kanban/security/headers.py`, `deploy/standalone/entrypoint.py`):**
  - Unified `KB_PUBLIC_ORIGIN` resolution honoring `trusted_proxies` before `X-Forwarded-*`, fixed `entrypoint.py` `--forwarded-allow-ips=`, added `Vary` + CORS (`OPTIONS` + `Access-Control-Allow-Origin: *`) on `/.well-known/*`, and scoped `Cross-Origin-Opener-Policy: unsafe-none` strictly to `/oauth/authorize*` and `/login?next=/oauth/...`.
- **JWT & Metadata (`kanban/oauth/jwt.py`, `kanban/api/v1/oauth.py`, `mcp/auth.py`):**
  - `verify_access_token` enforces `expected_issuer` (`iss`) and `aud`; `/.well-known/oauth-authorization-server` includes `scopes_supported` and omits unimplemented `private_key_jwt`; `/.well-known/oauth-protected-resource/mcp` returns exact `/mcp` `resource` (RFC 9728 Section 3.3).
- **OAuth 2.1 Grant, PKCE & Revocation (`database/models/oauth.py`, `p6_31_oauth_grant_resource_and_pkce_enforce`, `kanban/api/v1/oauth.py`):**
  - Linear migration `p6_31_oauth_grant_resource_and_pkce_enforce` persists `resource` / `scope_tier` on `OAuthGrant` and `pkce_enforce` on `OAuthClient`, preventing `refresh_token` / `device_code` escalation to `"server"` while keeping PKCE `S256` mandatory for public clients and whenever `code_challenge` is sent.
  - `/oauth/authorize` returns RFC 6749 `400` (not `422`), accepts benign meta-scopes (`offline_access`, `openid`, `email`, `profile`), `/oauth/authorize/decision` handles cross-workspace `OAuthClient` lookup, `401 invalid_client` includes `WWW-Authenticate: Basic`, and `/oauth/revoke` evicts `IntrospectionCache` in `0ms`.
- **OpenAPI Sync:** `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` are synchronized (`check:api` clean).

## 4. Independent Verification Results (Executed in Worktree at `191afba7`)
- `uv run ruff check mcp kanban database`: **All checks passed!**
- `uv run ruff format --check mcp kanban database`: **1119 files already formatted**
- `uv run mypy mcp kanban/oauth kanban/security kanban/api/v1/oauth.py kanban/api/v1/mcp_keys.py kanban/app.py kanban/storage_contracts.py`: **Success: no issues found in 160 source files**
- `uv run lint-imports`: **Contracts: 2 kept, 0 broken**
- `uv run kanban-ctl db check-migrations --static-only`: **OK: All 93 migrations valid. Single head: p6_31_oauth_grant_resource_and_pkce_enforce**
- `python3 scripts/check_no_dashes.py --all`: **exit 0**
- `uv run pytest mcp/tests/test_protocol.py mcp/tests/test_metadata.py mcp/tests/test_auth.py mcp/tests/test_kan586_stateless_and_catalog.py kanban/tests/contracts/test_storage_and_url_contracts.py database/tests/test_p1_17_models.py database/tests/test_p1_14_rls_catalog.py database/tests/migrations/test_p6_31_oauth_grant_resource_and_pkce_enforce_migration.py -q`: **55 passed in 4.57s**
- `uv run pytest kanban/tests/oauth/test_kan586_mcp_bearer_oauth2_e2e.py -q`: **2 passed in 1.66s**
