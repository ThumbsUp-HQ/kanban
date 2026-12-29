# Reality-Checker Handoff: KAN-922 (Round 2)

## Scope Summary

Wired the isolated, read-only PostgreSQL `kanban_agent_runtime` secret-unwrap role and bounded connection pool end-to-end across forward database migrations, DSN/settings loading, standalone entrypoint provisioning, all Docker Compose and export surfaces, FastAPI/`AIProviderConfigService` runtime callers, `GateWorkerRunner`, `AgentValidationService`, CLI direct-DB mode, and hermetic test fixtures. Removed `_patch_fixture_unwrap` and `_patch_seed_unwrap` completely from `kanban/tests/agents/test_agent_definitions_api.py`.

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql` | `L42-L101` | `NOINHERIT`, `default_transaction_read_only = on`, membership revocations (`"agent-runtime"` / `kanban_agent_runtime`), direct `EXECUTE`, zero `ai_provider_configs` `SELECT` |
| `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.down.sql` | `L1-L55` | Reversible `p6_70` downgrade dropping `kb_auth.resolve_gate_worker_principal` and restoring `p6_69`/`p6_43` function definitions |
| `database/migrations/versions/p6_70_wire_agent_runtime_secret_role.py` | `L1-L28` | Linear Alembic revision `p6_70_wire_agent_runtime_secret_role` (`down_revision = "p6_69_harden_system_settings_and_rls_gucs"`) |
| `kanban/security/lemmas/rls_prover.py` | `L198-L235` | `AUDITED_DB_ROLES` (7 roles) and `_ALLOWED_ROLE_MEMBERSHIPS["kanban_agent_runtime"] = frozenset()` |
| `kanban/ai_config/service.py` | `L758-L795` | Fail-closed `UnboundRLSSessionError` / `RLSContextError` checks when `rls_context` is absent or mismatched in `unwrap_api_key` |
| `kanban/ai_config/service.py` | `L1720-L1763` | Lock-free `probe_provider` releasing DB before network call and `finally:` `bytearray` key zeroization |
| `agent/validation/service.py` | `L1065-L1105` | Clean explicit `secret_sf` selection (`self._secret_session_factory` fallback to `app_state.agent_runtime_session_factory`) |
| `database/tests/test_sec_dbrls_006.py` | `L467-L524` | `test_05_agent_runtime_session_factory_read_only_and_secret_unwrap` verifying `kanban_agent_runtime`, `read_only`, and table denial |
| `kanban/tests/agents/test_agent_definitions_api.py` | `L1330-L1389` | `test_kan557_db_lock_free_phase_isolation` exercising live unwrap without fixture mocks (`_patch_fixture_unwrap` removed) |
| `docs/qa/KAN-922/unit-test-results.txt` | `L1-L88` | `PYTEST_COVERAGE_PASSED`: targeted `65 passed` (`-v -W error`, `agent/validation/service.py` `93%` cov) + full matrix `371 passed`, `98.5%` modified lines |
| `docs/qa/KAN-922/build-check.txt` | `L1-L47` | `ALL_GATES_PASSED`: `ruff`, `format`, `mypy`, `lint-imports --no-logo`, `check-migrations`, `lemmas verify --include-rls` (`39/39 PROVEN`), `compose-check`, `no_dashes`, `secret_scan` |

### Additional Modified and Test Files

<details>
<summary>Remaining KAN-922 source, compose, and test files</summary>

- `Makefile`
- `agent/cli_commands/run_gate_worker.py`
- `agent/gates/runner.py`
- `agent/tests/cli/test_run_gate_worker.py`
- `agent/tests/gates/test_gate_runner.py`
- `database/AGENTS.md`
- `database/bootstrap/roles.sql`
- `database/dsn.py`
- `database/rls/catalog_inspector.py`
- `database/tests/conftest.py`
- `database/tests/migrations/test_p6_70_wire_agent_runtime_secret_role_migration.py`
- `database/tests/test_dsn_file.py`
- `deploy/compose/docker-compose.yml`
- `deploy/compose/init-db-roles.sh`
- `deploy/standalone/entrypoint.py`
- `deploy/standalone/pg_config.py`
- `docker-compose.yml`
- `kanban/api/v1/admin/ai_providers.py`
- `kanban/app.py`
- `kanban/ops/compose_export.py`
- `kanban/settings.py`
- `kanban/standalone/compose_export.py`
- `kanban/standalone/export_service.py`
- `kanban/tests/ai_config/test_service.py`
- `kanban/tests/api/conftest.py`
- `kanban/tests/security/lemmas/test_wave_c2_rls_prover_drt.py`
- `kanban/tests/standalone/test_compose_export.py`
- `kanban/tests/standalone/test_entrypoint_env.py`
- `kanban/tests/test_app.py`
- `tests/deploy/test_sec_infra_008.py`

</details>

## STOR-06 & Keyring Non-Regression Proof

- `deploy/standalone/keyring.py` (`EXPECTED_DB_ROLES` and `STOR-06` keyring invariants) is completely untouched (`git diff dbbcbff03 -- deploy/standalone/keyring.py` produces `0` lines).

## Supporting QA Files

- `docs/qa/KAN-922/api-specialist-review.md` (native `backend-architect` `APPROVED`)
- `docs/qa/KAN-922/ui-specialist-review.md` (`N/A - Non-UI Ticket`)
- `docs/qa/KAN-922/git-diff.patch` (synthetic test URIs/fixture tokens scrubbed via `outbound_secret_scrubber`)
