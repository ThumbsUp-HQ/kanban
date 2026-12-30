# API / Backend / Database Specialist Review: KAN-922 (`[SEC-DBRLS-006-WIRE]`)

**Reviewer:** `backend-architect` (read-only audit)
**Verdict: APPROVED**
**Scope:** `p6_70_wire_agent_runtime_secret_role`, `database/dsn.py`, `database/session.py`, `database/rls/catalog_inspector.py`, `kanban/security/lemmas/rls_prover.py`, `kanban/settings.py`, `deploy/standalone/{pg_config,entrypoint}.py`, 6 Compose/export surfaces, `kanban/app.py`, `kanban/ai_config/service.py`, `kanban/api/v1/admin/ai_providers.py`, `agent/validation/service.py`, `agent/gates/runner.py`, `agent/cli_commands/run_gate_worker.py`, and test cleanup in `kanban/tests/agents/test_agent_definitions_api.py`.

## Evidence Verified

- `docs/qa/KAN-922/git-diff.patch` (`3672` lines reviewed end-to-end)
- `docs/qa/KAN-922/unit-test-results.txt` (`371 passed, 0 failed, 0 warnings, modified_lines=332/337 (98.5%), EXIT=0`; `database + deploy` `67`, `kanban + ops` `235`, `agent` `68`, `migration p6_70` `1`)
- `docs/qa/KAN-922/build-check.txt` (`ALL_GATES_PASSED: ruff=0 fmt=0 mypy=0 lint_imports=0 migrations=0 lemmas=PROVEN compose=0 no_dashes=0 secret_scan=0`)
- Live read-only checks on `database/migrations/versions/p6_70_wire_agent_runtime_secret_role.py`, `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql`, `database/dsn.py`, `database/session.py`, `database/rls/context.py`, `database/rls/catalog_inspector.py`, `kanban/settings.py`, `kanban/app.py`, `kanban/ai_config/service.py`, `kanban/api/v1/admin/ai_providers.py`, `kanban/ops/compose_export.py`, `kanban/standalone/export_service.py`, `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `agent/gates/runner.py`, and `agent/cli_commands/run_gate_worker.py`

## Verification Findings

### 1. Forward Migration `p6_70_wire_agent_runtime_secret_role` - PASS

- Single linear head: `down_revision = "p6_69_harden_system_settings_and_rls_gucs"`, confirmed by `kanban-ctl db check-migrations --static-only` (`All 137 migrations valid. Single head: p6_70_wire_agent_runtime_secret_role`).
- Hardens `kanban_agent_runtime` with `LOGIN NOINHERIT NOCREATEROLE NOBYPASSRLS` and `default_transaction_read_only = on`, raising an exception if a pre-existing role holds `rolsuper`, `rolcreatedb`, or `rolreplication`.
- Revokes `"agent-runtime"` and `kanban_agent_runtime` memberships from `kanban_app`, `app_rls_reader`, and `kanban_relay`, and revokes `"agent-runtime"` from `kanban_agent_runtime` (grantor-safe loop checking `pg_has_role(CURRENT_USER, g.rolname, 'MEMBER')`).
- Grants only `CONNECT` on the current database and `USAGE ON SCHEMA public`; explicitly executes `REVOKE ALL ON TABLE public.ai_provider_configs FROM kanban_agent_runtime, "agent-runtime"`.
- `public.ai_provider_secret(UUID)` (`STABLE SECURITY DEFINER`, `SET search_path = pg_catalog, public`, owned by `kanban_migrator`) revokes `ALL` from `PUBLIC, kanban_app, app_rls_reader, kanban_relay` and grants `EXECUTE` strictly to `kanban_agent_runtime, "agent-runtime", kanban_migrator`. Fails closed on `NULL` `p_config_id`, non-empty `app.ephemeral_project_id`, `NULL` `app_current_workspace_id()` or `app_current_principal_id()`, malformed or out-of-range (`<= 0` or `> 255`) `app.credential_capability_mask`, literal `'NONE'`, malformed UUID elements, or empty `app.credential_projects`.
- `kb_auth.resolve_gate_worker_principal(UUID)` executes under `kb_auth_owner` (restoring `app._p6_70_prev_role`), pins `search_path = pg_catalog, public`, blocks `app_rls_reader`, `kanban_relay`, and `kanban_agent_runtime`, and grants `EXECUTE` only to `kanban_app, kanban_migrator`.

### 2. RLS Session Guard, Catalog Inspector, and Formal Lemmas - PASS

- `database/session.py:187-189`: `RLSSessionFactory._FORBIDDEN_INHERITED_ROLES` remains strictly `frozenset({"agent-runtime", "kb_auth_owner", "kb_infra_owner", "kanban_migrator", "kanban_relay"})`.
- `database/rls/catalog_inspector.py:47-55`: `AUDITED_DB_ROLES` lists exactly 7 roles including `kanban_agent_runtime`.
- `kanban/security/lemmas/rls_prover.py`: adds `kanban_agent_runtime` to `_APP_TARGET_ROLES`, `_ALL_REQUIRED_DB_ROLES`, `_NON_BYPASS_DB_ROLES`, and `_ALLOWED_ROLE_MEMBERSHIPS` (`frozenset()`), flags any direct table privilege or unexpected `SECURITY DEFINER` `EXECUTE` grant outside `public.ai_provider_secret` as `LEAK`, and blocks `kanban_agent_runtime` in `_run_savepoint_equivalence_probes`.
- `kanban-ctl lemmas verify --include-rls`: `39/39 PROVEN | Canaries killed: 50/50 | DRT samples: 2048 (mismatches: 0) | RLS (catalog_and_equivalence_probes): PROVEN (all_proven=True)`.

### 3. DSN Resolution, Settings Layering, and Standalone Provisioning - PASS

- `database/dsn.py:468-518`: `resolve_agent_runtime_database_dsn()` checks `KANBAN_AGENT_RUNTIME_DATABASE_URL` / `KB_AGENT_RUNTIME_DATABASE_URL`, then requires `KANBAN_AGENT_RUNTIME_PASSWORD_FILE` or `KANBAN_AGENT_RUNTIME_PASSWORD` (returning `None` otherwise; zero fallback to `DATABASE_URL`, `KANBAN_DB_USER`, `KANBAN_DB_PASSWORD_FILE`, `KANBAN_DB_PASSWORD`, or `PGPASSWORD`). Uses `user_env="KANBAN_AGENT_RUNTIME_DB_USER"` with `default_user="kanban_agent_runtime"` for both TCP and Unix socket DSNs, and reads `KANBAN_AGENT_RUNTIME_PASSWORD_FILE` fail-closed via `read_secret_file` when `KANBAN_DB_HOST` is unset.
- `kanban/settings.py:46-54,174-182,572-575`: resolves `database.dsn` lazily via `importlib.import_module("database.dsn")` (preserving `mcp` import isolation), marks `agent_runtime_database_url` with `repr=False`, and fills it only when not explicitly set.
- `deploy/standalone/pg_config.py` and `deploy/standalone/entrypoint.py`: add `local  kanban  kanban_agent_runtime             scram-sha-256`, optional `agent_runtime_scram`, ephemeral password generation, comment-safe `ensure_agent_runtime_pg_hba`, and fail-closed `ensure_agent_runtime_role_and_grants`.
- `deploy/standalone/keyring.py` is untouched (not present in `docs/qa/KAN-922/git-diff.patch`).

### 4. Compose and Export Surface Hardening (All 6 Surfaces) - PASS

- Verified across `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `deploy/compose/init-db-roles.sh`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, and `kanban/standalone/export_service.py`:
  - Per-UID secret split enforced: `postgres_kanban_agent_runtime_password` (`999:999` on `postgres`) vs `kanban_agent_runtime_password` (`65532:65532` on `kanban-api` only).
  - `agent-runtime` stays strictly on `app_net` and `egress_llm_net` (off `data_net`) and mounts only `agent_runtime_key`.
  - `init-db-roles.sh` (and embedded export copy) fails closed on missing/empty secret files and configures `kanban_agent_runtime` with `NOINHERIT`, `default_transaction_read_only = on`, `USAGE ON SCHEMA public`, and `CONNECT ON DATABASE`.
  - `make compose-check` and `tests/deploy/test_sec_infra_008.py` both pass (`EXIT=0`).

