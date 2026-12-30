# Security & Supply-Chain Specialist Audit: KAN-977 (`[SEC-SUPPLY-001]` Fix `.dockerignore` Nested Leaks, `Makefile` Injection, and Migration Scaffold/Validator Gaps)

- **Branch Commit Audited**: `0bff19e0e435b73f702d18eb65f6353b24933d83 (feat/KAN-977 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-977/changed-files-manifest.txt)`
- **Reviewer**: Security Engineer (Native Read-Only Subagent)
- **Verdict**: `APPROVED`

## 1. Security & Supply-Chain Invariants Verified

1. **Docker Build Context Secret & Artifact Exclusion (`.dockerignore:1-59`)**:
   - Excludes nested secrets, keystores, backups, databases, CI scripts, and local tooling (`**/.env*`, `**/*.pem`, `**/*.key`, `cosign.key`, `**/*.p12`, `**/*.pfx`, `**/*.jks`, `**/id_rsa*`, `**/id_ed25519*`, `**/keyring.json`, `**/*.kbbak`, `**/*.dump`, `**/*.sqlite*`, `**/TOOLS.md`, `**/.local`, `security/`, `scripts/`, `.forgejo/`, `.github/`, `.secret-scan-baseline.json`, `**/.ci-tmp`, `.kb-pgsock`, `coverage.xml`, `.coverage*`, `**/coverage`, `**/dist`, `**/build`) while retaining root-anchored rules expected by existing tests.
   - Preserves build-required files (`.npmrc`, `license-allowlist.toml`, `deploy/seccomp/`, `deploy/standalone/`) and explicitly re-includes `!kanban/web/build` and `!kanban/web/build/**` for Vite build plugins.
2. **`Makefile` Shell-Injection Elimination, Dual `hadolint` & Hermetic `compose-check` (`Makefile:25-84`, `Dockerfile:98-120`, `deploy/ci/Dockerfile.ci-base:10-20`)**:
   - Replaces raw `$(REV)`, `"$(MSG)"`, and `"$(IMAGE)"` recipe expansions with target-scoped `export VAR := $(value VAR)` environment variables passed as `"--message=$$MSG" -- "$$REV"` and `-- "$$IMAGE"`, eliminating shell command/argument injection in recipe execution.
   - Runs SHA-256-pinned `hadolint` against both `Dockerfile` (`USER 0:0` on intermediate setup steps before dropping to `65532:65532` and `10001:10001`) and `deploy/ci/Dockerfile.ci-base` (`SHELL ["/bin/bash", "-o", "pipefail", "-c"]` + `# hadolint ignore=DL3008`).
   - Stages `compose-check` inside an isolated `umask 077` `mktemp -d` directory cleaned via `trap 'rm -rf "$$staging"' EXIT`, validating both `docker-compose.yml` and `deploy/compose/docker-compose.yml` (`--profile sandbox config --quiet`) plus `scripts.check_compose_networks --check-exporters` without writing placeholder files into the repository's `deploy/secrets/` tree.
3. **Migration Scaffold Code-Injection, Identifier & Symlink Hardening (`database/migrations/scaffold.py:20-25, 80-88, 155-390`, `database/AGENTS.md:22, 75-125`)**:
   - Enforces `IDENTIFIER_PATTERN = ^[a-z][a-z0-9_]{0,45}$` on explicit and `rev_id`-derived table/function names (guaranteeing `idx_<table>_workspace_id <= 63` bytes and blocking SQL identifier injection) and validates the current single Alembic head against `MIGRATION_REVISION_PATTERN`.
   - Escapes `message`, `rev_id`, `down_revision`, and SQL filenames via `repr()`-backed `_escape_docstring_text` / `_double_quoted_repr`, preventing `"""` docstring breakouts and Python code injection.
   - Rejects symlinks (including dangling symlinks via `Path.is_symlink()`) across all migration/test target directories and output files, and emits `REVOKE ALL ON TABLE {table} FROM PUBLIC;` alongside `FORCE ROW LEVEL SECURITY` in Template 1 (reconciled in `database/AGENTS.md` while keeping head `p6_71_harden_rls_gucs_switch_and_era` intact).
4. **Static SQL/AST Migration Validator & Fail-Closed CLI (`database/migrations/validator.py:53-567`, `database/migrations/cli.py:86-218`)**:
   - Enforces strict AST import allowlisting (`__future__.annotations`, `collections.abc.Sequence`, `database.migrations.sqlfile.execute_sql_file` with zero aliasing or relative imports) and single-literal-string `execute_sql_file("...")` call validation while rejecting `op.execute` and dynamic `eval`/`exec`/`__import__`/`compile`/`open` calls.
   - Hardens the SQL lexer for `E'...'` backslash escapes, double-quoted identifiers, and recursive dollar-quoted code blocks (`DO`, `AS`, `EXECUTE $q$`, `DO LANGUAGE plpgsql $$`).
   - Fixes PL/pgSQL `EXCEPTION WHEN OTHERS` depth tracking (`IF [NOT] EXISTS` and `END IF/LOOP/CASE`), rejects log-only `RAISE NOTICE|INFO|WARNING|LOG|DEBUG` handlers, closes the `last_pred_idx == -1` `= NULL` bypass, and flags `SECURITY DEFINER` statements missing `SET search_path` as well as `.up.sql` `GRANT ... TO PUBLIC` statements.
   - Adds `--full` / `--require-db` to `check-migrations`, failing closed with exit status `2` when combined with `--static-only` or when `--db-url` / `DATABASE_URL` is absent, and emits a clear stderr notice on bare static fallback.

## 2. Test, Coverage, Static Gate & Citation Verification

- **Unit Tests & Coverage (`docs/qa/KAN-977/unit-test-results.txt`)**: Pure unfiltered `uv run pytest database/tests/test_migration_consistency_static.py database/tests/test_migration_scaffold_and_validator.py scripts/tests/test_ci_workflow.py -q -W error` passed (`45 passed in 10.97s`, `0` warnings) with per-file branch coverage `cli.py` `98%`, `scaffold.py` `100%`, `validator.py` `97%` (`TOTAL` `98%`, all `>= 95%`).
- **Build & Static Gates (`docs/qa/KAN-977/build-check.txt`)**: `check-migrations --static-only` (`138` migrations valid, head `p6_71_harden_rls_gucs_switch_and_era`), `make hadolint`, `make compose-check`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, and `uv run python -m scripts.check_no_dashes --all` all exited `0`.
- **Turn-1 Citations (`docs/qa/KAN-977/message-to-reality-checker.md`)**: `345 <= 380` lines across all cited files, with every `Lstart-Lend` verified within actual file line counts.

**Final Security Verdict**: `APPROVED`
