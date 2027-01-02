# Verification Packet: KAN-977

Ticket: `KAN-977` - `[SEC-SUPPLY-001] Fix .dockerignore Nested Leaks, Makefile Injection, and Migration Scaffold/Validator Gaps`
Branch: `fix/kan977-drift` (refreshed on `main` tip `348be2e544aee99a58ff67fe2ef41e95dd935326`)
Environment: Read-only QA gate environment (all evidence pre-captured in `docs/qa/KAN-977/`)
UI Specialist Gate: `N/A - Non-UI Ticket` (`docs/qa/KAN-977/ui-specialist-review.md`)
Screenshots: `screenshots/ = N/A - Non-UI Ticket`
API / Security Specialist Review: Preserved intact at `docs/qa/KAN-977/api-specialist-review.md` for fresh replacement against merged HEAD.

## First-Step Direct Read List (Exact Disk Line Counts)

Read these compact primary proof artifacts first (399 lines across evidence files):

- `docs/qa/KAN-977/primary-source-excerpts.md` (236 lines) - 1-indexed excerpts from all 8 changed source files (`EXCERPT_MISMATCHES=0`)
- `docs/qa/KAN-977/unit-test-results.txt` (79 lines) - `56 passed in 21.45s`, `-v -W error`, `COVERAGE_CORE=ctrace` branch coverage `98%`, `EXIT=0`
- `docs/qa/KAN-977/build-check.txt` (51 lines) - `make check` 7/7 (`STEP_EXIT=0`), `make hadolint` (`STEP_EXIT=0`), `make compose-check` (`STEP_EXIT=0`), `EXIT=0`
- `docs/qa/KAN-977/api-specialist-review.md` (32 lines) - preserved prior specialist review (flagged for fresh replacement against merged HEAD)
- `docs/qa/KAN-977/ui-specialist-review.md` (1 line) - literal `N/A - Non-UI Ticket`
- `docs/qa/KAN-977/changed-files-manifest.txt` (16 lines) - SHA-256 digests of all 9 target/test files + 7 QA packet files

Full source files (exact disk line counts for direct spot-checking):

- `.dockerignore` (59 lines)
- `Makefile` (84 lines)
- `Dockerfile` (163 lines)
- `deploy/ci/Dockerfile.ci-base` (52 lines)
- `database/migrations/cli.py` (247 lines)
- `database/migrations/scaffold.py` (390 lines)
- `database/migrations/validator.py` (751 lines)
- `database/AGENTS.md` (174 lines)
- `database/tests/test_migration_scaffold_and_validator.py` (722 lines)

## AST-Verified Case-Level Test Mapping

Target test suite: `database/tests/test_migration_scaffold_and_validator.py` (722 lines, exact AST ranges verified):

| Test Function | Exact Range | DoD / Security Invariant Covered |
| :--- | :--- | :--- |
| `test_scaffold_rejects_bad_identifiers_and_enforces_length` | `L85-L132` | `IDENTIFIER_PATTERN` enforcement on explicit/derived table & function names (`idx_<table>_workspace_id <= 63` bytes) |
| `test_scaffold_escapes_docstring_breakout_and_quotes` | `L135-L153` | `repr()`-backed escaping preventing `"""` docstring breakouts and Python injection |
| `test_scaffold_rejects_bad_head_multiple_heads_existing_and_symlinks` | `L156-L193` | `MIGRATION_REVISION_PATTERN` head check, single-head requirement, existing-file & symlink rejection |
| `test_scaffold_templates_isolated_and_func_default_names` | `L196-L223` | Template 1 RLS + `REVOKE ALL ON TABLE ... FROM PUBLIC;` and default function naming |
| `test_validator_report_serialization_and_static_errors` | `L231-L271` | Static migration validation report serialization and error surfacing |
| `test_validator_ast_rejects_unsafe_imports_aliases_and_calls` | `L274-L310` | Strict AST import/call allowlisting (`execute_sql_file` literal string only, no `op.execute`/`eval`/`exec`) |
| `test_validator_lexer_handles_escapes_identifiers_and_dollar_blocks` | `L313-L347` | SQL lexer `E'...'` backslash escapes, double-quoted identifiers, recursive dollar-quoted blocks (`DO`, `AS`, `EXECUTE $q$`) |
| `test_validator_sql_safety_tx_exception_and_null_rules` | `L350-L402` | PL/pgSQL `EXCEPTION WHEN OTHERS` depth tracking (`IF [NOT] EXISTS`, `END IF/LOOP/CASE`), log-only `RAISE` rejection, `= NULL` bypass fix |
| `test_validator_sql_safety_secdef_grants_and_exemptions` | `L405-L455` | `SECURITY DEFINER` missing `SET search_path`, `.up.sql` `GRANT ... TO PUBLIC`, legacy exemptions (`p6_09`, `p2_03`, `p4_18`) |
| `test_cli_new_migration_and_check_migrations_flags` | `L501-L649` | `--full` / `--require-db` fail-closed exit `2` with `--static-only` or missing DB URL, bare static fallback stderr notice |
| `test_dockerignore_hardening_and_required_build_files` | `L657-L700` | Nested `**/` secret/artifact exclusions, preserved `.npmrc`/`license-allowlist.toml`/`!kanban/web/build` |
| `test_makefile_uses_env_export_and_temp_compose_staging` | `L703-L722` | Target-scoped `export VAR := $(value VAR)`, `--` separators, temp-staged `compose-check` |