### 5. Dual-Pool Runtime Wiring, Session Release, Zeroization, and Test Hygiene - PASS

- `kanban/app.py:299-318,530-546,784-789,837-841`: `_bootstrap_agent_runtime_state` builds a bounded pool (`pool_size=2, max_overflow=2, pool_pre_ping=True`). `_run_startup_checks` runs `verify_non_bypass_role()` and enforces `SELECT current_user == 'kanban_agent_runtime'` (`RLSRoleViolationError` otherwise). `lifespan` invokes `_dispose_lifespan_resources`, clearing state references and disposing `_owned_agent_runtime_engine`.
- `kanban/ai_config/service.py:691-800,1490-1763`: `_build_secret_read_only_context` clones every field defined on `RLSContext` (`database/rls/context.py:52-66`), preserves `_deny_all_workspaces` and `_deny_all_projects` as `frozenset()`, and forces `read_only=True`. `unwrap_api_key` verifies workspace equality and exits `self._secret_session_factory.session(secret_ctx)` before unwrapping. `probe_provider` validates origin equality before unwrap, runs `httpx.AsyncClient` only after DB sessions close, and zeroizes `key_material` (`bytearray`) in `finally:`.
- `kanban/api/v1/admin/ai_providers.py:193-270`: `_execute_saved_provider_probe` and `_execute_draft_provider_probe` exit `phase1_session` before constructing `AIProviderConfigService(None, ..., secret_session_factory=...)` and invoking `probe_provider`.
- `agent/gates/runner.py:1209-1255`: resolves active `svc-agent-runtime` principal for `ws_id`, builds a `read_only=True` `RLSContext`, forwards `self.secret_session_factory`, and zeroizes `key_bytes` (`bytearray`) in `finally:`.
- `agent/validation/service.py:641-653,1076-1086`: forwards `self._secret_session_factory` or `app_state.agent_runtime_session_factory`.
- `agent/cli_commands/run_gate_worker.py:562-615`: creates isolated `secret_engine` (`pool_size=2, max_overflow=2, pool_pre_ping=True`) from `resolve_agent_runtime_database_dsn()`, enforces `verify_non_bypass_role()` and `current_user == 'kanban_agent_runtime'`, passes `secret_session_factory`, and disposes both engines in `finally:`.
- `_patch_fixture_unwrap` and `_patch_seed_unwrap` are completely removed from `kanban/tests/agents/test_agent_definitions_api.py`.

