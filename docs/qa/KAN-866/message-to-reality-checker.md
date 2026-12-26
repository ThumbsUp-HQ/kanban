# Message to Reality-Checker: KAN-866

## Scope Classification
- **Ticket:** KAN-866 (`[SEC-DECOY-01] Serve Synthetic Fake /.env to Waste Automated Scanners' Time (Default Disabled)`).
- **Scope:** Full-stack (Alembic migration `p6_68_fake_env_decoy_settings`, SQLAlchemy `SystemSettings` model, hermetic decoy generator `kanban/ops/fake_env_decoy.py`, `kanban/auth/origin_policy.py`, `/api/v1/admin/system-settings` + `/api/v1/admin/diagnostics`, non-blocking `lifespan` thread and `/.env` route in `kanban/app.py`, dot-segment 404 hardening in `kanban/web_static.py`, OpenAPI/TS schema sync, `AdminDiagnosticsStudio` Security & Hardening UI + CSS, `kanban/AGENTS.md`, and backend/migration/Vitest/Playwright tests).

## Turn-1 Primary Source Files

| File | Scope / Line Ranges | Purpose |
| :--- | :--- | :--- |
| `database/migrations/versions/p6_68_fake_env_decoy_settings.py` | `L1-L28` | Alembic migration chained linearly onto `p6_67_project_benchmark_fixture_flag`. |
| `database/migrations/sql/p6_68_fake_env_decoy_settings.up.sql` | `L1-L170` | Add `fake_env_decoy_enabled` + `fake_env_decoy_salt` and update `kb_auth.system_settings_{get,upsert}` under `kb_auth_owner`. |
| `database/migrations/sql/p6_68_fake_env_decoy_settings.down.sql` | `L1-L159` | Restore 5-param `p6_59` RPCs and drop columns cleanly under `kb_auth_owner`. |
| `database/models/system_settings.py` | `L1-L88` | Expose `fake_env_decoy_enabled` and `fake_env_decoy_salt` on `SystemSettings` ORM model. |
| `database/tests/migrations/test_p6_68_fake_env_decoy_settings_migration.py` | `L1-L150` | Migration lifecycle (`upgrade -> downgrade -> upgrade`), ownership, and RBAC test. |
| `kanban/ops/fake_env_decoy.py` | `L1-L135` | Hermetic HMAC-SHA256 decoy generator (<= 4096 bytes, RFC 5737 IPs, `.invalid` hosts, zero `os`/fs/settings/keyring). |
| `kanban/auth/origin_policy.py` | `L1-L1011` | Hydrate `fake_env_decoy_enabled` and `repr=False` `fake_env_decoy_salt` in `OriginPolicySnapshot` / cache. |
| `kanban/api/v1/admin/system_settings.py` | `L1-L342` | Expose `fake_env_decoy_enabled` (never salt), mint 64-hex CSPRNG salt on enable, refresh `app.state`. |
| `kanban/api/v1/admin/diagnostics.py` | `L1-L1640` | Expose `fake_env_decoy_enabled` on `OriginPolicyDiagnosticsInfo` (never salt). |
| `kanban/web_static.py` | `L1-L563` | Reject dot-prefixed segments in `_is_safe_path` and `_resolve_spa_fallback` (`/.git/config`, `/%2egit/config` -> 404). |
| `kanban/app.py` | `L1-L973` | Init `app.state` defaults, spawn `fake-env-generator` daemon thread at end of `lifespan`, mount `/.env` before SPA. |
| `kanban/AGENTS.md` | `L1-L90` | Document `/.env` decoy endpoint and dot-segment static 404 protection (zero Unicode dashes). |
| `kanban/tests/api/test_fake_env_decoy.py` | `L1-L393` | Hermetic AST, RFC 5737 / `.invalid`, rate-limit, lifespan non-blocking, and AAL2 Admin API tests. |
| `kanban/tests/test_web_static.py` | `L1-L412` | Verify `/.git/config`, `/.git/HEAD`, `/%2egit/config`, `/%2egit/HEAD`, and `/.env` return 404. |
| `kanban/web/openapi.json` | `L1-L60020` | Synced OpenAPI spec for `fake_env_decoy_enabled`. |
| `kanban/web/src/api/schema.gen.ts` | `L1-L38584` | Regenerated TypeScript API schema types. |
| `kanban/web/src/features/admin/OriginSecurityPolicyPanel.tsx` | `L1-L540` | Add optional `fake_env_decoy_enabled` field on `OriginPolicySnapshotPayload`. |
| `kanban/web/src/features/admin/AdminDiagnosticsStudio.tsx` | `L1-L1185` | Rename `tab-security` to `Security & Hardening` and add `Scanner & Probe Defenses` toggle section. |
| `kanban/web/src/features/admin/AdminDiagnosticsStudio.css` | `L1-L679` | Accessible `>=44x44px` hit target, `:focus-visible` ring, and status alert styles. |
| `kanban/web/src/features/admin/AdminDiagnosticsStudio.test.tsx` | `L1-L1551` | Vitest tests for toggle, PATCH saving, AAL2 step-up cancellation, error handling, and readonly mode. |
| `kanban/web/e2e/kan866-fake-env-decoy.spec.ts` | `L1-L392` | Playwright E2E and screenshot proofs across `1440x900`, `390x844`, reload persistence, and `Tab` focus. |

