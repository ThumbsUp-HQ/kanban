## Turn-1 Primary Source Files

| File | Symbol / Scope | Exact Line Range | Purpose |
| :--- | :--- | :--- | :--- |
| `kanban/ops/verify_install.py` | Constants, `CheckResult`, `PgAuditSnapshot`, `VerifyInstallReport` | `1-185` | Core dataclasses, JSON/ASCII table formatters, and SQL/proc constants |
| `kanban/ops/verify_install.py` | `resolve_install_mode`, `_check_proc_uid_65532`, `_inspect_proc_uvicorn_pids` | `188-326` | Standalone vs `slim` auto-detection and `/proc` UID 65532 + `NoNewPrivs: 1` check |
| `kanban/ops/verify_install.py` | `_check_keyring_isolated_nonroot`, `_check_keyring_file_mode`, `_check_keyring_0600` | `329-445` | `KEYRING-0600` permissions, `0700` parent check, and UID 65532 `PermissionError` isolation proof |
| `kanban/ops/verify_install.py` | `_read_keyring_app_password`, `_resolve_db_url`, `_fetch_pg_audit_snapshot`, `_load_pg_snapshot_sync` | `448-558` | Async PostgreSQL catalog/role/`listen_addresses` fetcher and DSN resolution |
| `kanban/ops/verify_install.py` | `_validate_pg_roles`, `_check_pg_force_rls`, `_find_pg_tcp_listeners`, `_check_net_zero_tcp_pg` | `561-710` | `PG-FORCE-RLS` catalog/role audit and pure-Python `/proc/net/tcp*` `:1538` listener check |
| `kanban/ops/verify_install.py` | `_resolve_web_dist_dir`, `_verify_single_sri_entry`, `_verify_sri_manifest`, `_check_bundle_sri_stor` | `713-864` | `BUNDLE-SRI-STOR` `sri-manifest.json` SHA-384 verification and `audit_storage_persistence(force=True)` |
| `kanban/ops/verify_install.py` | `run_install_verification` | `867-940` | Public entry point orchestrating all 5 checks and computing `VerifyInstallReport` |
| `kanban/cli/ctl.py` | `_handle_verify_install`, `register_verify_install_subparser`, `main` | `43-127` | Registers `kanban-ctl verify-install [--mode auto\|standalone\|slim] [--strict-storage] [--json-out <path\|->]` |
| `kanban/tests/util/test_verify_install.py` | Positive, negative, boundary, and branch coverage suite | `1-934` | All 4 mandatory ticket test cases plus edge/error/SQL-mock coverage (`96%` coverage) |

---

# Reality-Checker Forensic Verification Packet - KAN-840

## Definition of Done Traceability

1. **File Existence & Implementation (`kanban/ops/verify_install.py`, `kanban/cli/ctl.py`):**
   - Implemented `run_install_verification(*, mode="auto", strict_storage=False, ...)` executing all 5 checks: `PROC-UID-65532`, `KEYRING-0600`, `PG-FORCE-RLS`, `NET-ZERO-TCP-PG`, and `BUNDLE-SRI-STOR`.
   - Wired `kanban-ctl verify-install [--mode auto|standalone|slim] [--strict-storage] [--json-out <path|->]` in `kanban/cli/ctl.py`, returning exit code `0` on pass and `1` on any check failure.
2. **Unit Tests Implemented & Passing (`kanban/tests/util/test_verify_install.py`):**
   - Raw test output in `docs/qa/KAN-840/unit-test-results.txt`: `33 passed in 4.71s` (`-W error`) across `test_verify_install.py` and `scripts/tests/test_ci_workflow.py` with `96%` coverage on `kanban/ops/verify_install.py` and `96%` on `kanban/cli/ctl.py`, plus `43 passed in 2.29s` across `kanban/tests/util/` and non-DB `kanban/tests/cli/` tests.
   - Covers positive JSON CLI output (`--json-out -`), 1-byte tampered `.js` asset SRI failure, `:1538` (`0A` LISTEN) `/proc/net/tcp*` failure, `relforcerowsecurity = false` and `kanban_app` `rolbypassrls = true` failures, standalone UID `0` vs UID `65532` `PermissionError` keyring isolation, and `--strict-storage` ephemeral mount failure.
3. **Build / Type / Lint Clean (`docs/qa/KAN-840/build-check.txt`):**
   - `ruff check .`, `ruff format --check .`, `mypy` (1769 source files), `lint-imports` (2/2 contracts kept), `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, and `database.migrations.cli check-migrations --static-only` all exited `0`.
4. **Forensic Proof Packet (`docs/qa/KAN-840/`):**
   - `git-diff.patch`: clean unified diff of `kanban/ops/verify_install.py`, `kanban/cli/ctl.py`, and `kanban/tests/util/test_verify_install.py` against `843746d3`.
   - `unit-test-results.txt`: verbatim pytest and coverage output.
   - `build-check.txt`: verbatim static check output.
   - `contract-sample.json`: raw JSON output produced by `kanban-ctl verify-install --json-out -`.
   - `api-specialist-review.md`: `Status: APPROVED` architectural and CLI contract audit.
   - `ui-specialist-review.md`: `N/A - Non-UI Operator CLI Subcommand Ticket`.
   - `changed-files-manifest.txt`: `sha256sum` manifest verified via `sha256sum -c`.
