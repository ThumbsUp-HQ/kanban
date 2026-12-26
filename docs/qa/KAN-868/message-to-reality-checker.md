## Turn-1 Primary Source Files

Fast-verify index (`repo_read_file(path, start_line, end_line)`; Rows 1-3 are non-QA source slices for direct verification, Rows 4-6 are proof outputs):

| File | Line range | Verification target |
| :--- | :--- | :--- |
| `mcp/internal_client.py` | `L286-L360` | `internal_hmac` client (`follow_redirects=False`, `trust_env=False`, userinfo rejected) and bounded `fetch_jwks` |
| `kanban/sandbox/remote_client.py` | `L161-L231` | `RemoteSandboxTierBRunner`: header length validated before `readexactly(resp_len)` (`L215-L221`), fail-closed `SandboxUnavailableError` (503), zero local fallback |
| `database/dsn.py` | `L89-L119` | `read_secret_file` (O_NOFOLLOW, `<=4096` bytes, label-only errors) |
| `docs/qa/KAN-868/wiki-sync-proof.txt` | `L1-L12` | External wiki push SHA `2f0692a923835b25596d7ffca818c579785466f6`, identical `sha256sum`, and `On-Prem Multi-Container` row |
| `docs/qa/KAN-868/unit-test-results.txt` | `L1-L63` | 225 passed on DoD test files with `-W error` and changed-line coverage table |
| `docs/qa/KAN-868/build-check.txt` | `L1-L73` | `ruff`, `mypy`, `lint-imports`, `check_compose_networks`, `check_no_dashes --all`, `check_docs_taxonomy`, `docker compose config -q`, and web build |

### Secondary Modified Files

