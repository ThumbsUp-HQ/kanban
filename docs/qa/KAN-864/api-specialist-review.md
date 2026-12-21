# API & Backend Specialist Review - KAN-864

- **Ticket:** `KAN-864` (`[KB-REALTIME-PIPELINE-RELAY-AND-DIAGNOSTICS] Fix Silent Outbox Relay Failure, Make Diagnostics Realtime Panel Truthful (Hardcoded Running/Active Badges, RLS-Zeroed Pending Counts)`)
- **Specialist Role:** `backend-architect`
- **Reviewed Commit:** `a4888dc5ae41687c87e15014061b4709a7e24875`
- **Reviewed Repository:** `/home/adamoutler/kanban`
- **Reviewed Files & Verification Artifacts:**
  - `database/migrations/sql/p6_58_outbox_diagnostics_stats_rpc.up.sql` & `.down.sql`
  - `database/migrations/versions/p6_58_outbox_diagnostics_stats_rpc.py`
  - `database/outbox/broker.py`, `database/outbox/pg_broker.py`, `database/outbox/relay.py`
  - `deploy/standalone/pg_config.py`, `deploy/standalone/entrypoint.py`
  - `deploy/compose/init-db-roles.sh`, `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/standalone/compose_export.py`
  - `kanban/app.py`, `kanban/api/v1/admin/diagnostics.py`, `kanban/services/realtime_outbox.py`, `kanban/services/issues.py`, `kanban/services/stickies.py`
  - `kanban/tests/realtime/test_outbox_relay_privileges.py`, `kanban/tests/api/test_admin_diagnostics_realtime.py`, `kanban/tests/standalone/test_entrypoint_env.py`
  - `docs/qa/KAN-864/relay-repro.txt`, `docs/qa/KAN-864/unit-test-results.txt`, `docs/qa/KAN-864/build-check.txt`, `docs/qa/KAN-864/message-to-reality-checker.md`

---

## 1. Least-Privilege `kanban_relay` Isolation & Topology Parity

1. **Hermetic Privilege Reproduction & `p6_40` Preservation (`docs/qa/KAN-864/relay-repro.txt`, `test_outbox_relay_privileges.py`):**
   - Verified against hermetic `kanban-pg-test-1` that running `OutboxRelay` as `kanban_app` fails with `InsufficientPrivilegeError: permission denied for function claim_outbox_batch`, while unbound `SELECT count(*) FROM outbox_events` returns `0` under `FORCE ROW LEVEL SECURITY`.
   - `EXECUTE` on `claim_outbox_batch`, `mark_outbox_published`, and `mark_outbox_failed` remains strictly revoked from `kanban_app` (`p6_40` invariant preserved).
2. **Standalone & Multi-Container Provisioning (`entrypoint.py`, `pg_config.py`, `init-db-roles.sh`, `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/standalone/compose_export.py`):**
   - `kanban_relay` is provisioned strictly with `NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`.
   - `STOR-06` `keyring.json` (`EXPECTED_DB_ROLES = {"kanban_app", "kanban_migrator"}`) is untouched; standalone boots mint an ephemeral 256-bit per-boot CSPRNG password for `kanban_relay`, configure SCRAM-SHA-256 on both fresh and warm-boot upgrades, and preserve existing `pg_hba.conf` lines including tail `reject` rules in `ensure_relay_pg_hba()`.
   - Multi-container Compose files, `init-db-roles.sh`, `kanban/standalone/compose_export.py`, and `resolve_relay_database_dsn()` in `database/outbox/relay.py` wire `outbox-relay` to `kanban_relay` credentials cleanly.
   - In-process relay startup in `kanban/app.py` allocates a dedicated `app.state.relay_engine` when dedicated relay credentials are present and disposes it during lifespan shutdown.

---

## 2. Hardened `SECURITY DEFINER` Outbox Telemetry & Fail-Loud Diagnostics

1. **`p6_58_outbox_diagnostics_stats_rpc` Migration & RLS Containment:**
   - Linear single-head Alembic migration (`125` migrations valid, single head `p6_58_outbox_diagnostics_stats_rpc`) with paired `.down.sql` and up->down->up lifecycle test (`test_p6_58_outbox_diagnostics_stats_rpc_migration.py`).
   - `public.get_outbox_diagnostics_stats(p_workspace_id UUID DEFAULT NULL)` enforces `SECURITY DEFINER SET search_path = pg_catalog, public`, `OWNER TO kanban_migrator`, `REVOKE ALL FROM PUBLIC, app_rls_reader`, and `GRANT EXECUTE TO kanban_app, kanban_relay, kanban_migrator`.
   - Internal authorization guard restricts `p_workspace_id IS NULL` (global counts) strictly to service roles (`kanban_relay`, `kanban_migrator`) and `SERVER_ADMIN`, scopes `WORKSPACE_ADMIN` strictly to `p_workspace_id = public.app_current_workspace_id()`, and raises `42501 INSUFFICIENT_PRIVILEGE` for unauthorized callers.
