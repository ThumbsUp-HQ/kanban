# Verification Packet: KAN-977

Ticket: `KAN-977` - `[SEC-SUPPLY-001] Fix .dockerignore Nested Leaks, Makefile Injection, and Migration Scaffold/Validator Gaps`
Branch: `feat/KAN-977` (base: `58d47096e`)
UI Specialist Gate: `N/A - Non-UI Ticket` (`docs/qa/KAN-977/ui-specialist-review.md`)

## Summary of Changes

1. **`.dockerignore` hardening (preserving required build files):**
   - Added `**/` variants for nested secrets and local artifacts (`**/.env*`, `**/*.pem`, `**/*.key`, `**/keyring.json`, `**/TOOLS.md`, `**/.local`, `**/dist`, `**/build`) while retaining root-anchored `.env*`, `*.pem`, `*.key` required by `tests/deploy/test_dockerfile.py` and `TOOLS.md`/`.local` required by `scripts/tests/test_ci_workflow.py`.
   - Added `cosign.key`, `.secret-scan-baseline.json`, `security/`, `scripts/`, `.forgejo/`, `.github/`, `**/*.p12`, `**/*.pfx`, `**/*.jks`, `**/id_rsa*`, `**/id_ed25519*`, `**/*.kbbak`, `**/*.dump`, `**/*.sqlite*`, `**/.ci-tmp`, `.kb-pgsock`, `coverage.xml`, `.coverage*`, `**/coverage`.
   - Preserved `.npmrc`, `license-allowlist.toml`, `deploy/seccomp/`, `deploy/standalone/`, and re-included `!kanban/web/build` + `!kanban/web/build/**` (imported by `kanban/web/vite.config.ts`).
2. **`Makefile` & Dockerfile hygiene:**
   - Exported `REV`, `MSG`, and `IMAGE` via target-specific `export VAR := $(value VAR)` and passed `"--message=$$MSG" -- "$$REV"` and `-- "$$IMAGE"` in shell recipes with zero shell interpolation.
   - Extended `hadolint` to lint both `Dockerfile` and `deploy/ci/Dockerfile.ci-base`.
   - Rewrote `compose-check` to use `umask 077`, a `mktemp -d` staging directory cleaned up via `trap`, validating both root `docker-compose.yml` and `deploy/compose/docker-compose.yml` without creating placeholder files in repo `deploy/secrets/`.
   - Added `SHELL ["/bin/bash", "-o", "pipefail", "-c"]` (`DL4006`) and `# hadolint ignore=DL3008` in `deploy/ci/Dockerfile.ci-base` (matching `Dockerfile:44-45`), and replaced `USER root` with `USER 0:0` at `Dockerfile:101,114` so `make hadolint` exits `0` across both Dockerfiles.
3. **Migration scaffold, static validator, CLI, and docs (`database/`):**
   - `database/migrations/scaffold.py`: validated explicit and derived table/function identifiers against `^[a-z][a-z0-9_]{0,45}$` (keeping `idx_<table>_workspace_id <= 63` chars), validated `heads[0]` against `MIGRATION_REVISION_PATTERN`, escaped `message`/`rev_id`/`down_revision` via `repr()`, rejected symlinks on output files and parent directories, and added `REVOKE ALL ON TABLE {table} FROM PUBLIC;` alongside `FORCE ROW LEVEL SECURITY` (reconciled with `database/AGENTS.md` Template 1 while preserving `p6_71_harden_rls_gucs_switch_and_era` at line 22).
   - `database/migrations/validator.py`: replaced `out[-20:]` dollar-prefix matching with a token/keyword tail parser covering `DO`, `AS`, `EXECUTE $q$`, and `DO LANGUAGE plpgsql $$` (fixed case-insensitive suffix comparison), handled `E'...'` backslash escapes and double-quoted identifiers, avoided incrementing handler depth on `IF [NOT] EXISTS` and `END IF/LOOP/CASE`, tightened `_HANDLER_RAISE_OR_RETURN_RE` to reject `RAISE NOTICE|INFO|WARNING|LOG|DEBUG`, enforced strict AST import/call allowlisting (`_validate_ast_call`), removed `last_pred_idx == -1` bypass on literal `= NULL`, flagged `SECURITY DEFINER` missing `SET search_path` and `.up.sql` `GRANT ... TO PUBLIC`, reconciled docstrings, and preserved legacy exemptions (`p6_09`, `p2_03`, `p4_18`).
   - `database/migrations/cli.py`: added `--full` / `--require-db` failing closed (exit `2`) when `--db-url` and `DATABASE_URL` are omitted or combined with `--static-only`, and emitted an explicit stderr notice on bare `check-migrations` while keeping `database/tests/test_sec_dbrls_012.py:385` green.