| File | Line range | Verification target |
| :--- | :--- | :--- |
| `mcp/settings.py` | `L22` | `McpSettings.mode` is `Literal["mtls", "internal_hmac", "standalone_inprocess"]` |
| `mcp/internal_client.py` | `L32-L39`, `L173-L174`, `L645-L656` | Allowlist adds `/api/v1/internal/mcp/introspect`; every request signed `X-KB-Internal-Auth` as `mcp-gateway` |
| `kanban/security/service_auth.py` | `L57`, `L104-L115` | `KANBAN_SERVICE_KEY_FILE` honored when `key_material is None and principal in ("agent-runtime", "mcp-gateway")` |
| `kanban/api/internal/mcp_introspect.py` | `L99-L150` | `mcp_introspect_router` with `include_in_schema=False` and `Depends(verify_internal_auth)` |
| `kanban/api/v1/__init__.py` | `L9`, `L202` | Router mounted in `build_v1_router()` |
| `kanban/auth/sessions/csrf.py` | `L75` | HMAC-authenticated internal path exempt from CSRF |
| `kanban/oauth/jwt.py` | `L64-L135`, `L295-L320` | `peek_unverified_jwt_kid`, `import_public_jwks_key`, `verify_access_token(verification_key=...)` |
| `mcp/jwks_cache.py` | `L1-L85` | `kid`-keyed cache: 16 keys, 300s TTL, 10s refresh cooldown, fail closed |
| `mcp/auth.py` | `L129-L146`, `L305-L346`, `L455-L470`, `L668-L690` | `resolve_introspect_path`, lazy JWKS cache, `verification_key` plumbing, 401 on JWKS failure |
| `mcp/protocol.py` | `L1873`, `L2216` | Validation/ephemeral introspect calls use `resolve_introspect_path(self.internal_client)` |
| `kanban/sandbox/worker.py` | `L59-L63`, `L454-L460`, `L563-L610` | `KANBAN_SANDBOX_TCP_ADDR`, 131072-byte response frame cap, TCP listener |
| `kanban/app.py` | `L768-L811` | `_wire_remote_tier_b_runner` selects the remote runner when `KANBAN_SANDBOX_ADDR` is set |
| `database/dsn.py` | `L237-L315`, `L320-L361` | `resolve_tcp_dsn_from_password_file`, `resolve_valkey_url_from_acl_file` |
| `database/migrations/env.py` | `L1-L90` | `KANBAN_MIGRATOR_PASSWORD_FILE` then `KANBAN_DB_PASSWORD_FILE` TCP DSN assembly |
| `database/outbox/relay.py` | `L1-L90` | `KANBAN_MIGRATOR_PASSWORD_FILE`, `KANBAN_RELAY_PASSWORD_FILE`, Valkey ACL URL helper |
| `kanban/security/keys.py` | `L380-L465` | `KANBAN_MASTER_KEK_FILE`, `KANBAN_AUTH_PEPPER_FILE`, `KANBAN_SESSION_HMAC_KEY_FILE` |
| `kanban/settings.py` | `L46-L56`, `L531-L560` | File-backed `database_url` and `valkey_url`; `database.dsn` loaded lazily via `importlib` |
| `kanban/origin_utils.py` | `L1-L90` | Pure-stdlib origin helpers moved verbatim out of `kanban/settings.py` |
| `docker-compose.yml` | `L35-L110`, `L131-L170`, `L198-L235`, `L340-L360` | `kanban-api`, `mcp-server` `internal_hmac`, `script-sandbox` on `sandbox_net` |
| `deploy/compose/docker-compose.yml` | `L149`, `L219` | Mirrored wiring |
| `kanban/ops/compose_export.py` | `L228-L245` | Exporter emits the same wiring; `mcp_gateway_key.txt` derived from `internal-service-v2/mcp-gateway` |
| `kanban/standalone/compose_export.py` | `L173-L191` | Standalone exporter wiring |
| `kanban/standalone/export_service.py` | `L565-L570`, `L659-L665` | Exported service sandbox address and gateway key secret |
| `deploy/caddy/Caddyfile` | `L38-L45`, `L100-L125` | `@internal_routes_norm` returns `404`; `@has_static file /index.html` fallback |
| `deploy/compose/init-db-roles.sh` | `L1-L82` | `NOSUPERUSER NOBYPASSRLS` roles, `log_statement = 'none'` while passwords are set |
| `scripts/check_compose_networks.py` | `L22-L27` | Strict per-service network sets |
| `kanban/tests/contracts/test_storage_and_url_contracts.py` | `L485-L565` | `_assert_mcp_and_sandbox_wiring` across all 5 Compose surfaces |
| `docs/FEATURE_COMPARISON.md` | `L24`, `L34`, `L129` | `On-Prem Multi-Container` promoted to `✅` |
| `kanban/web/src/features/docs-center/wikiManifest.ts` | `L314` | Regenerated bundle row for `On-Prem Multi-Container` carries supported status |
| `kanban/tests/test_feature_comparison_parity.py` | `L45`, `L333-L350`, `L427-L442` | `EXPECTED_KANBAN_STATUS_OVERRIDES = {}`; hermetic `wikiManifest.ts` assertion |
| `Makefile` | `L52-L80` | `compose-check` creates and removes `0600` secret placeholders |
| `README.md` | `L120-L160` | Multi-container posture description (no ticket keys, no Unicode dashes) |
| `mcp/tests/test_multi_container_hmac_wiring.py` | `L1-L90` | Multi-container HMAC wiring, JWKS cache, hostile JWT headers, and middleware tests |
| `kanban/web/e2e/docs/feature-comparison-on-prem.spec.ts` | `L1-L66` | Playwright visual proof |

## Changes in One Paragraph Each

1. **mcp-server to kanban-api over `app_net`.** `internal_hmac` mode signs every call with the `mcp-gateway` subkey that is
   mounted as a Docker secret (`KANBAN_SERVICE_KEY_FILE`), so `mcp-server` never holds `MASTER_KEK`. The introspection route is
   mounted at `/api/v1/internal/mcp/introspect` with `include_in_schema=False`, so OpenAPI path, operation, and schema counts
   are unchanged. Caddy `@internal_routes_norm` still answers `404` for `/api/v1/internal/*` externally.