## Non-Blocking Observations

1. `p6_70_wire_agent_runtime_secret_role.up.sql:43`: `ALTER ROLE kanban_agent_runtime LOGIN NOINHERIT NOCREATEROLE NOBYPASSRLS;` relies on the preceding `DO $$` check raising if `rolsuper`, `rolcreatedb`, or `rolreplication` is set rather than restating `NOSUPERUSER NOCREATEDB NOREPLICATION` (safe as written).
2. `public.ai_provider_secret(UUID)`: validates `app.credential_capability_mask` is in `1..255` and rejects malformed values, while allowing `v_is_agent_runtime = TRUE` without requiring a specific bitmask bit (matches current service-principal contract and tests).
3. `kb_auth.resolve_gate_worker_principal(UUID)`: matches `rb.workspace_id = p_workspace_id` and `p.workspace_id = p_workspace_id`, so a cross-workspace `SERVER_ADMIN` whose home workspace differs from `p_workspace_id` falls through to `svc-agent-runtime` in `p_workspace_id` (clean workspace isolation).
4. `agent/gates/runner.py:1214-1232`: `with contextlib.suppress(Exception):` falls back to `admin_ctx` if the `svc-agent-runtime` lookup fails; `_build_secret_read_only_context` still forces `read_only=True`, and `public.ai_provider_secret` still enforces role/capability authorization.
5. Modified-line coverage gaps (all non-blocking, aggregate `332/337 = 98.5%`): `deploy/standalone/entrypoint.py` line `593` (`64/65`), `kanban/app.py` lines `781-782` (`47/49`), and `kanban/security/lemmas/rls_prover.py` lines `1805-1806` (`25/27`).

## Verdict

Round 2 re-confirmation (`backend-architect`): confirmed explicit `_app_secret_sf` + `secret_sf` assignment in `agent/validation/service.py:L1076-L1085` and targeted pytest (`65 passed`, `agent/validation/service.py` `93%` cov).

Round 4 re-confirmation (`backend-architect`, `APPROVED`):
- `database/tests/test_sec_dbrls_006.py:L218-L266`: `_assert_insufficient_privilege` + `test_02a` now assert `asyncpg.exceptions.InsufficientPrivilegeError` with `sqlstate == "42501"` on all 3 `kanban_app` negative probes (`SELECT * FROM ai_provider_secret(:cid)`, `SET LOCAL ROLE "agent-runtime"`, `SET LOCAL ROLE kanban_agent_runtime`).
- `agent/tests/validation/test_validation_service_coverage.py:L1-L280`: lifted `agent/validation/service.py` full-module branch coverage to `99%` (`425` stmts, `2` miss, `110` branches, `6` partial) across `47 passed` (`agent/tests/validation/` + `kanban/tests/agents/test_agent_definitions_api.py`, `-W error`).
- Refreshed DB (`17 passed` across `test_sec_dbrls_006.py`, `test_p6_70_wire_agent_runtime_secret_role_migration.py`, `test_p1_14_rls_catalog.py`, `test_p1_17_models.py`) and gate suites (`35 passed` across `test_gate_runner.py` + `test_run_gate_worker.py`, zero `CoverageWarning`), for `99/99` targeted tests passing (`EXIT=0`).

APPROVED
