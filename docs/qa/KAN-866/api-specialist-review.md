# API & Backend Architecture Specialist Gate Review - KAN-866

- **Ticket:** KAN-866 (`[SEC-DECOY-01] Serve Synthetic Fake /.env to Waste Automated Scanners' Time (Default Disabled)`)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-866-f28e4873`
- **Branch:** `swarm-b-866-f28e4873`

---

## 1. Migration, Ownership & ORM Parity Audit

### 1.1 Linear Single-Head Migration (`p6_68_fake_env_decoy_settings`)
- **Revision Chain (`database/migrations/versions/p6_68_fake_env_decoy_settings.py:15-28`):**
  - `revision = "p6_68_fake_env_decoy_settings"` chains linearly onto `down_revision = "p6_67_project_benchmark_fixture_flag"`.
  - `uv run kanban-ctl db check-migrations --static-only` confirms all 135 migrations are valid with single head `p6_68_fake_env_decoy_settings`.
- **`kb_auth_owner` Role Isolation (`database/migrations/sql/p6_68_fake_env_decoy_settings.{up,down}.sql`):**
  - `.up.sql` saves `current_user` via `set_config('app._p6_68_prev_role', current_user, true)` and executes `SET LOCAL ROLE kb_auth_owner;` prior to modifying `public.system_settings` and `kb_auth.system_settings_{get,upsert}`.
  - Adds `fake_env_decoy_enabled BOOLEAN NOT NULL DEFAULT FALSE` and `fake_env_decoy_salt VARCHAR(64) NOT NULL DEFAULT ''`, drops/recreates `kb_auth.system_settings_get()` and `kb_auth.system_settings_upsert(...)` with `OWNER TO kb_auth_owner`, `REVOKE ALL FROM PUBLIC`, and `GRANT EXECUTE` matching `p6_59`, then restores the prior migration role (zero `BEGIN`/`COMMIT` statements).
  - `.down.sql` executes the exact reverse, restoring the 5-parameter `p6_59` RPCs before dropping `fake_env_decoy_salt` and `fake_env_decoy_enabled`.
  - `database/tests/migrations/test_p6_68_fake_env_decoy_settings_migration.py` verifies live `upgrade -> downgrade -> upgrade`, `kb_auth_owner` ownership, non-admin `InsufficientPrivilegeError`, and admin persistence.

### 1.2 ORM & Admin API Security Boundaries
- `database/models/system_settings.py:55-66` adds `fake_env_decoy_enabled` and `fake_env_decoy_salt` (`nullable=False`), passing `database/tests/test_p1_17_models.py::test_orm_schema_parity`.
- `kanban/auth/origin_policy.py:67-68` extends `OriginPolicySnapshot` and `_CachedDbRow` with `fake_env_decoy_salt` marked `field(default="", repr=False)`.
- `kanban/api/v1/admin/system_settings.py:72-90,238-341`:
  - `SystemSettingsResponse` and `SystemSettingsUpdate` expose `fake_env_decoy_enabled` (`bool = False`) and never expose `fake_env_decoy_salt`.
  - Router dependencies enforce `Depends(require_admin_aal2)` and `Depends(require_server_admin)`, plus `_assert_interactive_server_admin_session` rejects MCP/OAuth/headless tokens with 403.
  - Enabling the toggle mints a 32-byte CSPRNG hex salt (`secrets.token_hex(32)`), updates DB via `kb_auth.system_settings_upsert`, refreshes `app.state.fake_env_decoy_enabled` and `app.state.fake_env_payload` (or clears them when disabled), and logs `record_activity` without ever recording the salt.

---

## 2. Hermetic Decoy Generator, Lifespan & Static Hardening

- **Hermetic Generator (`kanban/ops/fake_env_decoy.py:1-135`):**
  - Zero `os`, `pathlib`, `open()`, `get_settings()`, or `load_key_material()` imports or calls (verified via AST test).
  - Deterministically derives synthetic values via HMAC-SHA256 (with `secrets.token_bytes(32)` fallback), stays strictly `<= 4096` bytes, includes `# SYNTHETIC DECOY .env` and `DECOY_HONEYPOT=true`, pins all IPs to RFC 5737 (`192.0.2.0/24`, `198.51.100.0/24`) and all domains to `.invalid` (RFC 2606), and uses concatenated prefixes so source code never trips secret scanners.
- **Non-Blocking Lifespan & `/.env` Route (`kanban/app.py:456-565,717-719,920-921`):**
  - `create_app` initializes `app.state.fake_env_payload = None` and `app.state.fake_env_decoy_enabled = False`.
  - `lifespan` spawns daemon thread `fake-env-generator` immediately before `yield` without joining.
  - `@app.api_route("/.env", methods=["GET", "HEAD"], include_in_schema=False)` is registered ahead of `app.mount("/", PrecompressedSPAStaticApp(...))`, enforces per-IP sliding-window rate limiting first (`429` + `Retry-After`), emits scrubbed warning logs with `[req=<request_id>]`, returns strict `404` when disabled or unready, and serves `200` (`text/plain; charset=utf-8`, `Content-Length`, `Cache-Control: no-store`, `X-Robots-Tag: noindex, nofollow`, `X-Content-Type-Options: nosniff`; empty body on `HEAD`) when enabled and ready.
- **Dot-Segment Rejection (`kanban/web_static.py:89-96,144`):**
  - Rejects dot-prefixed path segments after percent-decoding in `_is_safe_path` and `_resolve_spa_fallback` so `/.git/config`, `/.git/HEAD`, `/%2egit/config`, and `/.env` return strict `404 Not Found` instead of SPA `index.html`.

Verdict: APPROVED