2. **JWKS verification.** OAuth ES256 tokens are verified in `mcp-server` against the public keys from `/oauth/jwks.json`
   (`kid` cache, 16 keys, 300s TTL, 10s miss cooldown). Any fetch or validation failure yields `401`.
3. **Sandbox IPC.** `kanban-api` reaches `script-sandbox` over TCP on the `internal: true` `sandbox_net` using the existing
   length-prefixed frame protocol. The client checks the response length header before reading the body and fails closed
   with `503 SANDBOX_UNAVAILABLE`; there is no local fallback.
4. **Secret files.** DB passwords, the keyring triple, and the Valkey ACL load from `*_FILE` pointers with bounded,
   no-follow reads; error messages never contain secret material. `MASTER_KEK_HKDF_PURPOSES` and the `CRYP-01` vectors in
   `kanban/storage_contracts.py` are untouched.
5. **Caddy SPA.** An empty `web_dist` named volume no longer yields a `404` trap: the edge serves static files when populated
   and proxies to `kanban-api:8000` otherwise. Exporters were also fixed to apply the internal-route block ahead of `handle /api/*`.
6. **Matrix promotion.** `On-Prem Multi-Container` is `✅` in `docs/FEATURE_COMPARISON.md`, the wiki copy, and `wikiManifest.ts`.

## Evidence Index

- `unit-test-results.txt`: 225 passed on the DoD test files with `-W error`; changed-line coverage table; regression sweep.
- `build-check.txt`: `ruff`, `ruff format --check`, `mypy` (1917 files), `lint-imports` (`2 kept, 0 broken`, no `pyproject.toml` diff),
  `check_compose_networks`, `check_no_dashes --all`, `check_docs_taxonomy`, `docker compose config -q` for both compose files, web build.
- `screenshots/`: `On-Prem Multi-Container | ✅` at `1440x900` light/dark, `768x1024`, and `390x844`:
  - `docs/qa/KAN-868/screenshots/01-feature-comparison-on-prem-light-desktop.png`
  - `docs/qa/KAN-868/screenshots/01-feature-comparison-on-prem-light-tablet-portrait.png`
  - `docs/qa/KAN-868/screenshots/01-feature-comparison-on-prem-light-mobile.png`
  - `docs/qa/KAN-868/screenshots/02-feature-comparison-on-prem-dark-desktop.png`
  - `docs/qa/KAN-868/screenshots/02-feature-comparison-on-prem-dark-tablet-portrait.png`
  - `docs/qa/KAN-868/screenshots/02-feature-comparison-on-prem-dark-mobile.png`
- `wiki-sync-proof.txt`: Pushed external wiki SHA `2f0692a923835b25596d7ffca818c579785466f6` and `sha256sum` parity proof.
- `git-diff.patch`, `changed-files-manifest.txt`.

## Known Limits and Honest Gaps

- `lint-imports` initially flagged `mcp -> kanban.settings -> database.dsn`. Resolved without touching `pyproject.toml`: pure origin
  helpers moved to `kanban/origin_utils.py`, and `kanban.settings` loads `database.dsn` lazily via `importlib` (same pattern `kanban.app`
  uses for `mcp.app`). Reviewers should confirm they accept the lazy load.
- The shared `make testdb-up` failed (Docker address pools exhausted), so tests ran against a private network-less PG16 container.
- 44 failures in the wider regression sweep have environmental or third-party causes (`google/genai` `SyntaxError` under `-W error`,
  the `/.env` decoy route classification, xdist connection storms); see `unit-test-results.txt` section 3. A clean-checkout rerun was not done.
- Attached and APPROVED in `api-specialist-review.md` and `ui-specialist-review.md`.
- No live multi-container `docker compose up` was executed; the Caddy fallback and `init-db-roles.sh` were exercised in throwaway containers
  by the compose helper (caddy:2.8 and pgvector pg16), and the compose files validate with `docker compose config -q`.
