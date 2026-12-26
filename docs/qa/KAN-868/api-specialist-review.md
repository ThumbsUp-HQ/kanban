# API, Security & Infrastructure Specialist Gate Review: KAN-868

> **Round 2 Remediation Status (Pending Fresh Specialist Audit):** Round 1 Clean-Room Reality Checker remediations have been implemented on branch `swarm-b-868-fix-0c4512e0` (based on `main@9e692b67`): bounded `O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK` secret reads + query-string HMAC signing + strict client cert principal matching (`kanban/security/service_auth.py`), real `RespValkeyStreamClient` wiring into `database/outbox/relay.py:main()`, Compose `valkey_acl` + `depends_on: valkey`, exporter `*_FILE` / 32-byte KEK / `KB_PUBLIC_ORIGIN` / `sandbox` profile parity (`kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, `kanban/standalone/export_service.py`), and fail-closed `KeyMaterialError`/`SecretFileError` startup + reachable Tier B sandbox probing (`kanban/app.py`). A fresh native `backend-architect` / `security-engineer` specialist audit is pending on this final committed Round 2 branch SHA prior to merge.

- **Ticket:** `KAN-868` (`[KB-COMPOSE-MULTICONTAINER-COMPLETE] Wire 5-Network On-Prem Multi-Container Stack (mcp-server internal_hmac/JWKS, RemoteSandboxTierBRunner, *_FILE Secret DSNs & Caddy SPA) and Promote Matrix Row to ✅`)
- **Prior Reviewed Commit:** `3a10e6577e5e2f3b6b7118876218487b3892496d` (remediated from `961d6fdbe9217a76dda6648d8b3872cdab5639e4`)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-868-5eb7afcb`
- **Reviewer:** `backend-architect` (Native Custom Subagent)

---

## 1. Executive Summary

All findings from the initial architectural review (`961d6fdbe9217a76dda6648d8b3872cdab5639e4`) have been resolved cleanly in `3a10e6577e5e2f3b6b7118876218487b3892496d`:

1. **`kanban/web/src/features/docs-center/wikiManifest.ts` (`L314`) Committed & Indexed:** Verified committed in `3a10e6577e5e2f3b6b7118876218487b3892496d` and present in `docs/qa/KAN-868/git-diff.patch` (`L4482`), `docs/qa/KAN-868/message-to-reality-checker.md` (`L38`), and `docs/qa/KAN-868/changed-files-manifest.txt` (`L38`).
2. **Hermetic `Makefile` `compose-check` (`Makefile:52-80`):** Extended temporary `0600` secret creation and `cleanup()` teardown to include `auth_pepper.txt`, `session_hmac_key.txt`, and `mcp_gateway_key.txt` matching all 10 file-backed secrets in `docker-compose.yml`.
3. **Hermetic `wikiManifest.ts` Row Guard (`kanban/tests/test_feature_comparison_parity.py:427-442`):** `test_wiki_manifest_synchronization` directly asserts the promoted `On-Prem Multi-Container` supported status inside `wikiManifest.ts` even when run without an external wiki checkout.

The implementation meets all zero-trust security, cryptographic domain-separation, sandbox isolation, module-layering, and deployment parity invariants.

---

## 2. Detailed Verification Against Security & Architecture Contracts

### 2.1 Stateless `mcp-server` `internal_hmac` Transport & Zero-`MASTER_KEK` JWKS Verification (PASS)
- **`mcp/settings.py:22` & `mcp/internal_client.py:32-39, 173-174, 279-370, 397, 648-656`:**
  - `McpSettings.mode` supports `Literal["mtls", "internal_hmac", "standalone_inprocess"] = "mtls"`.
  - `_build_internal_hmac_client` permits `http://` or `https://` over internal `app_net`, forbids embedded credentials (`username`/`password`), disables redirects (`follow_redirects=False`) and ambient proxy env (`trust_env=False`), skips CSRF token fetches on `_is_internal_service_path`, and signs every upstream request with `X-KB-Internal-Auth` as `principal="mcp-gateway"`.
  - `fetch_jwks()` streams `/oauth/jwks.json` with `follow_redirects=False` and enforces `MAX_JWKS_RESPONSE_BYTES = 65_536`.
- **`kanban/security/service_auth.py:57, 104-115`:**
  - `_SERVICE_KEY_FILE_PRINCIPALS` restricts `KANBAN_SERVICE_KEY_FILE` loading strictly to `{"agent-runtime", "mcp-gateway"}` when `key_material is None`. `kanban-api` always derives `internal-service-v2/<principal>` subkeys from `MASTER_KEK`, preventing cross-principal key replay (`tests/deploy/test_sec_infra_009.py:136-138`).
  - `kanban/storage_contracts.py` frozen `MASTER_KEK_HKDF_PURPOSES` and `CRYP-01` KAT vectors remain unmodified.
- **`kanban/api/internal/mcp_introspect.py:119-145`, `kanban/api/v1/__init__.py:9, 202`, `kanban/auth/sessions/csrf.py:75`:**
  - `mcp_introspect_router` mounts `POST /api/v1/internal/mcp/introspect` with `include_in_schema=False` on both router and route (preserving frozen OpenAPI counts: `332` paths, `439` operations, `469` schemas) and `Depends(verify_internal_auth)`.
  - Exempted in `CSRF_EXEMPT_PATHS` and blocked externally with `404` at Caddy via `@internal_routes` and `@internal_routes_norm`.
- **`kanban/oauth/jwt.py:29-34, 64-135, 295-325`, `mcp/jwks_cache.py:1-114`, `mcp/auth.py:132-146, 307-346, 452-465, 668-712`, `mcp/protocol.py:1873, 2216`:**
  - `peek_unverified_jwt_kid` enforces the `8,192`-byte token cap, 3-segment JWT layout, `alg == "ES256"`, printable `kid` (`1..128` chars), and rejects untrusted key-source headers (`jku`, `x5u`, `x5c`, `jwk`).
  - `import_public_jwks_key` accepts only public `EC` `P-256` `ES256` `sig` keys and rejects any entry carrying private parameter `"d"`.
  - `JwksKeyCache` bounds storage to `MAX_CACHED_KEYS = 16` (`JWKS_TTL_S = 300.0`) under `asyncio.Lock()` with `REFRESH_COOLDOWN_S = 10.0` on unknown `kid` misses, failing closed (`401`) on any fetch or key validation error without ever loading `MASTER_KEK`.

### 2.2 `SandboxWorker` TCP Listener & `RemoteSandboxTierBRunner` (PASS)
- **`kanban/sandbox/worker.py:59-63, 89, 105-116, 454-465, 570-614, 734-743, 796-806`:**
  - `KANBAN_SANDBOX_TCP_ADDR` is allowlisted in `WORKER_ENV_ALLOWLIST` and validated via `parse_tcp_addr`.
  - `_write_response` enforces `MAX_RESPONSE_FRAME_BYTES = 131_072`, `_handle_connection` enforces `MAX_REQUEST_PAYLOAD_BYTES = 262_144` and `zeroize_buffer(frame_buf)`, and `serve()` cleans up the Unix socket if TCP bind fails.
- **`kanban/sandbox/remote_client.py:1-301` & `kanban/app.py:768-811`:**
  - `RemoteSandboxTierBRunner` checks `0 < resp_len <= 131_072` prior to `reader.readexactly(resp_len)`, never serializes `policy`/`token`/`app` over the wire, bounds decoded stdout to `MAX_STDOUT_BYTES = 65_536`, never echoes worker internal details on `503`, and fails closed with `SandboxUnavailableError` (`503 SANDBOX_UNAVAILABLE`) with zero local execution fallback.

### 2.3 `*_FILE` Secret Loaders, Import Layering & 5-Network Compose Topologies (PASS)
- **`database/dsn.py`, `database/migrations/env.py`, `database/outbox/relay.py`, `kanban/security/keys.py`, `kanban/settings.py`, `kanban/origin_utils.py`:**
  - `read_secret_file` and `_read_secret_key_file` open files with `O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK`, enforce `stat.S_ISREG`, `<= 4096` bytes, and `0o133` permission masks on key files, suppress cause chains (`from None`) so secret fragments never leak into tracebacks, and mark `Settings.database_url` and `Settings.valkey_url` `repr=False`.
  - Moving pure-stdlib origin validators to `kanban/origin_utils.py` and loading `database.dsn` lazily in `kanban/settings.py` preserves `uv run lint-imports` (`2 kept, 0 broken`) with zero `pyproject.toml` modifications.
- **`deploy/compose/init-db-roles.sh`, `deploy/caddy/Caddyfile`, & All 5 Compose Manifests/Exporters:**
  - `init-db-roles.sh` enforces `SET log_statement = 'none'`, `SET password_encryption = 'scram-sha-256'`, and `NOSUPERUSER NOBYPASSRLS` on `kanban_app` and `kanban_relay`.
  - All 5 Compose manifests (`docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, `kanban/standalone/export_service.py`) keep `mcp-server` strictly on `app_net` with `mcp_gateway_key` (never `data_net`, never `MASTER_KEK`), keep `script-sandbox`/`sandbox` (`10001:10001`) strictly on `sandbox_net` with private `/run/kanban/sandbox` tmpfs (never sharing `STOR-07` `/run/kanban` wholesale), and connect `kanban-api`/`kanban` to `sandbox_net`.
  - All 3 Caddyfile templates (`deploy/caddy/Caddyfile`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`) reject `@internal_routes_norm` with `404` before `/api/*` and fall back cleanly to `reverse_proxy kanban-api:8000` when `/srv/www/index.html` is absent.

### 2.4 Matrix Promotion, Documentation Parity & Test Coverage (PASS)
- `On-Prem Multi-Container` is promoted to `✅` in `docs/FEATURE_COMPARISON.md`, `thumbs-up-kanban.wiki/Feature-Comparison.md`, and `kanban/web/src/features/docs-center/wikiManifest.ts`, with matching updates in `README.md` and `kanban/tests/test_feature_comparison_parity.py`.
- `225 passed` across all 13 DoD test suites under `-W error` with `97%-100%` changed-line coverage and green static/build gates (`ruff`, `mypy`, `lint-imports`, `check_compose_networks`, `check_no_dashes`, `check_docs_taxonomy`, `make compose-check`, and `pnpm --dir kanban/web run build`).

Verdict: APPROVED
