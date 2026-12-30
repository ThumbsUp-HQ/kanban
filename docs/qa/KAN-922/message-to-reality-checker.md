# Reality-Checker Handoff: KAN-922 (Round 2)

## Scope Summary

Wired the isolated, read-only PostgreSQL `kanban_agent_runtime` secret-unwrap role and bounded connection pool end-to-end across forward database migrations, DSN/settings loading, standalone entrypoint provisioning, all Docker Compose and export surfaces, FastAPI/`AIProviderConfigService` runtime callers, `GateWorkerRunner`, `AgentValidationService`, CLI direct-DB mode, and hermetic test fixtures. Removed `_patch_fixture_unwrap` and `_patch_seed_unwrap` completely from `kanban/tests/agents/test_agent_definitions_api.py`.

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql` | `L165-L200` | Grantor-safe membership revocations, `GRANT CONNECT`, `GRANT USAGE`, and `REVOKE ALL ON TABLE public.ai_provider_configs` |
| `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql` | `L330-L338` | `REVOKE ALL ON FUNCTION public.ai_provider_secret(UUID)` + `GRANT EXECUTE` strictly to `kanban_agent_runtime, "agent-runtime", kanban_migrator` |
| `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql` | `L389-L396` | `REVOKE ALL ON FUNCTION kb_auth.resolve_gate_worker_principal(UUID)` + `GRANT EXECUTE` strictly to `kanban_app, kanban_migrator` |
| `kanban/app.py` | `L299-L318`, `L530-L546`, `L835-L845` | Bounded `agent_runtime` pool, startup `current_user == 'kanban_agent_runtime'` check, and lifespan engine dispose |
| `database/rls/catalog_inspector.py` | `L45-L58` | `AUDITED_DB_ROLES` updated to 7 audited roles including `kanban_agent_runtime` |
| `kanban/security/lemmas/rls_prover.py` | `L198-L235` | `_ALLOWED_ROLE_MEMBERSHIPS["kanban_agent_runtime"] = frozenset()` |
| `kanban/ai_config/service.py` | `L758-L795` | Strict `UnboundRLSSessionError` / `RLSContextError` guard in `unwrap_api_key` |
| `database/tests/test_sec_dbrls_006.py` | `L218-L266` | `test_02a` verifying `InsufficientPrivilegeError` (`sqlstate == "42501"`) across all 3 `kanban_app` negative probes |
| `docs/qa/KAN-922/api-specialist-review.md` | `L1-L15` | Native `backend-architect` `Verdict: APPROVED` header and verified evidence summary |
| `docs/qa/KAN-922/unit-test-results.txt` | `L1-L10`, `L49-L77` | Verbatim pytest `-W error` output, `agent/validation/service.py` `99%` branch coverage, and modified-line coverage summary (`332/337 = 98.5%`) |
| `docs/qa/KAN-922/build-check.txt` | `L1-L62` | Verbatim `make check`, `migrations`, `compose`, `secret_scan_gate`, `lemmas verify 39/39 PROVEN`, and `sha256sum -c` verification (`EXIT=0`) |
| `docs/qa/KAN-922/changed-files-manifest.txt` | `L1-L51` | Verified SHA-256 manifest (`sha256sum -c`: `0` mismatches) across all 51 KAN-922 artifacts |

## Additional Primary Evidence (Turn-2 Slices)

- `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.down.sql` (`L98-L159`): reversible downgrade back to `p6_69`
- `kanban/ai_config/service.py` (`L1720-L1763`): lock-free `probe_provider` releasing DB before network call and `bytearray` zeroization
- `database/tests/test_sec_dbrls_006.py` (`L489-L546`): `test_05_agent_runtime_session_factory_read_only_and_secret_unwrap`
- `kanban/tests/agents/test_agent_definitions_api.py` (`L1330-L1389`): live unwrap without fixture mocks (`_patch_fixture_unwrap` removed)
- `agent/tests/validation/test_validation_service_coverage.py` (`L1-L280`): validation service branch coverage
- `database/tests/test_p1_14_rls_catalog.py` (`L1-L58`), `database/tests/test_p1_17_models.py` (`L46-L85`)

## Additional Modified and Test Files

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