4. **Tests (`database/tests/test_migration_scaffold_and_validator.py`):**
   - Added unit tests covering scaffold hardening, AST safety, lexer edge cases, SQL safety rules, mocked live catalog drift, CLI flags, `.dockerignore` entries, and `Makefile` invariants.

## Turn-1 Primary Source Files

Sum = 345 <= 380 lines:

- `.dockerignore:L1-L59` (59 lines) - nested exclusions, added rules, preserved build inputs
- `Makefile:L25-L84` (60 lines) - exported vars, `--`, dual hadolint, temp-staged `compose-check`
- `Dockerfile:L98-L120` (23 lines) - `USER 0:0` eliminating `DL3066` info findings
- `deploy/ci/Dockerfile.ci-base:L10-L20` (11 lines) - `pipefail` shell and `DL3008` annotation
- `database/migrations/scaffold.py:L212-L265` (54 lines) - escaping, identifier and symlink guards
- `database/migrations/validator.py:L327-L385` (59 lines) - dollar-prefix parser and `E'...'` check
- `database/migrations/cli.py:L88-L125` (38 lines) - `--full`/`--require-db` and static fallback notice
- `database/AGENTS.md:L110-L125` (16 lines) - Template 1 RLS and `REVOKE ALL ... FROM PUBLIC`
- `docs/qa/KAN-977/unit-test-results.txt:L1-L14` (14 lines) - 45 passed, 0 warnings, 98% branch cov
- `docs/qa/KAN-977/build-check.txt:L1-L10` (10 lines) - check-migrations, hadolint, compose, lint, mypy
- `docs/qa/KAN-977/ui-specialist-review.md:L1-L1` (1 line) - literal `N/A - Non-UI Ticket`

## Verification Evidence

- **Unit tests & coverage (`docs/qa/KAN-977/unit-test-results.txt`):** `45 passed in 10.97s`, `-q -W error` (zero warnings), `cli.py` `98%`, `scaffold.py` `100%`, `validator.py` `97%`, `TOTAL` `98%`, `EXIT_CODE=0`.
- **Adjacent regression check (executed outside `unit-test-results.txt`):** `tests/deploy/test_dockerfile.py` + `database/tests/test_sec_dbrls_012.py::test_cat3_env_mode_parity_static_fallback_and_comments_immunity` -> `11 passed, 30 deselected in 1.59s` (`-W error`).
- **Build & static gates (`docs/qa/KAN-977/build-check.txt`):** `check-migrations --static-only` (`138` migrations, head `p6_71_harden_rls_gucs_switch_and_era`), `make hadolint` (both Dockerfiles exit `0`), `make compose-check` (PASS, zero files in repo `deploy/secrets/`), `ruff check .`, `ruff format --check .` (`4945 files already formatted`), `mypy` (`1946 source files`), and `scripts.check_no_dashes --all` all exited `0`.
- **Full diff:** `docs/qa/KAN-977/git-diff.patch` (excludes `docs/qa/`).
- **Note on Makefile variable export:** `export REV := $(value REV)` prevents shell injection (command substitution, semicolons, quotes, backticks); Make's own `$(shell ...)` evaluation on CLI variable assignments remains inherent to GNU Make CLI parsing.
- **Note on coordinator specialist review:** `api-specialist-review.md` is not attached in this worktree (awaited from coordinator if required for `cli.py`).