2. **Fail-Loud `ERROR` Logging, Credential Redaction & Truthful Health Verdicts (`broker.py`, `relay.py`, `pg_broker.py`, `app.py`, `diagnostics.py`):**
   - `OutboxRelay` and `kanban/app.py` log relay worker/startup failures at `ERROR` (`logger.exception`) rather than `DEBUG` and record `last_error`.
   - `sanitize_relay_error()` (`database/outbox/broker.py:34-40`) redacts embedded DSN userinfo (`://***@`) and keyword passwords (`password=***`) and bounds error strings to `<= 512` characters; `diagnostics.py` masks `last_error` to `"Outbox relay unavailable (contact Server Admin)"` for `WORKSPACE_ADMIN` callers while returning sanitized details to `SERVER_ADMIN`.
   - Optional diagnostics queries use `_maybe_savepoint(session)` so `alembic_version` permission checks under `kanban_app` never abort the transaction before `get_outbox_diagnostics_stats` executes.
   - External Compose relay mode (`KANBAN_RUN_IN_PROCESS_RELAY=false`) derives liveness truthfully from `broker_publisher_connected` and queue age (`oldest_pending_age_seconds is None or oldest_pending_age_seconds < 15.0`).
   - `realtime_hub_outbox` subsystem status evaluates to `"unhealthy"` whenever `not hub_running or not outbox_relay_running or last_error is not None`, `"degraded"` when running with `outbox_dead_letter_count > 0` or `oldest_pending_age_seconds >= 15.0`, and `"healthy"` otherwise.

---

## 3. Secondary Realtime Pipeline & Broker Reconnect Fixes

1. **`PgNotifyBroker` Automatic `LISTEN` Reconnect (`database/outbox/pg_broker.py:42-120, 188-225`):**
   - Registers a termination listener on the `asyncpg` `LISTEN` connection, schedules an exponential-backoff reconnect loop (verified against `pg_terminate_backend`), exposes `reconnecting` and sanitized `last_error`, and cancels any active reconnect task on `close()`.
2. **Scoped Secondary Emission & Client Delivery Fixes (`issues.py`, `stickies.py`, `realtime_outbox.py`, `realtime.ts`):**
   - `PATCH /api/v1/issues/{key}` emits `ActivityEventType.ISSUE_MODULES_CHANGED` when `module_ids` change (`kanban/services/issues.py:2275-2298, 2485-2505`).
   - `ISSUE_PURGED` resolves `project_id` and `outbox_object_id` safely without copying `project_id` into `outbox_events.object_id` or an unverified `issue_id` into `outbox_events.project_id` (`kanban/services/realtime_outbox.py:194-262`).
   - All sticky `record_activity` calls in `kanban/services/stickies.py` include `"project_id"`, and `_resolve_sticky_context` populates `project_id` and `project_key` on `sticky.*` outbox events.
   - `column.rebalanced` is registered in `SSE_EVENT_NAMES` and `bindQueryInvalidation`, and `subscribe_error` frames surface client diagnostics and evict invalid `NOT_FOUND` / `CHANNEL_LIMIT_EXCEEDED` channels (`kanban/web/src/api/realtime.ts`).

---

## 4. Test Coverage, Static Analysis & Verification Proof

- **Static & Migration Gates (`docs/qa/KAN-864/build-check.txt`):**
  - `make check` (`ruff check .`, `ruff format --check .` across 4552 files, `mypy` across 1931 source files, `lint-imports` 2 kept / 0 broken, `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, `check-migrations --static-only` 125 migrations valid), `make compose-check`, `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web check:api`, `pnpm --dir kanban/web lint` (`--max-warnings 0`), and `pnpm --dir kanban/web build` all exit `0` with zero errors and zero warnings.
- **Automated Test & Coverage Suites (`docs/qa/KAN-864/unit-test-results.txt`):**
  - Frontend Vitest: `3 test files, 79 passed` (`AdminDiagnosticsStudio.tsx` `100%` Stmts / `95.78%` Branch / `100%` Funcs / `100%` Lines).
  - Database & Deploy Pytest (`-W error`): `52 passed`.
  - Backend Realtime, Diagnostics, Stickies & Standalone Pytest (`-W error`): `125 passed`.
  - Combined Python Module Coverage: **`96% TOTAL`** (`database/outbox/broker.py` `100%`, `database/outbox/pg_broker.py` `95%`, `deploy/standalone/pg_config.py` `100%`, `kanban/api/v1/admin/diagnostics.py` `97%`, `kanban/services/realtime_outbox.py` `95%`).
- **Verification Packet Hygiene (`docs/qa/KAN-864/message-to-reality-checker.md`):**
  - Top-of-file Fast-Verify Index matches actual line ranges and file contents, with zero placeholder text and zero Unicode em/en-dashes.

---

Verdict: APPROVED
