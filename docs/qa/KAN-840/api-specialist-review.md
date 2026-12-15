# API & CLI Contract Forensic Review - KAN-840

Status: APPROVED
Ticket: KAN-840 (`[KB-TRUST-VERIFY-CLI-09] Implement kanban-ctl verify-install Post-Deployment Runtime Security, FORCE RLS, Keyring & SRI Self-Audit CLI`)
Reviewer Role: Backend & Security Architecture Audit (Clean-Room CLI Contract Review)

## 1. CLI Contract & Subcommand Wiring (`kanban/cli/ctl.py`)

- Command: `kanban-ctl verify-install [--mode auto|standalone|slim] [--strict-storage] [--json-out <path|->]`
- Argument Defaults & Validation:
  - `--mode`: restricted by `choices=["auto", "standalone", "slim"]`, defaults to `"auto"`.
  - `--strict-storage`: boolean flag (`action="store_true"`, default `False`), fails `BUNDLE-SRI-STOR` when `audit_storage_persistence(force=True)` yields any `EphemeralStorageFinding`.
  - `--json-out`: `None` prints concise ASCII table (`VerifyInstallReport.format_table()`); `"-"` writes valid JSON (`VerifyInstallReport.to_json()`) exclusively to `stdout` for automation/CI consumers; a file path writes JSON to disk (creating parent directories if needed) and prints the concise table + file path to `stdout`.
- Exit Codes:
  - `0` when all 5 checks evaluate to `PASS` or `SKIP`.
  - `1` when any check evaluates to `FAIL`.
  - `2` on invalid CLI arguments or forbidden argv secrets (`check_forbidden_secret_args`).
- Secret Hygiene: Zero credentials accepted via CLI flags; database DSN errors pass through `redact_database_url()` before reaching `CheckResult.detail`.

## 2. Standalone vs. `runtime-slim` Privilege & `/proc` Audit

- `resolve_install_mode(mode, euid)` (`kanban/ops/verify_install.py:188-218`):
  - Honors explicit `"standalone"` or `"slim"`.
  - Under `"auto"`, checks `KB_DEPLOYMENT_MODE` / `KANBAN_DEPLOYMENT_MODE` (`standalone`, `standalone_embedded_pg` vs `slim`, `runtime-slim`, `production`, `production_multi_container`), then standalone runtime markers (`KB_STANDALONE_STATUS_PATH`, `/run/kanban/standalone_status.json`, `KB_PGDATA_DIR`), and finally `euid == 0`.
- `PROC-UID-65532` (`_check_proc_uid_65532`, lines 283-326):
  - `slim`: asserts effective UID `== 65532`.
  - `standalone`: scans `/proc/[0-9]*/cmdline` (NUL-delimited) for `uvicorn` + `kanban.app:create_app` and parses `/proc/<pid>/status` asserting `Uid: 65532 65532 65532 65532` and `NoNewPrivs: 1`. Fails closed if no live Uvicorn process is found or any matched process diverges.
- `KEYRING-0600` (`_check_keyring_0600`, lines 412-445):
  - UID `0` (or `slim` with `KANBAN_KEYRING_FILE` / `KB_KEYRING_PATH` set): executes `validate_keyring_file_permissions(target)` (regular non-symlink file, mode `0600`/`0400`, safe ancestor chain), asserts non-symlink parent directory with strict mode `0o700`, and loads 32-byte keys via `load_key_material(target)`.
  - Non-root UID (`65532`) in `standalone`: asserts direct `target.open("rb")` raises `PermissionError` (proving `0:0` `0700` `STOR-06` disk isolation) while `load_key_material()` succeeds with valid 32-byte keys.
  - `slim` without `KANBAN_KEYRING_FILE`: verifies `load_key_material()` succeeds from runtime environment with valid 32-byte keys.

## 3. PostgreSQL `FORCE RLS` & Unix-Socket Isolation Audit

- `PG-FORCE-RLS` (`_check_pg_force_rls`, lines 584-628):
  - Executes `_CATALOG_RLS_SQL` against `pg_class` joined to `pg_namespace` (`nspname = 'public' AND relkind IN ('r', 'p') AND relname NOT IN ('alembic_version', 'link_type_matrix')`).
  - Fails closed if 0 tables are returned or any table has `relrowsecurity = false` or `relforcerowsecurity = false`, reporting exact offending table names.
  - Queries `pg_roles` (`_PG_ROLES_SQL`) asserting `kanban_app` exists with `NOT rolsuper AND NOT rolbypassrls`, and (in `standalone` mode) `kanban_migrator` exists with `NOT rolcanlogin`.
- `NET-ZERO-TCP-PG` (`_check_net_zero_tcp_pg`, lines 646-710):
  - Skipped (`status="SKIP"`) in `slim` mode where PostgreSQL is external over `data_net`.
  - In `standalone` mode, parses `/proc/net/tcp` and `/proc/net/tcp6` in pure Python (no `ss` or `netstat` dependency) verifying zero `0A` (`TCP_LISTEN`) sockets on hex port `:1538` (decimal `5432`), and asserts `SHOW listen_addresses` equals `''`.

## 4. Static Asset SRI & Storage Persistence (`BUNDLE-SRI-STOR`)

- `_check_bundle_sri_stor` (lines 806-864):
  - Computes `get_build_info()` and verifies every SHA-384 entry in `KB_WEB_DIST/sri-manifest.json` using constant-time `hmac.compare_digest` after path-traversal and symlink checks (`_verify_single_sri_entry`, lines 726-759).
  - Runs `audit_storage_persistence(force=True)` and includes all `EphemeralStorageFinding` entries in `storage_findings`; fails when `--strict-storage` is set and findings are non-empty.

## 5. Verification Verdict

- Unit/CLI test coverage: `96%` on `kanban/ops/verify_install.py` and `96%` on `kanban/cli/ctl.py` (`33 passed` with `-W error`, plus `43 passed` across util and CLI suites).
- Static checks (`ruff`, `mypy`, `lint-imports`, `check_no_dashes`, `check_docs_taxonomy`, `check-migrations`): all exited `0`.

Status: APPROVED
