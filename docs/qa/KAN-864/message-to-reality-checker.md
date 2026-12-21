# KAN-864 Verification Packet (`[KB-REALTIME-PIPELINE-RELAY-AND-DIAGNOSTICS]`)

## Exact `repo_read_file(path, start_line, end_line)` Fast-Verify Index

| File | Exact Line Range(s) | Verification Target |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_58_outbox_diagnostics_stats_rpc.up.sql` | `L1-89` | `SECURITY DEFINER` `public.get_outbox_diagnostics_stats(UUID)` (`OWNER TO kanban_migrator`, fail-closed `SERVER_ADMIN` / `WORKSPACE_ADMIN` / `kanban_relay` gates) |
| `database/migrations/sql/p6_58_outbox_diagnostics_stats_rpc.down.sql` | `L1-6` | Clean `REVOKE` + `DROP FUNCTION IF EXISTS` rollback |
| `database/migrations/versions/p6_58_outbox_diagnostics_stats_rpc.py` | `L1-28` | Linear Alembic revision atop `p6_57_restrictive_rls_and_secdef_hardening` |
| `database/outbox/relay.py` | `L35-176, L270-335` | `resolve_relay_database_dsn()` (`kanban_relay` default), `last_error` tracking, `logger.exception` on loop failure, `get_diagnostics_snapshot(workspace_id=...)`, `get_oldest_pending_age_seconds(workspace_id=...)` |
| `database/outbox/pg_broker.py` | `L37-115, L181-219` | `add_termination_listener` + exponential-backoff `_reconnect_listener_loop`, `reconnecting`/`last_error` snapshot fields, task cancellation in `close()` |
| `kanban/app.py` | `L240-325, L450-465` | `_resolve_relay_database_url()`, dedicated `app.state.relay_engine` lifecycle & disposal, `app.state.outbox_relay_error` + `ERROR` logging |
| `kanban/api/v1/admin/diagnostics.py` | `L165-182, L558-590, L940-1035, L1145-1200, L1250-1275` | `oldest_pending_age_seconds` & `last_error` fields, `_maybe_savepoint` preventing `alembic_version` `InsufficientPrivilegeError` transaction abort under `kanban_app`, global `SERVER_ADMIN` vs scoped `WORKSPACE_ADMIN` stats, `realtime_hub_outbox` `unhealthy`/`degraded` health logic |
| `kanban/services/issues.py` | `L2275-2298, L2485-2505` | Emits `ISSUE_MODULES_CHANGED` on `module_ids` update in `PATCH /issues/{key}` |
| `kanban/services/realtime_outbox.py` | `L82-262, L280-329` | `_resolve_sticky_context` (`project_id`/`project_key`), `_resolve_purged_issue_context` (never copies `project_id` into `outbox_events.object_id` or `issue_id` into `project_id`) |
| `deploy/compose/init-db-roles.sh` | `L1-78` | Provision `kanban_relay` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`) via `KANBAN_RELAY_PASSWORD_FILE` |
| `docker-compose.yml` | `L225-270, L318-328` | Wire `outbox-relay` service to `KANBAN_DB_USER=kanban_relay` & `/run/secrets/kanban_relay_password` |
| `deploy/compose/docker-compose.yml` | `L225-270, L318-328` | Mirror `kanban_relay` service & secret configuration in deploy compose stack |
| `deploy/standalone/pg_config.py` | `L14-24, L75-90` | Add `local kanban kanban_relay scram-sha-256` HBA line & `relay_scram` support |
| `deploy/standalone/entrypoint.py` | `L255-325, L448-525, L1270-1325, L1610-1706` | Ephemeral `kanban_relay` provisioning on fresh + existing upgraded standalone DBs, `ensure_relay_pg_hba`, `KANBAN_RELAY_DATABASE_URL` child injection |
| `Makefile` | `L50-70` | Ephemeral `kanban_relay_password.txt` secret placeholder lifecycle in `compose-check` |
| `kanban/web/src/features/admin/AdminDiagnosticsStudio.tsx` | `L90-105, L205-228, L475-496, L700-805` | Truthful `useRealtimeLiveState()` (`Your connection: open \| sse-fallback \| reconnecting \| closed`), `hub_running`, `outbox_relay_running` (`Active` vs `Stopped`/`Unhealthy` + `last_error`), `oldest_pending_age_seconds`, `Server-wide connections` label |
| `kanban/web/src/features/admin/AdminDiagnosticsStudio.css` | `L238-250, L300-316` | Safe `minmax(min(320px, 100%), 1fr)` grid + `.admin-diag-error-text` `overflow-wrap: anywhere` |
| `kanban/web/src/api/realtime.ts` | `L45-56, L780-810, L985-1002` | `column.rebalanced` in `SSE_EVENT_NAMES` & `bindQueryInvalidation`; `subscribe_error` handling + channel eviction on `NOT_FOUND` / `CHANNEL_LIMIT_EXCEEDED` |
| `kanban/tests/realtime/test_outbox_relay_privileges.py` | `L1-654` | Hermetic relay privilege matrix, fail-loud `ERROR` logging, PG listener reconnect on `pg_terminate_backend`, module/`ISSUE_PURGED`/sticky outbox events, DSN precedence |
| `kanban/tests/api/test_admin_diagnostics_realtime.py` | `L1-379` | Cross-workspace `SERVER_ADMIN` vs scoped `WORKSPACE_ADMIN` diagnostics + real `NOSUPERUSER NOBYPASSRLS` `kanban_app` verification |
| `kanban/web/src/features/admin/AdminDiagnosticsStudio.test.tsx` | `L1140-1215` | Live `useRealtimeLiveState()` states, stopped relay `Unhealthy` + `last_error`, `Server-wide connections` assertions |

