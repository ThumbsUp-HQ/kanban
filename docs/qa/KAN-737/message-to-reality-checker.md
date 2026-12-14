## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/cli.py` | `L1-L206` | Primary Source (`--static-only` default=False, `engine.dispose()`) |
| `kanban/cli/db.py` | `L98-L130` | Primary Source (`kanban-ctl db check-migrations` parity) |
| `database/migrations/env.py` | `L1-L140` | Primary Source (`KANBAN_MIGRATOR_SET_ROLE` validation + quoting) |
| `database/migrations/sqlfile.py` | `L1-L42` | Primary Source (`SET ROLE` validation + quoting parity) |
| `database/migrations/validator.py` | `L35-L375` | Primary Source (Transaction control + silent `EXCEPTION` checks) |
| `database/bootstrap/__init__.py` | `L1-L50` | Primary Source (`pg_advisory_lock` replacing `/tmp` lock) |
| `database/migrations/versions/p6_53_harden_migration_governance_invariants.py` | `L1-L28` | Forward Migration |
| `database/migrations/sql/p6_53_harden_migration_governance_invariants.up.sql` | `L1-L70` | Forward Migration Up SQL |
| `database/migrations/sql/p6_53_harden_migration_governance_invariants.down.sql` | `L1-L5` | Forward Migration Down SQL |
| `database/tests/test_sec_dbrls_012.py` | `L1-L789` | Feature Security & Parity Tests |
| `kanban/tests/cli/test_db_cli_sec_dbrls_012.py` | `L1-L113` | `kanban-ctl db` CLI Tests |
| `database/tests/migrations/test_p6_53_harden_migration_governance_invariants_migration.py` | `L1-L40` | Migration Lifecycle Test |

---

# Verification Proof Packet: KAN-737 (SEC-DBRLS-012)

- **Ticket:** KAN-737 (`SEC-DBRLS-012`, Medium, `CWE-693`)
- **Branch:** `fix/KAN-737-sec`
- **UI / API Scope:** Internal database migration governance, Alembic runner, and cluster bootstrap locking (`ui-specialist-review.md` and `api-specialist-review.md` marked `N/A - Non-UI / Non-API Internal Ticket`)

## Requirement-to-Implementation Mapping

1. **Migration Governance CLI `--static-only` Default & Engine Disposal (`database/migrations/cli.py:L71-L82, L167-L172`; `kanban/cli/db.py:L103-L108`):**
   - Changed `--static-only` from `default=True` to `default=False` in both `database/migrations/cli.py` and `kanban/cli/db.py` (`kanban-ctl db check-migrations`) so passing `--db-url` runs live `validate_migrations_full()` (`FORCE RLS` catalog + ORM parity) instead of being shadowed by `default=True`.
   - Passing `--static-only` (with or without `--db-url`) or omitting `--db-url` still runs offline `validate_migrations_static()`.
   - Wrapped `_run_full_validation` in `try: ... finally: await engine.dispose()` (`database/migrations/cli.py:L71-L82`) so SQLAlchemy `AsyncEngine` pools are always disposed on both normal completion and error.
   - Verified in `test_cat1_positive_cli_static_and_live_full_validation`, `test_cat2_exploit_cli_static_only_not_shadowed_by_default`, `test_cat2_exploit_live_validation_catches_unprotected_table_when_db_url_passed`, `test_cat4_cli_disposes_engine_on_success_and_exception`, and `kanban/tests/cli/test_db_cli_sec_dbrls_012.py`.

2. **Strict `KANBAN_MIGRATOR_SET_ROLE` Validation & Identifier Quoting (`database/migrations/env.py:L14-L16, L48-L79`; `database/migrations/sqlfile.py:L13, L30-L42`):**
   - Added `MIGRATOR_ROLE_PATTERN = re.compile(r"^[a-z_][a-z0-9_-]{0,62}$")`, `validate_migrator_role()`, and `quote_pg_identifier()` (using `connection.dialect.identifier_preparer.quote_identifier` with escaped double-quote fallback).
   - Invalid roles and SQL injection payloads (including trailing newlines, spaces, semicolons, quotes, uppercase, leading digits/hyphens, or >63 chars) raise `ValueError` fail-closed before any SQL executes.
   - Guarded module-level `alembic.context` access (`getattr(context, "config", None)` and `getattr(context, "_proxy", None)`) so `database.migrations.env` is importable in unit tests while preserving Alembic online/offline execution.
   - Aligned `database/migrations/sqlfile.py` (`ROLE_PATTERN` + `fullmatch` + double-quoted identifier) with the same fail-closed validation and quoting.
   - Verified in `test_cat1_positive_valid_set_role_and_bootstrap_cluster`, `test_cat2_exploit_set_role_sql_injection_rejected_fail_closed`, and `test_cat3_env_mode_parity_static_fallback_and_comments_immunity`.

