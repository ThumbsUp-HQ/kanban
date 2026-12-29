# Reality-Checker Handoff: KAN-922 (`[SEC-DBRLS-006-WIRE]`)

## Scope Summary

Wired the isolated, read-only PostgreSQL `kanban_agent_runtime` secret-unwrap role and bounded connection pool end-to-end across forward database migrations, DSN/settings loading, standalone entrypoint provisioning, all Docker Compose and export surfaces, FastAPI/AIProviderConfigService runtime callers, `GateWorkerRunner`, CLI direct-DB mode, and hermetic test fixtures. Removed `_patch_fixture_unwrap` and `_patch_seed_unwrap` completely from `kanban/tests/agents/test_agent_definitions_api.py`.

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql` | `L1-L105` | Role hardening (`NOINHERIT`, `default_transaction_read_only = on`), membership revocation, schema grants, zero `ai_provider_configs` table grants |
| `database/dsn.py` | `L468-L518` | `resolve_agent_runtime_database_dsn()` strict isolated resolver (never falls back to `kanban_app` credentials) |
| `deploy/standalone/entrypoint.py` | `L554-L665` | `_find_pg_hba_insert_index`, `ensure_agent_runtime_pg_hba`, `ensure_agent_runtime_role_and_grants` (fail-closed) |
| `kanban/ai_config/service.py` | `L691-L801` | `_build_secret_read_only_context`, `_require_app_session`, lock-free dual-pool `unwrap_api_key` |
| `kanban/app.py` | `L299-L318` | `_bootstrap_agent_runtime_state` (`pool_size=2`, `max_overflow=2`, `pool_pre_ping=True`) |
| `agent/gates/runner.py` | `L1205-L1257` | `GateWorkerRunner._load_entities` forwarding `secret_session_factory`, `svc-agent-runtime` RLSContext, `bytearray` zeroization |

### Additional Modified and Test Files

<details>
<summary>All remaining KAN-922 source, migration, compose, and test files</summary>

- `Makefile`
- `agent/cli_commands/run_gate_worker.py`
- `agent/tests/cli/test_run_gate_worker.py`
- `agent/tests/gates/test_gate_runner.py`
- `agent/validation/service.py`
- `database/AGENTS.md`
- `database/bootstrap/roles.sql`
- `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.down.sql`
- `database/migrations/versions/p6_70_wire_agent_runtime_secret_role.py`
- `database/rls/catalog_inspector.py`
- `database/tests/conftest.py`
- `database/tests/migrations/test_p6_70_wire_agent_runtime_secret_role_migration.py`
- `database/tests/test_dsn_file.py`
- `database/tests/test_sec_dbrls_006.py`
- `deploy/compose/docker-compose.yml`
- `deploy/compose/init-db-roles.sh`
- `deploy/standalone/pg_config.py`
- `docker-compose.yml`
- `kanban/api/v1/admin/ai_providers.py`
- `kanban/ops/compose_export.py`
- `kanban/security/lemmas/rls_prover.py`
- `kanban/settings.py`
- `kanban/standalone/compose_export.py`
- `kanban/standalone/export_service.py`
- `kanban/tests/agents/test_agent_definitions_api.py`
- `kanban/tests/ai_config/test_service.py`
- `kanban/tests/api/conftest.py`
- `kanban/tests/security/lemmas/test_wave_c2_rls_prover_drt.py`
- `kanban/tests/standalone/test_compose_export.py`
- `kanban/tests/standalone/test_entrypoint_env.py`
- `kanban/tests/test_app.py`
- `tests/deploy/test_sec_infra_008.py`

</details>

## Key Verification Results

- **Pytest + Branch Coverage (`-v -W error`, `docs/qa/KAN-922/unit-test-results.txt`)**: `PYTEST_COVERAGE_PASSED: 371 passed, 0 failed, 0 warnings, modified_lines=332/337 (98.5%), EXIT=0` (across database/deploy `67 passed`, kanban/ops `235 passed`, agent `68 passed`, migration `p6_70` `1 passed`).
  - `100.0%` modified-line coverage on `database/dsn.py` (`20/20`), `database/rls/catalog_inspector.py` (`1/1`), `deploy/standalone/pg_config.py` (`2/2`), `kanban/settings.py` (`5/5`), `kanban/ai_config/service.py` (`66/66`), `kanban/api/v1/admin/ai_providers.py` (`32/32`), `kanban/ops/compose_export.py` (`1/1`), `kanban/standalone/compose_export.py` (`1/1`), `agent/validation/service.py` (`3/3`), `agent/gates/runner.py` (`21/21`), `agent/cli_commands/run_gate_worker.py` (`35/35`); `deploy/standalone/entrypoint.py` `98.5%` (`64/65`); `kanban/app.py` `95.9%` (`47/49`).
- **Static, Compose, Migration & Formal Lemma Gates (`docs/qa/KAN-922/build-check.txt`)**:
  - `ALL_GATES_PASSED: ruff=0 fmt=0 mypy=0 lint_imports=0 migrations=0 lemmas=PROVEN compose=0 no_dashes=0 secret_scan=0`
  - `uv run kanban-ctl lemmas verify --include-rls`: `39/39 PROVEN | Canaries killed: 50/50 | DRT samples: 2048 (mismatches: 0) | RLS: PROVEN (all_proven=True)`.
  - `uv run kanban-ctl db check-migrations --static-only`: `All 137 migrations valid. Single head: p6_70_wire_agent_runtime_secret_role`.
- **Supporting QA Files**: `docs/qa/KAN-922/git-diff.patch`, `docs/qa/KAN-922/unit-test-results.txt`, `docs/qa/KAN-922/build-check.txt`, `docs/qa/KAN-922/ui-specialist-review.md` (`N/A - Non-UI Ticket`).
