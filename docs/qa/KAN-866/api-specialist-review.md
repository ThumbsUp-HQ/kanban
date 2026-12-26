# API, Database Migration & Backend Architecture Specialist Review - KAN-866

- **Ticket:** `KAN-866` (`[SEC-DECOY-01] Serve Synthetic Fake /.env to Waste Automated Scanners' Time (Default Disabled)`)
- **Reviewed Worktree Commit:** `2b0ed8172464f04b744bce35b3218ad7efae699a`
- **Reviewer:** `backend-architect` (Read-Only Sub-Agent Audit)
- **Scope Audited:**
  - `database/migrations/versions/p6_68_fake_env_decoy_settings.py`
  - `database/migrations/sql/p6_68_fake_env_decoy_settings.up.sql`
  - `database/migrations/sql/p6_68_fake_env_decoy_settings.down.sql`
  - `database/models/system_settings.py`
  - `database/tests/migrations/test_p6_68_fake_env_decoy_settings_migration.py`
  - `kanban/ops/fake_env_decoy.py`
  - `kanban/app.py`
  - `kanban/api/v1/admin/system_settings.py`
  - `kanban/api/v1/admin/diagnostics.py`
  - `kanban/auth/origin_policy.py`
  - `kanban/web_static.py`
  - `kanban/tests/api/test_fake_env_decoy.py` and `kanban/tests/test_web_static.py`
  - `docs/qa/KAN-866/unit-test-results.txt`, `build-check.txt`, `changed-files-manifest.txt`, and `message-to-reality-checker.md`

---

## 1. Linear Alembic Migration (`p6_68`), `kb_auth_owner` RPC Symmetry & ORM Parity

- **Single-Head Linear Chain (`database/migrations/versions/p6_68_fake_env_decoy_settings.py:15-16`):** `revision = "p6_68_fake_env_decoy_settings"` chains linearly onto `down_revision = "p6_67_project_benchmark_fixture_flag"` (`OK: All 135 migrations valid. Single head: p6_68_fake_env_decoy_settings` in `build-check.txt`).
- **Role-Safe Upgrade & 7-Parameter RPC (`database/migrations/sql/p6_68_fake_env_decoy_settings.up.sql:5-170`):** Captures `current_user`, switches via `SET LOCAL ROLE kb_auth_owner`, adds `fake_env_decoy_enabled BOOLEAN NOT NULL DEFAULT FALSE` and `fake_env_decoy_salt VARCHAR(64) NOT NULL DEFAULT ''` to `public.system_settings`, recreates `kb_auth.system_settings_get()` and 7-parameter `kb_auth.system_settings_upsert(...)` (`SECURITY DEFINER`, `SET search_path = pg_catalog, public`, active `SERVER_ADMIN` authorization guard, `OWNER TO kb_auth_owner`, `REVOKE ALL FROM PUBLIC`, explicit `GRANT EXECUTE`), and restores the caller role at completion.
- **Exact Downgrade Symmetry (`database/migrations/sql/p6_68_fake_env_decoy_settings.down.sql:5-159`):** Under `SET LOCAL ROLE kb_auth_owner`, revokes and drops the 7-parameter `kb_auth.system_settings_upsert` and `kb_auth.system_settings_get`, restores the exact 5-parameter `p6_59` RPC definitions and grants, drops `fake_env_decoy_salt` and `fake_env_decoy_enabled`, and restores the prior migration role (proven end-to-end across `upgrade -> downgrade -> upgrade` and non-admin `InsufficientPrivilegeError` assertions in `test_p6_68_fake_env_decoy_settings_migration_lifecycle`).
- **ORM Schema Parity (`database/models/system_settings.py:60-71, 83-88`):** `SystemSettings` declares matching non-nullable `fake_env_decoy_enabled` (`Boolean`, server default `false`) and `fake_env_decoy_salt` (`String(64)`, server default `''`) columns (`test_orm_schema_parity` passed) while omitting `fake_env_decoy_salt` from `__repr__`.

## 2. Hermetic `fake_env_decoy.py` Generator & Secret-Scanner Hygiene

- **Zero Host/Config Coupling (`kanban/ops/fake_env_decoy.py:12-20`):** Imports only Python standard-library `hashlib`, `hmac`, `secrets`, `string`, and `typing.Final`. AST verification in `test_fake_env_decoy_module_is_hermetic` proves zero imports or calls to `os`, `pathlib`, `open`, `kanban.settings` (`get_settings`), or `kanban.security.keys` (`load_key_material`), making real environment or keyring exfiltration structurally impossible.
- **Payload Bounds, Markers & Non-Routable Targets (`kanban/ops/fake_env_decoy.py:25-135`):** Output is deterministic per HMAC-SHA256 salt (falling back to 32-byte CSPRNG bytes when empty), strictly bounded to `<= 4096` UTF-8 bytes (`MAX_FAKE_ENV_BYTES = 4096`), includes `# SYNTHETIC DECOY .env` and `DECOY_HONEYPOT=true`, binds all IPv4 literals strictly to RFC 5737 TEST-NET blocks (`192.0.2.10`, `198.51.100.11`, `198.51.100.20`), and binds all hostnames strictly to RFC 2606 `.invalid` domains (`portal.decoy.invalid`, `storage.decoy.invalid`, `auth.internal.invalid`, `mail.decoy.invalid`).
- **Push-Protection & Scanner Cleanliness (`kanban/ops/fake_env_decoy.py:30-34`):** Provider token prefixes are assembled via runtime string concatenation (`"AK" + "IA"`, `"gh" + "p_"`, `"sk_" + "live_"`, `"sk-" + "proj-"`) and verified via split regex patterns in unit tests without echoing raw synthetic tokens to test output.