3. **Prohibit Transaction-Breaking Statements & Silent `EXCEPTION WHEN OTHERS`, Plus Append-Only Forward Migration (`database/migrations/validator.py:L38-L67, L152-L290, L370-L372`; `database/migrations/sql/p6_53_harden_migration_governance_invariants.up.sql`):**
   - Added `_strip_sql_comments_and_literals()`, `_extract_exception_handler_tokens()`, and `_check_migration_sql_safety()` to `validate_migrations_static()`, rejecting `COMMIT;`, `BEGIN;`, `START TRANSACTION;`, `ROLLBACK;`, and `END TRANSACTION;` (both top-level and inside `DO`/`AS` PL/pgSQL blocks) as well as silent `EXCEPTION WHEN OTHERS` blocks lacking `RAISE` or `RETURN`.
   - **Why historical `p6_09_scm_webhooks_and_outbound_bus.up.sql` and `p4_18_oauth_mcp_scoping.up.sql` are preserved unedited under documented legacy exemption sets:**
     - `database/AGENTS.md` strictly forbids editing already-merged `.up.sql` files and mandates append-only forward migrations.
     - `p6_09_scm_webhooks_and_outbound_bus.up.sql:L4-L10` executes `ALTER TYPE link_kind ADD VALUE IF NOT EXISTS 'IMPLEMENTED_IN_PR'` and then references `'IMPLEMENTED_IN_PR'` in `INSERT INTO link_type_matrix` on `L19-L26`. Because `env.py` executes each migration inside `context.begin_transaction()` (`transaction_per_migration=True`), removing `COMMIT; BEGIN;` from `p6_09` would trigger PostgreSQL SQLSTATE `55P04` (`unsafe use of new value "IMPLEMENTED_IN_PR" of enum type link_kind`) and break clean-DB bootstrap from `base`.
     - Accordingly, `LEGACY_TRANSACTION_CONTROL_EXEMPTIONS` (`p6_09_scm_webhooks_and_outbound_bus.up.sql`) and `LEGACY_SILENT_EXCEPTION_EXEMPTIONS` (`p2_03_auth_provider_cards.down.sql`, `p4_18_oauth_mcp_scoping.up.sql`) grandfather only those 3 existing historical files while strictly enforcing the rules on all new migrations (including `p6_53`).
   - Scaffolded append-only forward migration `p6_53_harden_migration_governance_invariants` against `p6_52_restore_agency_agents_reality_checker` via `uv run kanban-ctl db new-migration`, idempotently re-asserting `ENABLE`/`FORCE ROW LEVEL SECURITY`, ownership, and `GRANT`s on all 4 `p6_09` tables (`scm_artifacts`, `scm_webhook_deliveries`, `webhook_subscriptions`, `webhook_deliveries`), re-running `auth_provider_cards` `sort_rank` normalization with explicit `RAISE;`, and asserting `FORCE RLS` catalog bits without `COMMIT`/`BEGIN` or silent `EXCEPTION WHEN OTHERS`.
   - Verified in `test_cat1_positive_valid_plpgsql_and_raise_exceptions_pass_validator`, `test_cat2_exploit_validator_rejects_transaction_control_sql`, `test_cat2_exploit_validator_rejects_silent_exception_when_others`, `test_cat3_env_mode_parity_static_fallback_and_comments_immunity`, `test_cat3_legacy_exemption_sets_are_minimal_and_documented`, `test_cat4_validator_static_edge_cases_and_orm_drift_branches`, and `test_p6_53_harden_migration_governance_invariants_migration_lifecycle`.

4. **Eliminate `/tmp` Lock File Vulnerability in `bootstrap_cluster` (`database/bootstrap/__init__.py:L10, L30-L50`):**
   - Removed `/tmp/.kb_bootstrap_cluster.lock`, `os.open`, and `fcntl.flock` completely.
   - Replaced with cluster-wide PostgreSQL session advisory locking (`SELECT pg_advisory_lock(hashtext($1))` and `finally: SELECT pg_advisory_unlock(hashtext($1))` with key `"kb_bootstrap_cluster"`), covering both `roles.sql` and `extensions.sql`.
   - Verified in `test_cat2_exploit_bootstrap_cluster_immune_to_tmp_symlink_lock_attack`, `test_cat4_concurrency_bootstrap_cluster_advisory_lock_and_unlock_on_error`, and `test_p1_01_baseline.py`.

## Verification Evidence Summary

- **Primary Feature, Catalog, ORM Parity & Migration Lifecycle (`docs/qa/KAN-737/unit-test-results.txt`):**
  - `uv run pytest database/tests/test_sec_dbrls_012.py kanban/tests/cli/test_db_cli_sec_dbrls_012.py database/tests/test_p1_14_rls_catalog.py database/tests/test_p1_17_models.py database/tests/test_migration_consistency_static.py database/tests/test_sqlfile.py database/tests/test_p1_01_baseline.py database/tests/migrations/test_p6_53_harden_migration_governance_invariants_migration.py database/tests/migrations/test_p6_11_git_truststore_and_attestations_migration.py --cov=... --cov-config=/dev/null --cov-report=term-missing -v -W error` -> `61 passed in 9.62s`, `0` warnings; coverage: `database/bootstrap/__init__.py` `100%`, `database/migrations/cli.py` `99%`, `database/migrations/sqlfile.py` `100%`, `database/migrations/validator.py` `99%`, `kanban/cli/db.py` `100%` (`99%` combined).
  - `uv run coverage run --rcfile=/dev/null --source=database/migrations,database/bootstrap -m pytest database/tests/test_sec_dbrls_012.py -q -W error` -> `31 passed in 5.14s`, `database/migrations/env.py` `96%` coverage.
- **Static Gates (`docs/qa/KAN-737/build-check.txt`):**
  - `ruff check .`, `ruff format --check .` (4240 files), `mypy` (1720 files), `lint-imports` (2 kept, 0 broken), `python -m scripts.check_no_dashes --all`, and `kanban-ctl db check-migrations --static-only` (`120` migrations valid, single head `p6_53_harden_migration_governance_invariants`) all exit `0`.