---

## Executive Summary of Fix

1. **Reproduced & Isolated Least-Privilege Outbox Relay (`kanban_relay`):**
   - Confirmed on hermetic `kanban-pg-test-1` (`docs/qa/KAN-864/relay-repro.txt`) that `OutboxRelay` running as `kanban_app` fails with `InsufficientPrivilegeError: permission denied for function claim_outbox_batch` while direct `SELECT` on `outbox_events` with unset `app.workspace_id` returns `0` under `FORCE ROW LEVEL SECURITY`.
   - Kept `claim_outbox_batch`, `mark_outbox_published`, and `mark_outbox_failed` strictly revoked from `kanban_app` (`p6_40`). Provisioned and wired dedicated least-privilege `kanban_relay` (`NOSUPERUSER NOBYPASSRLS`) across Compose (`deploy/compose/init-db-roles.sh`, `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `Makefile`), Standalone (`deploy/standalone/pg_config.py`, `deploy/standalone/entrypoint.py`, handling both fresh bootstrap and upgrades), `database/outbox/relay.py` (`resolve_relay_database_dsn()`), and `kanban/app.py` (`app.state.relay_engine` with proper lifespan disposal).
2. **Fail-Loud Relay Errors & Truthful Cross-Workspace Telemetry:**
   - Logged relay startup/loop exceptions at `ERROR` via `logger.exception` in both `database/outbox/relay.py` and `kanban/app.py`, tracking `app.state.outbox_relay_error` and `relay.last_error`.
   - Added linear migration `p6_58_outbox_diagnostics_stats_rpc` defining `SECURITY DEFINER` `public.get_outbox_diagnostics_stats(p_workspace_id uuid DEFAULT NULL)` (`OWNER TO kanban_migrator`, execute restricted to `kanban_app, kanban_relay, kanban_migrator`) returning `pending_count`, `dead_letter_count`, and `oldest_pending_age_seconds` globally for `kanban_relay` and `SERVER_ADMIN` while strictly workspace-scoping `WORKSPACE_ADMIN` and failing closed (`42501`) for all other callers.
   - Wrapped optional diagnostic DB queries (`_inspect_alembic_heads`, `get_outbox_diagnostics_stats`, `ai_provider_configs`, `auth_provider_cards`) in `_maybe_savepoint(session)` in `kanban/api/v1/admin/diagnostics.py` so `permission denied for table alembic_version` under least-privilege `kanban_app` never aborts the transaction for subsequent `get_outbox_diagnostics_stats` calls (caught and fixed via zero-mock Playwright).
   - Marked `realtime_hub_outbox` subsystem `unhealthy` / `degraded` whenever `not hub_running or not outbox_relay_running`.
3. **Truthful Realtime Diagnostics UI (`AdminDiagnosticsStudio.tsx` & `.css`):**
   - Replaced hardcoded `WS Open`, `Running`, and `Active` badges with live `useRealtimeLiveState()` (`Your connection: open | sse-fallback | reconnecting | closed`), `diag.realtime.hub_running`, and `diag.realtime.outbox_relay_running` (rendering `Stopped` / `Unhealthy` + wrapped `last_error` + `oldest_pending_age_seconds`), relabeled `Active Connections` to `Server-wide connections`, and kept zero inline `style={{}}` props.
4. **Scoped Secondary Pipeline Gaps:**
   - Emitted `ActivityEventType.ISSUE_MODULES_CHANGED` on `module_ids` diffs in `kanban/services/issues.py`.
   - Fixed `ISSUE_PURGED` in `kanban/services/realtime_outbox.py` (`_resolve_purged_issue_context`) so `project_id` is never written into `outbox_events.object_id`, and added `_resolve_sticky_context` so `sticky.*` events carry `project_id` and `project_key`.
   - Added `column.rebalanced` to `SSE_EVENT_NAMES` & `bindQueryInvalidation`, handled `subscribe_error` frames in `kanban/web/src/api/realtime.ts` (keeping `KAN-865` intact), and added automatic `LISTEN` reconnect with exponential backoff on termination in `database/outbox/pg_broker.py`.

---

## Verification & Coverage Evidence (`docs/qa/KAN-864/`)

- `docs/qa/KAN-864/relay-repro.txt`: Hermetic BEFORE/AFTER reproduction showing `{'app_claim': False, 'relay_claim': True, 'relay_stats': True}`, exact `InsufficientPrivilegeError` under `kanban_app`, `0` visible rows via direct `SELECT`, and successful `kanban_relay` `drain_once()` (`1` -> `0`).
- `docs/qa/KAN-864/unit-test-results.txt`:
  - **Owned Frontend Vitest + Coverage:** `2 test files, 71 passed` (`src/api/realtime.test.ts` 49 passed; `src/features/admin/AdminDiagnosticsStudio.test.tsx` 22 passed); `AdminDiagnosticsStudio.tsx` **100% Stmts / 95.78% Branch / 100% Funcs / 100% Lines**.
  - **CSS Tokens Audit (`cssTokensAudit.test.ts`):** `AdminDiagnosticsStudio.css` passed with 0 undefined tokens; 1 pre-existing failure in unowned `api/RealtimeStatus.css: var(--text-caption)` on base `28a9ae3b` (fixed separately on `main`).
  - **Backend `kanban` & `deploy` Pytest (`-W error`):** `237 passed in 182.64s` (`realtime/`, `test_admin_diagnostics.py`, `test_admin_diagnostics_realtime.py`, `test_sec_rbac_006.py`, `test_realtime_outbox.py`, `test_entrypoint_env.py`, `test_sec_infra_008.py`, `test_standalone_entrypoint.py`, `test_sec_opsio_009.py`, `test_storage_and_url_contracts.py`).
  - **Database Pytest Suite:** `637 passed, 1 warning in 129.92s` (single pre-existing `pytest_socket` UserWarning in `test_pg_harness.py::test_04_negative_security_socket_and_dsn_rejections`), including `test_p6_58_outbox_diagnostics_stats_rpc_migration.py` and `test_sec_dbrls_005.py`.
  - **Combined Python Coverage on Owned Core Modules:** `database/outbox/pg_broker.py` **96%**, `database/outbox/relay.py` **96%**, `deploy/standalone/pg_config.py` **100%**, `kanban/api/v1/admin/diagnostics.py` **97%**, `kanban/services/realtime_outbox.py` **95%**.
- `docs/qa/KAN-864/build-check.txt`:
  - `ruff check .`, `ruff format --check .` (4537 files), `mypy` (1833 source files), `lint-imports` (2 kept, 0 broken), `kanban-ctl db check-migrations --static-only` (125 migrations valid, single head `p6_58_outbox_diagnostics_stats_rpc`), `make compose-check`, `scripts.check_no_dashes --all`, `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web check:api`, scoped `eslint --max-warnings 0` on all owned TS/TSX files, and `pnpm --dir kanban/web build` all exited `0`.
  - Full-repo `pnpm --dir kanban/web lint` documented honestly with the 2 pre-existing errors in unowned files on base commit `28a9ae3b` (`e2e/agent-onboarding-ux.spec.ts:91` and `src/features/auth/LoginPage.test.tsx:1258`, fixed separately on `main`).
- `docs/qa/KAN-864/screenshots/` (8 zero-mock Playwright PNGs against live FastAPI + `kanban/web/dist` + PostgreSQL with `consoleErrorsCount: 0` across every run):
  - `diag-relay-stopped-desktop-light.png` (`1440x900` Light, `Unhealthy` + `claim_outbox_batch` `last_error` + `5` cross-workspace pending + `Server-wide connections: 1` + `open`)
  - `diag-relay-stopped-desktop-dark.png` (`1440x900` Dark, highlight screenshot copied to brain artifact dir)
  - `diag-relay-stopped-mobile-light.png` (`390x844` Light)
  - `diag-relay-stopped-mobile-dark.png` (`390x844` Dark)
  - `diag-healthy-desktop-light.png` (`1440x900` Light, `Active` / `Running` + `0` pending)
  - `diag-healthy-desktop-dark.png` (`1440x900` Dark)
  - `diag-healthy-mobile-light.png` (`390x844` Light)
  - `diag-healthy-mobile-dark.png` (`390x844` Dark)
- `docs/qa/KAN-864/git-diff.patch` and `docs/qa/KAN-864/changed-files-manifest.txt`: Full staged diff and `sha256sum` manifest covering every modified/added file.
