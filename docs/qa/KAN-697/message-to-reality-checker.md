## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `Makefile` | `L50-L65` | Primary Source |
| `deploy/compose/docker-compose.yml` | `L77-L325` | Primary Source |
| `deploy/compose/init-db-roles.sh` | `L1-L65` | Primary Source |
| `docker-compose.yml` | `L57-L320` | Primary Source |
| `tests/deploy/test_sec_infra_008.py` | `L1-L246` | Test |

---

# Forensic Verification Proof Packet: KAN-697 (SEC-INFRA-008)

## Summary of Remediation
Hardened `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `deploy/compose/init-db-roles.sh`, and `Makefile` to close CWE-250 (`SEC-INFRA-008`) by enforcing strict PostgreSQL role separation across multi-container Compose stacks so application services never receive superuser `postgres_password` or `BYPASSRLS` credentials:

1. **Separated Docker Secrets (`docker-compose.yml`, `deploy/compose/docker-compose.yml`):**
   - Defined distinct top-level Docker secrets:
     - `postgres_password`: mounted **only** on the `postgres` service.
     - `kanban_migrator_password`: mounted on `kanban-migrate` (and `postgres` initdb).
     - `kanban_app_password`: mounted on `kanban-api`, `outbox-relay` (and `postgres` initdb).
     - `master_kek`: mounted on `kanban-api` and `agent-runtime`.
   - Removed `postgres_password` from `kanban-api`, `kanban-migrate`, and `outbox-relay`.
2. **Non-Superuser `NOBYPASSRLS` Role Provisioning (`deploy/compose/init-db-roles.sh`):**
   - Added executable read-only `:ro` `/docker-entrypoint-initdb.d/01-kanban-roles.sh` provisioning script matching `database/bootstrap/roles.sql`.
   - Creates and re-asserts `kanban_app` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`), `kanban_migrator` (`NOSUPERUSER NOCREATEDB CREATEROLE NOREPLICATION BYPASSRLS`), `app_rls_reader`, and `kb_infra_owner`, assigns SCRAM-SHA-256 passwords via `psql -v` bound variables (`:'app_pw'`, `:'migrator_pw'`), and fails closed (`exit 1`) on missing or empty secret files.
3. **Environment & `Makefile compose-check` Parity (`Makefile` lines 52-68):**
   - Configured `KANBAN_DB_HOST`, `KANBAN_DB_PORT`, `KANBAN_DB_NAME`, `KANBAN_DB_USER`, and `KANBAN_DB_PASSWORD_FILE` / `KANBAN_MIGRATOR_PASSWORD_FILE` across `kanban-api`, `kanban-migrate`, and `outbox-relay` with zero plaintext secrets (`_FILE` suffix compliant with `check_compose_networks`).
   - Extended `make compose-check` temporary placeholder cleanup to cover `kanban_app_password.txt` and `kanban_migrator_password.txt`.

## Mapping of Ticket Requirements & Test Proof

| Requirement | Implementation Reference | Automated Proof |
| :--- | :--- | :--- |
| Separate `postgres_password`, `kanban_migrator_password`, `kanban_app_password` | `docker-compose.yml`, `deploy/compose/docker-compose.yml` | `tests/deploy/test_sec_infra_008.py::test_sec_infra_008_compose_role_separation_and_initdb`, `test_sec_infra_008_blocks_superuser_and_migrator_secrets_in_app_services` |
| initdb script creates `NOSUPERUSER NOBYPASSRLS` `kanban_app` & fails closed | `deploy/compose/init-db-roles.sh` | `tests/deploy/test_sec_infra_008.py::test_sec_infra_008_compose_role_separation_and_initdb`, `test_sec_infra_008_initdb_fails_closed_on_missing_or_empty_secrets` |
| Parity with `database/bootstrap/roles.sql` and 5-network Compose policies | `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `Makefile` | `tests/deploy/test_sec_infra_008.py::test_sec_infra_008_parity_with_bootstrap_roles_and_compose_network_policy`, `scripts/tests/test_check_compose_networks.py` |

## Verification Metrics (`docs/qa/KAN-697/unit-test-results.txt` & `docs/qa/KAN-697/build-check.txt`)
- Required KAN-697 + Storage Contract Suite (`-W error`): **15 passed** (`tests/deploy/test_sec_infra_008.py` + `kanban/tests/contracts/test_storage_and_url_contracts.py`, 0 warnings).
- Compose, CI & Role Isolation Regression Suite (`-W error`): **47 passed** (`test_sec_infra_008.py`, `test_check_compose_networks.py`, `test_ci_workflow.py`, **100%** statement+branch coverage on `tests/deploy/test_sec_infra_008.py`).
- `make compose-check`: exited 0 (`PASS: Docker Compose network isolation and hardening policies verified.`, zero leftover `deploy/secrets` files).
- Static Gates (`docs/qa/KAN-697/build-check.txt` / `docs/qa/KAN-697/build-or-typecheck.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`, `python -m scripts.check_compose_networks`, and `python -m scripts.check_docs_taxonomy` all exited 0.
- `docs/qa/KAN-697/changed-files-manifest.txt`: verified via `sha256sum -c` (0 mismatches).
