# KAN-968 Reality Checker Verification Packet (Round 5)

Ticket: `KAN-968` (`[SEC-RBACRLS-001] Harden RLS GUC Helpers, Drop Email Auto-Merge on Workspace Switch, and Fix ERA Triggers`)
Branch: `fix/kan968-r3` (based on `348be2e544aee99a58ff67fe2ef41e95dd935326`)
Migration introduced by KAN-968: `p6_71_harden_rls_gucs_switch_and_era` (revises `p6_70_wire_agent_runtime_secret_role`)
Current single migration head on `main`: `p6_72_customizable_rework_breaker_bounds` (`database/AGENTS.md:22` updated from `p6_71` to `p6_72` by later ticket `KAN-983`, chaining directly from `p6_71`)
UI / Screenshots: `N/A - Non-UI Database/RLS Security Ticket` (`docs/qa/KAN-968/ui-specialist-review.md`)
API/Security Review: `docs/qa/KAN-968/api-specialist-review.md` (preserved intact for fresh replacement against merged HEAD using `Reviewed Code Commit: <MERGED_SHA>` convention)

## FIRST: Priority Test File & AST-Verified Case-Level Test Mapping

Primary test file: `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`947` lines on disk)

| Case / Helper Function (AST-Verified) | Lines | What It Verifies Under PG16 / Non-Superuser `kanban_app` (`FORCE RLS`) |
| --- | --- | --- |
| `test_p6_71_harden_rls_gucs_switch_and_era_migration_lifecycle` | `L783-L821` | Full `upgrade -> downgrade -> upgrade` lifecycle from `p6_70` to `p6_71`, captures and asserts exact pre-`p6_71` function ACL parity across `down.sql`, re-upgrades cleanly |
| `_verify_guc_and_scope_helpers` | `L309-L359` | Fail-closed GUC negatives (`NONE`, whitespace, malformed UUIDs -> `NULL`, zero `22P02` cast errors), `app_current_token_scopes` deny-all on `'NONE'` |
| `_verify_scopes_obo_and_system_settings` | `L362-L438` | `app.token_scopes`, OBO (`app.agent_principal_id`), ephemeral project, `AGENT` principal rejection, and `kb_auth.system_settings_{get,upsert}` privilege denial |
| `_verify_workspace_switch` | `L441-L591` | Implicit email auto-merge removed in `kb_auth_switch_workspace`; active `USER` caller, credential-boundary, and non-empty `token_scopes` guards enforced on switch + create |
| `_verify_scope_dominance_and_era_triggers` | `L594-L734` | Direct and group-inherited role-binding scope dominance, `DO`-block cross-workspace `rebuild_effective_access_for_workspace` denial (`CROSS_WORKSPACE`), `SECURITY DEFINER` ERA trigger hardening, and `SERVER_ADMIN` revocation executed under `SET LOCAL ROLE kanban_app` purging stale cross-workspace `allow_mask` to `0` |
| `test_rls_session_forbids_agent_runtime_inheritance_and_guards_snapshots` | `L824-L887` | `RLSSessionFactory._FORBIDDEN_INHERITED_ROLES` rejects `kanban_agent_runtime` inheritance, top-level rollback no-op, `factory.engine`, and defensive snapshot guards |
| `test_rls_managed_session_rollback_and_unbound_guards` | `L900-L947` | Managed `RLSSessionFactory.session` rejects unbound begin (`UnboundRLSSessionError`), handles `None` connection callback, rolls back on exception in-transaction, and commits cleanly |

## First-Step Direct Read List (Exact Disk Line Counts)

1. `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`947` lines) - primary migration/RLS test file (revocation executed under `SET LOCAL ROLE kanban_app`).
2. `docs/qa/KAN-968/unit-test-results.txt` (`225` lines, single Round-5 container `kan968r5-pg16`, torn down after) - `test_p6_71` FIRST, `29` priority tests `PASSED` (`P1_EXIT=0` L43), branch coverage (`COVERAGE_CORE=ctrace`, `-W error`: `database/rls/catalog_inspector.py` `97%`, `database/session.py` `99%`, `kanban/security/lemmas/rls_prover.py` `97%`, `TOTAL` `97%`, `COV_EXIT=0` L53), `kanban-ctl lemmas verify --include-rls --require-equivalence-probes` (`39/39 PROVEN`, `50/50` canaries killed, `2048` DRT samples, `0` mismatches, `LEMMAS_EXIT=0` L62), `test_storage_and_url_contracts.py` (`11 passed in 50.04s`, `CONTRACTS_EXIT=0` L88), `132` appended session/witness/`rls_prover`/`sec_dbrls` tests (`P2_EXIT=0` L224, `EXIT=0` L225).
3. `docs/qa/KAN-968/primary-source-excerpts.md` (`311` lines, `EXCERPT_LINES_CHECKED=256`, `EXCERPT_MISMATCHES=0`) - programmatically extracted 1-indexed verbatim excerpts: `test_p6_71` (`L308-L336`, `L686-L740`, `L789-L827`), ERA trigger hardening & `allow_mask` purge (`up.sql:L1234-L1250`, `L1726-L1763`, `L2059-L2072`), `app_try_parse_uuid` (`up.sql:L26-L51`), `down.sql` (`L1612-L1630`), `rls_prover.py` (`L1823-L1831`), `database/session.py` (`L187-L196`).
4. `docs/qa/KAN-968/historical-migrations-unchanged.txt` - raw `git log --oneline` and `git diff --stat 047e3fcd91da437fafca33d56774a394000d7dde..HEAD` proving `p6_38/p6_40/p6_45/p6_57/p6_69/p6_70` are unmodified (`0` files modified, `EXIT=0`).
5. `docs/qa/KAN-968/force-rls-catalog.txt` (`47` lines) - raw PG16 `psql` catalog proof: `109` total tables in `public`/`kb_auth`, `107` `FORCE RLS`, only `alembic_version` and `link_type_matrix` non-RLS, and `16` `SECURITY DEFINER` trigger/helper `pg_proc` rows (`prosecdef=t`, `proowner=kanban_migrator`, pinned `proconfig`, all runtime `has_function_privilege` = `f`).
6. `docs/qa/KAN-968/build-check.txt` - full `make check` (`7/7` checks incl. `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, `check-migrations --static-only`: `139` migrations, single head `p6_72_customizable_rework_breaker_bounds`), literal `EXIT=0`.
7. `docs/qa/KAN-968/changed-files-manifest.txt` (`22` entries) and `docs/qa/KAN-968/manifest-verify.txt` (`sha256sum -c`: `22/22 OK`, `FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).

## Note on Read-Only QA Gate Environment

All Round-5 tests, branch coverage, `lemmas verify`, and contract tests ran against a single isolated ephemeral `pgvector/pgvector:pg16` container (`kan968r5-pg16`, torn down after run). No live `k.hackedyour.info` / `192.168.1.101` instance was modified.
