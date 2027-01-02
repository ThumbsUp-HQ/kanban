Verdict: APPROVED
Reviewed Code Commit: 68435635c (Note: the immediately following chore(qa) commit modifies ONLY docs/qa/* proof files and zero production/test files; verified via git diff --stat 68435635c..HEAD -- ':!docs/qa/' being empty.)

# API & Security Specialist Review: KAN-922 ([SEC-DBRLS-006-WIRE])

Scope: End-to-end audit of isolated `kanban_agent_runtime` DB pool wiring, PostgreSQL role/ACL least-privilege enforcement, rollback symmetry, and secret-unwrap call paths. Plain ASCII hyphens only.

## 1. Migration `p6_70_wire_agent_runtime_secret_role` (`up.sql` and `down.sql`) - PASS
- `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql:199`: `REVOKE ALL ON TABLE public.ai_provider_configs FROM kanban_agent_runtime, "agent-runtime";` enforces zero direct table SELECT/INSERT/UPDATE/DELETE privileges.
- `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql:330-334`: `ALTER FUNCTION public.ai_provider_secret(UUID) OWNER TO kanban_migrator;`, `REVOKE ALL ON FUNCTION public.ai_provider_secret(UUID) FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay;`, and `GRANT EXECUTE ON FUNCTION public.ai_provider_secret(UUID) TO kanban_agent_runtime, "agent-runtime", kanban_migrator;`. Only the isolated secret-unwrap role, legacy owner, and migrator hold `EXECUTE`.
- `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.down.sql:101-105`: Clean rollback restores `REVOKE ALL ... FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;` and `GRANT EXECUTE ... TO "agent-runtime", kanban_migrator;`. Symmetric down/up lifecycle is verified live in `database/tests/migrations/test_p6_70_wire_agent_runtime_secret_role_migration.py`.

## 2. Isolated DSN Resolution (`database/dsn.py:468-517`) - PASS
- `resolve_agent_runtime_database_dsn()` (`database/dsn.py:468-517`) reads strictly from `KANBAN_AGENT_RUNTIME_DATABASE_URL`, `KB_AGENT_RUNTIME_DATABASE_URL`, `KANBAN_AGENT_RUNTIME_PASSWORD_FILE`, or `KANBAN_AGENT_RUNTIME_PASSWORD` (with optional `KANBAN_AGENT_RUNTIME_DB_USER` defaulting to `kanban_agent_runtime`).
- Control-character validation (`_reject_control_chars`) guards every env var and secret file value.
- Never falls back to `DATABASE_URL`, `KANBAN_DB_USER`, `KANBAN_DB_PASSWORD_FILE`, `KANBAN_DB_PASSWORD`, or `PGPASSWORD`. Returns `None` when unconfigured so the app fails closed instead of silently reusing `kanban_app`.

## 3. FastAPI Lifespan Pool Wiring (`kanban/app.py:299-316, 530-545, 783-788, 836-840`) - PASS
- `_bootstrap_agent_runtime_state(app)` (`kanban/app.py:299-316`) creates a bounded `AsyncEngine` (`pool_size=2, max_overflow=2, pool_pre_ping=True`) only when `agent_runtime_database_url` is explicitly configured and wraps it in `RLSSessionFactory(rt_engine)` stored at `app.state.agent_runtime_session_factory`.
- `_run_startup_checks(...)` (`kanban/app.py:530-545`) calls `await agent_runtime_sf.verify_non_bypass_role()` and asserts `SELECT current_user == 'kanban_agent_runtime'`, raising `RLSRoleViolationError` otherwise.
- Lifespan teardown (`kanban/app.py:783-788, 836-840`) clears `app.state._owned_agent_runtime_engine`, `agent_runtime_engine`, and `agent_runtime_session_factory` and awaits `owned_agent_runtime_engine.dispose()`.

## 4. Service Secret Unwrap Boundary (`kanban/ai_config/service.py:764-786`) - PASS
- When `self._secret_session_factory` is present (`kanban/ai_config/service.py:764-782`), unwrap requires a valid `RLSContext` (`UnboundRLSSessionError` if missing), enforces `caller_ctx.workspace_id == ws_id` (`RLSContextError` on mismatch), constructs a read-only context via `_build_secret_read_only_context(caller_ctx)`, and executes `public.ai_provider_secret(:cid)` solely inside the isolated `kanban_agent_runtime` session.
- When `self._secret_session_factory` is `None` (`kanban/ai_config/service.py:783-786`), execution remains on `app_session` (`kanban_app`), which PostgreSQL rejects with `ProgrammingError: permission denied for function`.

## 5. Agent Validation & Gate Worker Wiring - PASS
- `agent/validation/service.py:1076-1092`: prefers explicit `self._secret_session_factory`, otherwise reads `app_state.agent_runtime_session_factory`, and passes it to `AIProviderConfigService(..., secret_session_factory=secret_sf)` before calling `unwrap_api_key(config.id)`.
- `agent/gates/runner.py:1753-1761`: forwards `secret_session_factory` (or `app.state.agent_runtime_session_factory`) into `GateWorkerRunner`.
- `agent/cli_commands/run_gate_worker.py:571-593`: resolves `agent_rt_dsn = resolve_agent_runtime_database_dsn()`, creates a bounded pool (`pool_size=2, max_overflow=2, pool_pre_ping=True`), calls `await secret_sf.verify_non_bypass_role()`, and asserts `SELECT current_user == 'kanban_agent_runtime'` before accepting work.

## 6. Role Provisioning & Bootstrap Hardening - PASS
- `database/bootstrap/roles.sql:11-32`: creates `kanban_agent_runtime LOGIN`, re-asserts `NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT`, sets `default_transaction_read_only = on`, and grants only `USAGE ON SCHEMA public` and `CONNECT ON DATABASE`.
- `deploy/compose/init-db-roles.sh:65-95`: mirrors the exact same hardened attributes, `default_transaction_read_only = on`, and minimal `USAGE`/`CONNECT` grants with password injection.

## 7. Runtime Guard, Catalog Inspector & Formal RLS Prover - PASS
- `database/session.py:187-238`: `RLSSessionFactory._FORBIDDEN_INHERITED_ROLES` includes `"kanban_agent_runtime"`. `verify_non_bypass_role()` allows direct non-bypass `kanban_agent_runtime` while failing closed if any other role inherits it or if `kanban_agent_runtime` gains `SUPERUSER`/`BYPASSRLS`/`CREATEROLE` or forbidden inheritance.
- `database/rls/catalog_inspector.py:51, 204, 600-615, 665, 689-692, 729-730, 814`: inspects table privileges and `EXECUTE` ACLs for `kanban_agent_runtime`.
- `kanban/security/lemmas/rls_prover.py:155, 186, 196, 205, 1624-1628, 1815-1820, 2483`: proves zero table privileges and proves `kanban_agent_runtime` holds `EXECUTE` strictly on `public.ai_provider_secret` and no other function.

## 8. Test & Gate Evidence - PASS
- Fresh isolated PG16 (`COMPOSE_PROJECT_NAME=kan922r4`, `COVERAGE_CORE=ctrace`, `-v -W error`) 10-suite run saved in `docs/qa/KAN-922/unit-test-results.txt` (`176 passed in 48.65s`, `EXIT=0`). Exact measured branch coverage: `database/session.py` **95%** (145 stmts, 2 miss, 46 branches, 8 partial), `database/rls/catalog_inspector.py` **94%** (377 stmts, 12 miss, 146 branches, 17 partial; `L769-875` `inspect_rls_catalog` 0 missed lines), `database/dsn.py` **82%** (364 stmts, 61 miss, 134 branches, 19 partial; `L468-517` `resolve_agent_runtime_database_dsn` 0 missed lines), `TOTAL` **89%**.
- `make check 7/7` saved in `docs/qa/KAN-922/build-check.txt` (`EXIT=0`).
- `docs/qa/KAN-922/primary-source-excerpts.md` regenerated programmatically (`EXCERPT_MISMATCHES=0`).