## 3. `GET`/`HEAD /.env` Route Ordering, Rate Limiting, Headers & Non-Blocking Lifespan Thread

- **Route Ordering Before SPA Catch-All (`kanban/app.py:952-955`):** `_mount_fake_env_decoy_route(app)` registers `@app.api_route("/.env", methods=["GET", "HEAD"], include_in_schema=False)` immediately ahead of `app.mount("/", PrecompressedSPAStaticApp(...))`, ensuring `POST /.env` returns `405` rather than falling through to SPA routing.
- **Per-IP Rate Limiting First (`kanban/app.py:103-139, 561-583`):** `_FakeEnvSlidingWindowLimiter` (`30` requests per `60.0s` window per IP, bounded to `4096` tracked client buckets) runs prior to decoy-enabled evaluation, returning RFC 7807 `429 RATE_LIMITED` with `Retry-After` and `Cache-Control: no-store`, while logging scrubbed `User-Agent` (`sanitize_log_text(...[:128])`) and `[req=<request_id>]`.
- **Fail-Closed `404` & Hardened `200` (`kanban/app.py:585-609`):** Defaults to `app.state.fake_env_decoy_enabled = False` and `app.state.fake_env_payload = None` (`kanban/app.py:799-800`), returning `404 Not Found` (`text/plain`) whenever disabled or unready. When enabled and populated, `GET` and `HEAD` return `200 OK` (`text/plain; charset=utf-8`) with `Cache-Control: no-store`, `X-Robots-Tag: noindex, nofollow`, `X-Content-Type-Options: nosniff`, accurate `Content-Length`, and an empty `b""` body on `HEAD`.
- **Non-Blocking Daemon Thread in `lifespan` (`kanban/app.py:536-553, 638`):** `_start_fake_env_generator_thread(app)` spawns daemon thread `fake-env-generator` as the final startup action immediately before `yield` without `.join()`, proven non-blocking by `test_lifespan_spawns_nonblocking_fake_env_generator_thread`.

## 4. Admin AAL2 Governance, Salt Secrecy & Dot-Segment Static `404` Hardening

- **Admin AAL2 + Interactive Server Admin Enforcement (`kanban/api/v1/admin/system_settings.py:39-43, 154-205`, `kanban/api/v1/admin/diagnostics.py:393-397`):** Both `/api/v1/admin/system-settings` and `/api/v1/admin/diagnostics` declare router-level `Depends(require_admin_aal2)`, and `PATCH /api/v1/admin/system-settings` additionally enforces `Depends(require_server_admin)` plus `_assert_interactive_server_admin_session` (rejecting `WORKSPACE_ADMIN` and non-interactive MCP/API credentials with `403`).
- **Zero `fake_env_decoy_salt` Exposure:** `fake_env_decoy_salt` is marked `repr=False` on `OriginPolicySnapshot` and `_CachedDbRow` (`kanban/auth/origin_policy.py:67, 83`), minted via `secrets.token_hex(32)` on enable, and omitted from `SystemSettingsResponse`, `OriginPolicyDiagnosticsInfo`, `SYSTEM_SETTINGS_UPDATED` `activity_records` payloads, OpenAPI schemas (`kanban/web/openapi.json` and `schema.gen.ts` synced), and log output (`test_system_settings_fake_env_decoy_toggle_and_salt_secrecy`).
- **Static Dot-Segment `404` Defense (`kanban/web_static.py:94-101, 158-159`):** Both `_is_safe_path` and `_resolve_spa_fallback` reject any URL-unquoted path segment starting with `.`, ensuring probes to `/.git/config`, `/.git/HEAD`, `/%2egit/config`, `/%2egit/HEAD`, and disabled `/.env` return strict `404 Not Found` and never serve SPA `index.html`.
- **Test & Coverage Proof:** `unit-test-results.txt` records 10/10 migration & ORM parity tests, 50/50 backend security/API/static tests (`97%` coverage on `kanban/api/v1/admin/system_settings.py` and `96%` on `kanban/ops/fake_env_decoy.py`), 33/33 Vitest tests, and 1/1 Playwright E2E test, with all static linters, `mypy`, `lint-imports`, and production Vite build passing in `build-check.txt`.

Verdict: APPROVED
