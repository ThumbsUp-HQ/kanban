# Reality-Checker Handoff: KAN-922 (Round 2)

## Scope Summary

Wired the isolated, read-only PostgreSQL `kanban_agent_runtime` secret-unwrap role and bounded connection pool end-to-end across forward database migrations, DSN/settings loading, standalone entrypoint provisioning, all Docker Compose and export surfaces, FastAPI/`AIProviderConfigService` runtime callers, `GateWorkerRunner`, `AgentValidationService`, CLI direct-DB mode, and hermetic test fixtures. Removed `_patch_fixture_unwrap` and `_patch_seed_unwrap` completely from `kanban/tests/agents/test_agent_definitions_api.py`.

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql` | `L43-L200` | Guarded `ALTER ROLE` / strict least-privilege `pg_roles` + `pg_db_role_setting` assertion for `kanban_agent_runtime`, membership revocations, and `REVOKE ALL ON TABLE public.ai_provider_configs` |
| `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql` | `L330-L336` | `REVOKE ALL ON FUNCTION public.ai_provider_secret(UUID) FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay` + `GRANT EXECUTE` |
| `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.down.sql` | `L98-L159` | Reversible `REVOKE`/`GRANT` and guarded `ALTER ROLE`/`GRANT "agent-runtime"` downgrade parity back to `p6_69` |
| `kanban/app.py` | `L299-L318` | `_bootstrap_agent_runtime_state` (`pool_size=2`, `max_overflow=2`, `pool_pre_ping=True`) |
| `kanban/app.py` | `L530-L546` | Startup `verify_non_bypass_role()` and `SELECT current_user == 'kanban_agent_runtime'` check |
| `kanban/app.py` | `L835-L845` | `_owned_agent_runtime_engine.dispose()` in lifespan cleanup |
| `database/rls/catalog_inspector.py` | `L45-L58` | `AUDITED_DB_ROLES` updated to 7 audited roles including `kanban_agent_runtime` |
| `kanban/security/lemmas/rls_prover.py` | `L198-L235` | `_ALLOWED_ROLE_MEMBERSHIPS["kanban_agent_runtime"] = frozenset()` |
| `kanban/ai_config/service.py` | `L758-L795` | Strict `UnboundRLSSessionError` / `RLSContextError` guard when `rls_context` is absent or mismatched in `unwrap_api_key` |
| `kanban/ai_config/service.py` | `L1720-L1763` | Lock-free `probe_provider` releasing DB before network call and `finally:` `bytearray` key zeroization |
| `database/tests/test_sec_dbrls_006.py` | `L218-L266` | `_assert_insufficient_privilege` + `test_02a` verifying `asyncpg.exceptions.InsufficientPrivilegeError` (`sqlstate == "42501"`) across all 3 `kanban_app` negative probes (`ai_provider_secret`, `SET LOCAL ROLE "agent-runtime"`, `SET LOCAL ROLE kanban_agent_runtime`) |
| `database/tests/test_sec_dbrls_006.py` | `L489-L546` | `test_05_agent_runtime_session_factory_read_only_and_secret_unwrap` verifying `kanban_agent_runtime`, `read_only`, and table denial |
| `kanban/tests/agents/test_agent_definitions_api.py` | `L1330-L1389` | `test_kan557_db_lock_free_phase_isolation` exercising live unwrap without fixture mocks (`_patch_fixture_unwrap` removed) |
| `agent/tests/validation/test_validation_service_coverage.py` | `L1-L280` | Targeted unit tests for `cli_pipe` policy errors, `remote_runner` offline/online lifecycle, `_check_sdk_network_policy`, and helper branches lifting `agent/validation/service.py` to `99%` branch coverage |
| `database/tests/test_p1_14_rls_catalog.py` | `L1-L58` | `test_06_rls_catalog_gate` verifying `FORCE ROW LEVEL SECURITY` across all public tenant tables |
| `database/tests/test_p1_17_models.py` | `L46-L85` | `test_orm_schema_parity` verifying SQLAlchemy 2.0 `Base.metadata.tables` vs `pg_tables` schema parity |
| `docs/qa/KAN-922/changed-files-manifest.txt` | `L1-L51` | Verified SHA-256 manifest (`sha256sum -c`: `0` mismatches) across all 51 KAN-922 source, test, and QA artifacts |
| `docs/qa/KAN-922/unit-test-results.txt` | `L1-L82` | `PASSED 130/130 -W err` / `PASSED 18 DB p6_70,006,p1_14,p1_17` / `PASSED 30 entry 47 api 35 gate` / `PASSED val cov=99%` / `PASSED 51/51 sha256 OK` |
| `docs/qa/KAN-922/build-check.txt` | `L1-L65` | `PASSED 9/9 gates=0` (`ruff`, `fmt`, `mypy`, `lint-imp`, `dashes`, `docs`, `mig`, `compose`, `39/39 lemmas RLS=PROVEN`) + `ls -1` file list |

### Additional Modified and Test Files

<details>
<summary>Remaining KAN-922 source, compose, and test files</summary>

- `Makefile`
- `README.md`
- `agent/cli_commands/run_gate_worker.py`
- `agent/gates/runner.py`
- `agent/validation/service.py`
- `agent/tests/cli/test_run_gate_worker.py`
- `agent/tests/gates/test_gate_runner.py`
- `agent/tests/test_in_app_sdk_long_timeout.py`
- `database/AGENTS.md`
- `database/bootstrap/roles.sql`
- `database/dsn.py`
- `database/migrations/versions/p6_70_wire_agent_runtime_secret_role.py`
- `database/tests/conftest.py`
- `database/tests/migrations/test_p6_70_wire_agent_runtime_secret_role_migration.py`
- `database/tests/test_dsn_file.py`
- `deploy/compose/docker-compose.yml`
- `deploy/compose/init-db-roles.sh`
- `deploy/standalone/entrypoint.py`
- `deploy/standalone/pg_config.py`
- `docker-compose.yml`
- `kanban/api/v1/admin/ai_providers.py`
- `kanban/ops/compose_export.py`
- `kanban/settings.py`
- `kanban/standalone/compose_export.py`
- `kanban/standalone/export_service.py`
- `kanban/tests/ai_config/test_service.py`
- `kanban/tests/api/conftest.py`
- `kanban/tests/ops/test_sec_opsio_010.py`
- `kanban/tests/security/lemmas/test_rls_equivalence_prover.py`
- `kanban/tests/security/lemmas/test_wave_c2_rls_prover_drt.py`
- `kanban/tests/standalone/test_compose_export.py`
- `kanban/tests/standalone/test_entrypoint_env.py`
- `kanban/tests/test_app.py`
- `kanban/tests/test_feature_comparison_parity.py`
- `tests/deploy/test_sec_infra_008.py`
- `tests/deploy/test_standalone_entrypoint.py`

</details>

## STOR-06 & Keyring Non-Regression Proof

- `deploy/standalone/keyring.py` (`EXPECTED_DB_ROLES` and `STOR-06` keyring invariants) is completely untouched (`git diff dbbcbff03 -- deploy/standalone/keyring.py` produces `0` lines).

## Supporting QA Files

- `docs/qa/KAN-922/api-specialist-review.md` (native `backend-architect` `APPROVED`)
- `docs/qa/KAN-922/ui-specialist-review.md` (`N/A - Non-UI Ticket`)
- `docs/qa/KAN-922/git-diff.patch` (synthetic test URIs/fixture tokens scrubbed via `outbound_secret_scrubber`)
