# KAN-968 Reality Checker Verification Packet (Round 3)

Ticket: `KAN-968` (`[SEC-RBACRLS-001] Harden RLS GUC Helpers, Drop Email Auto-Merge on Workspace Switch, and Fix ERA Triggers`)
Branch: `fix/kan968-r3` (base: `348be2e544aee99a58ff67fe2ef41e95dd935326`)
Migration introduced by KAN-968: `p6_71_harden_rls_gucs_switch_and_era` (revises `p6_70_wire_agent_runtime_secret_role`)
Current single migration head: `p6_72_customizable_rework_breaker_bounds` (chains from `p6_71`)
UI / Screenshots: `N/A - Non-UI Database/RLS Security Ticket` (`docs/qa/KAN-968/ui-specialist-review.md`)
API/Security Review: `docs/qa/KAN-968/api-specialist-review.md` (preserved intact for fresh replacement against merged HEAD using `Reviewed Code Commit: <MERGED_SHA>` convention)

## FIRST: Priority Test File & AST-Verified Case-Level Test Mapping

Primary test file: `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`874` lines on disk)

| Case / Helper Function (AST-Verified) | Lines | What It Verifies Under PG16 / Non-Superuser `kanban_app` (`FORCE RLS`) |
| --- | --- | --- |
| `test_p6_71_harden_rls_gucs_switch_and_era_migration_lifecycle` | `L776-L814` | Full `upgrade -> downgrade -> upgrade` lifecycle from `p6_70` to `p6_71`, captures and asserts exact pre-`p6_71` function ACL parity across `down.sql`, re-upgrades cleanly |
| `_verify_guc_and_scope_helpers` | `L308-L358` | Fail-closed GUC negatives (`NONE`, whitespace, malformed UUIDs -> `NULL`, zero `22P02` cast errors), `app_current_token_scopes` deny-all on `'NONE'` |
| `_verify_scopes_obo_and_system_settings` | `L361-L437` | `app.token_scopes`, OBO (`app.agent_principal_id`), ephemeral project, `AGENT` principal rejection, and `kb_auth.system_settings_{get,upsert}` privilege denial |
| `_verify_workspace_switch` | `L440-L590` | Implicit email auto-merge removed in `kb_auth_switch_workspace`; active `USER` caller, credential-boundary, and non-empty `token_scopes` guards enforced on switch + create |
| `_verify_scope_dominance_and_era_triggers` | `L593-L727` | Direct and group-inherited role-binding scope dominance, `DO`-block cross-workspace `rebuild_effective_access_for_workspace` denial (`CROSS_WORKSPACE`), `SECURITY DEFINER` ERA trigger hardening, and stale cross-workspace `allow_mask` purge on `SERVER_ADMIN` revocation |
| `test_rls_session_forbids_agent_runtime_inheritance_and_guards_snapshots` | `L817-L874` | `RLSSessionFactory._FORBIDDEN_INHERITED_ROLES` rejects `kanban_agent_runtime` inheritance and guards nested savepoint/snapshot hooks |

## First-Step Direct Read List (Exact Disk Line Counts)

1. `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`874` lines) - primary migration/RLS test file.
2. `docs/qa/KAN-968/unit-test-results.txt` (`100` lines) - `test_p6_71` FIRST in `L12-L13`, `28` priority tests `PASSED` (`PYTEST_EXIT=0`), `91` appended session/witness/`rls_prover` tests `PASSED`, `41` `test_sec_dbrls_{006,011,012}` tests `PASSED` (`E2_EXIT=0`), `11` contract tests `PASSED` (`CONTRACTS_EXIT=0`), `COVERAGE_CORE=ctrace` branch coverage (`database/session.py` `94%`, `rls_prover.py` `97%`, `TOTAL` `96%`, literal `EXIT=0` at `L56`).
3. `docs/qa/KAN-968/primary-source-excerpts.md` (`298` lines, `EXCERPT_LINES_CHECKED=243`, `EXCERPT_MISMATCHES=0`) - programmatically extracted 1-indexed verbatim excerpts: test assertions (`test_p6_71` `L308-L336`, `L686-L727`, `L776-L814`), ERA trigger hardening & `allow_mask` purge (`up.sql:L1234-L1250`, `L1726-L1763`, `L2059-L2072`), `app_try_parse_uuid` (`up.sql:L26-L51`), `down.sql` (`L1612-L1630`), `rls_prover.py` (`L1823-L1831`), `database/session.py` (`L187-L196`).
4. `docs/qa/KAN-968/historical-migrations-unchanged.txt` - raw `git log --oneline` and `git diff --stat 047e3fcd91da437fafca33d56774a394000d7dde..HEAD` proving `p6_38/p6_40/p6_45/p6_57/p6_69/p6_70` are unmodified (`0` files modified, `EXIT=0`).
5. `docs/qa/KAN-968/force-rls-catalog.txt` (`47` lines) - raw PG16 `psql` catalog proof: `109` total tables in `public`/`kb_auth`, `107` `FORCE RLS`, only `alembic_version` and `link_type_matrix` non-RLS, and `16` `SECURITY DEFINER` trigger/helper `pg_proc` rows (`prosecdef=t`, `proowner=kanban_migrator`, pinned `proconfig`, all runtime `has_function_privilege` = `f`).
6. `docs/qa/KAN-968/build-check.txt` (`45` lines) - `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `kanban-ctl db check-migrations --static-only` (`139` migrations, single head `p6_72_customizable_rework_breaker_bounds`), all literal `EXIT=0`.
7. `docs/qa/KAN-968/changed-files-manifest.txt` and `docs/qa/KAN-968/manifest-verify.txt` (`sha256sum -c`, `0 FAILED`, `SHA256SUM_EXIT=0`).

## Note on Read-Only QA Gate Environment

Tests ran against an isolated ephemeral `pgvector/pgvector:pg16` container (`kan968r3-pg16`, torn down after run). No live `k.hackedyour.info` / `192.168.1.101` instance was modified.