## Drift Check Summary

- All 8 KAN-977 implementation files and `database/tests/test_migration_scaffold_and_validator.py` remain intact on `348be2e544aee99a58ff67fe2ef41e95dd935326`.
- Only upstream drift since original landing: `openssh-client` was added to `deploy/ci/Dockerfile.ci-base` line 25 (no impact on KAN-977 `SHELL pipefail` / `DL3008` hardening at lines 10-20), and repository migration head advanced cleanly from `p6_71` (138 migrations) to `p6_72_customizable_rework_breaker_bounds` (139 migrations).

## Summary of Verified Changes

1. **`.dockerignore` hardening:** Nested `**/` exclusions for secrets, keys, backups, databases, CI scripts, and local tooling while preserving root-anchored rules and build-required files (`.npmrc`, `license-allowlist.toml`, `deploy/seccomp/`, `deploy/standalone/`, `!kanban/web/build`).
2. **`Makefile` & Dockerfile hygiene:** Target-scoped `export VAR := $(value VAR)` for `REV`, `MSG`, `IMAGE` with `"--message=$$MSG" -- "$$REV"` and `-- "$$IMAGE"`; SHA-256-pinned `hadolint` across both `Dockerfile` and `deploy/ci/Dockerfile.ci-base`; `umask 077` `mktemp -d` `compose-check` with `trap` cleanup leaving repo `deploy/secrets/` untouched; `USER 0:0` in `Dockerfile:101,114` and `SHELL ["/bin/bash", "-o", "pipefail", "-c"]` + `# hadolint ignore=DL3008` in `deploy/ci/Dockerfile.ci-base`.
3. **Migration scaffold, validator, CLI, and docs (`database/`):** Identifier/head/symlink guards and `repr()` escaping in `scaffold.py`; Template 1 `REVOKE ALL ON TABLE {table} FROM PUBLIC;` reconciled in `database/AGENTS.md`; AST allowlisting, lexer hardening, PL/pgSQL exception depth, `SECURITY DEFINER`, `GRANT ... TO PUBLIC`, and `= NULL` rules in `validator.py`; fail-closed `--full`/`--require-db` and static fallback notice in `cli.py`.

## Fresh Verification Evidence

- **Unit tests & branch coverage (`docs/qa/KAN-977/unit-test-results.txt`):** `KB_TEST_SKIP_PG_CHECK=1 COVERAGE_CORE=ctrace uv run pytest database/tests/test_migration_consistency_static.py database/tests/test_migration_scaffold_and_validator.py scripts/tests/test_ci_workflow.py tests/deploy/test_dockerfile.py database/tests/test_sec_dbrls_012.py::test_cat3_env_mode_parity_static_fallback_and_comments_immunity -v -W error` -> `56 passed in 21.45s`, `0` warnings, `cli.py` `98%`, `scaffold.py` `100%`, `validator.py` `97%`, `TOTAL` `98%`, `EXIT=0`.
- **Full `make check` 7/7 + extras (`docs/qa/KAN-977/build-check.txt`):** `ruff check .` (`STEP_EXIT=0`), `ruff format --check .` (`5109 files already formatted`, `STEP_EXIT=0`), `mypy` (`1963 source files`, `STEP_EXIT=0`), `lint-imports` (`2 kept, 0 broken`, `STEP_EXIT=0`), `check_no_dashes --all` (`STEP_EXIT=0`), `check_docs_taxonomy` (`STEP_EXIT=0`), `check-migrations --static-only` (`139 migrations valid. Single head: p6_72_customizable_rework_breaker_bounds`, `STEP_EXIT=0`), `make hadolint` (both Dockerfiles, `STEP_EXIT=0`), `make compose-check` (`PASS`, `STEP_EXIT=0`), overall `EXIT=0`.
- **Diff artifact:** `docs/qa/KAN-977/git-diff.patch` (1767 lines, excludes `docs/qa/`, captures all 9 KAN-977 files at HEAD).
- **Note on `Makefile` variable export:** `export REV := $(value REV)` prevents shell command/argument injection; GNU Make's own `$(shell ...)` evaluation on CLI variable assignments remains inherent to GNU Make CLI parsing.