## Definition of Done to Forensic Proof Mapping

1. **Migration (`p6_68_fake_env_decoy_settings`), `kb_auth_owner` RPCs & Admin API**
   - `database/migrations/sql/p6_68_fake_env_decoy_settings.{up,down}.sql` switches role to `kb_auth_owner` (`set_config` + `SET LOCAL ROLE kb_auth_owner`), adds `fake_env_decoy_enabled` (`BOOLEAN NOT NULL DEFAULT FALSE`) and `fake_env_decoy_salt` (`VARCHAR(64) NOT NULL DEFAULT ''`), updates `kb_auth.system_settings_{get,upsert}` with exact ownership/permissions, and reverts cleanly to `p6_67_project_benchmark_fixture_flag` (verified by `kanban-ctl db check-migrations --static-only` and `database/tests/migrations/test_p6_68_fake_env_decoy_settings_migration.py`).
   - `kanban/api/v1/admin/system_settings.py` exposes `fake_env_decoy_enabled` under `Depends(require_admin_aal2)` + `Depends(require_server_admin)` + `_assert_interactive_server_admin_session`, mints a 64-hex CSPRNG salt via `secrets.token_hex(32)` on enable, updates `app.state`, and never returns or logs `fake_env_decoy_salt` (verified by `test_system_settings_fake_env_decoy_toggle_and_salt_secrecy`).

2. **Hermetic Generator, Non-Blocking Lifespan Thread, `/.env` Route & `/.git/config` 404**
   - `kanban/ops/fake_env_decoy.py` passes AST hermeticity (`zero os/pathlib/open/get_settings/load_key_material`), caps payload at `<= 4096` bytes, includes `# SYNTHETIC DECOY .env` and `DECOY_HONEYPOT=true`, and uses only RFC 5737 TEST-NET (`192.0.2.0/24`, `198.51.100.0/24`) and `.invalid` hostnames.
   - `kanban/app.py` initializes `app.state.fake_env_payload = None` and `app.state.fake_env_decoy_enabled = False`, spawns `fake-env-generator` daemon thread without joining right before `yield` in `lifespan`, and mounts `GET/HEAD /.env` before static SPA with IP sliding-window rate limiting first (`429` + `Retry-After`), scrubbed `[req=<request_id>]` warning logs, `404` when disabled or unready, and hardened `200` headers when enabled and ready.
   - `kanban/web_static.py` rejects dot-prefixed segments (`/.git/config`, `/.git/HEAD`, `/%2egit/config`, `/.env` return strict `404 Not Found`).

3. **Admin Studio Security & Hardening UI + Visual Proofs**
   - `AdminDiagnosticsStudio.tsx` & `.css` render `Scanner & Probe Defenses` inside `panel-security` (`tab-security` -> `Security & Hardening`) with `#fake-env-decoy-toggle`, `aria-describedby="fake-env-decoy-help"`, `>=44x44px` hit target, `:focus-visible` ring, saving indicator, `isAal2StepUpCancelled` handling, and zero inline styles.
   - Playwright screenshots in `docs/qa/KAN-866/screenshots/`:
     - `fake-env-decoy-default-1440x900.png`
     - `fake-env-decoy-default-390x844.png`
     - `fake-env-decoy-enabled-persisted-1440x900.png`
     - `fake-env-decoy-focus-ring-1440x900.png`

4. **Verification Evidence**
   - `docs/qa/KAN-866/unit-test-results.txt`: 10/10 migration & ORM parity tests, 50/50 backend security/API/static tests (`96%` coverage on `kanban/ops/fake_env_decoy.py`, `97%` on `kanban/api/v1/admin/system_settings.py`), 33/33 Vitest tests, and 1/1 Playwright E2E test.
   - `docs/qa/KAN-866/build-check.txt`: `check-migrations --static-only`, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `pnpm typecheck`, `pnpm lint`, and `pnpm build` all passed with exit code 0.
   - `docs/qa/KAN-866/git-diff.patch` and `docs/qa/KAN-866/changed-files-manifest.txt`: verified via `uv run kanban-ctl verify-qa-packets --tickets KAN-866 --refresh-manifests` and `python3 scripts/ci/secret_scan_gate.py --staged`.
