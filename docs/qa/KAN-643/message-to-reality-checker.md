## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/cli/ctl.py` | `L7-L12, L23-L41` | Primary Source |
| `kanban/cli/ops.py` | `L7-L510` | Primary Source |
| `kanban/standalone/export_service.py` | `L16-L22, L28-L34, L53-L89, L371-L382, L686-L694` | Primary Source |
| `kanban/tests/ops/test_ops_coverage.py` | `L337-L349, L502-L508` | Test |
| `kanban/tests/ops/test_sec_opsio_011.py` | `L1-L917` | Test |

---
# Verification Packet - KAN-643 (SEC-OPSIO-011)

## Scope
Non-UI / Non-API internal CLI and operational security hardening ticket covering:
- `kanban/standalone/export_service.py`
- `kanban/cli/ops.py`
- `kanban/cli/ctl.py`
- `kanban/tests/ops/test_sec_opsio_011.py` (new 4-category security test suite)
- `kanban/tests/ops/test_ops_coverage.py` (chmod 0600 on existing passphrase fixture files)

Specialist reviews (`ui-specialist-review.md` and `api-specialist-review.md`) are marked N/A because no UI or HTTP/MCP API surface was modified.

## Definition of Done Traceability

1. **Database URL Password Redaction (`export_service.py:run_pg_dump`, `cli/ops.py:_handle_restore`)**
   - `kanban/standalone/export_service.py:62-88` (`redact_database_url`): uses `make_url(raw_url).render_as_string(hide_password=True)` for valid SQLAlchemy URLs, falls back to authority userinfo masking for malformed URLs, and masks query/libpq `password=` parameters.
   - `kanban/standalone/export_service.py:373-378` (`run_pg_dump`): catches `(SQLAlchemyError, ValueError, TypeError)` without `exc_info=True` and logs `type(exc).__name__` alongside `redact_database_url(str(url_str))`.
   - `kanban/standalone/export_service.py:689-693`: promotion runbook example uses `TARGET_DATABASE_URL="..." kanban-ctl restore` instead of password-bearing `--target-db-url` in argv.
   - `kanban/cli/ops.py:87-92,315-330,400-431` (`_sanitize_error_text`, `_handle_backup_create`, `_handle_restore`): `_handle_restore` redacts `target_db_url` with `redact_database_url(target_db_url)` before writing to stdout, and both handlers sanitize stderr exception messages.

2. **Reject Password-Bearing `--db-url` / `--target-db-url` in argv**
   - `kanban/cli/ops.py:58-84` (`has_database_url_password`): inspects `make_url(raw_url).password`, query `password=` keys, and malformed authority userinfo (`user:pass@` / `:pass@`).
   - `kanban/cli/ops.py:95-115` (`check_forbidden_secret_args`): rejects `--key`, `--passphrase`, and password-bearing `--db-url` / `--target-db-url` (both `--flag value` and `--flag=value` forms) with exit code `2` and `SECRET_IN_ARGV_FORBIDDEN`.
   - `kanban/cli/ops.py:264-280,283-305,364-397,476-508`: `_resolve_db_url_from_sources` enforces the same check on direct handler calls, adds `--db-url-file` / `--target-db-url-file` (0600 file support), and makes `--target-db-url` optional in argparse so `TARGET_DATABASE_URL` env or `--target-db-url-file` can supply password-bearing URLs safely. Passwordless URLs (e.g. Unix socket peer auth) remain accepted in argv.

3. **Enforce Non-Symlink (`O_NOFOLLOW` + `fstat`) + Mode `0600` on Passphrase Files**
   - `kanban/cli/ops.py:118-203` (`_open_secret_file_nofollow`, `_validate_secret_file_stat`, `_read_bounded_fd`, `_read_strict_secret_file`): rejects symlinks via `Path.is_symlink()` and `os.O_NOFOLLOW | os.O_NONBLOCK` (`ELOOP`), validates `stat.S_ISREG(st.st_mode)` via `os.fstat(fd)`, rejects execute bits (`0o111`), group/other bits (`0o077`), and special mode bits (`0o7000`), accepts only `0o600` or `0o400`, bounds file size to `65536` bytes, and reads from the validated descriptor.
   - `kanban/cli/ops.py:206-262` (`_resolve_fallback_key_source`, `_resolve_key_source`): enforces `_read_strict_secret_file` on both `--passphrase-file` and `KB_BACKUP_PASSPHRASE_FILE` (symlinks and permissive modes always raise `ValueError`).

4. **STOR-06 Keyring Path Default in `kanban/cli/ctl.py`**
   - `kanban/cli/ctl.py:27,35-39` (`load_ctl_keyring`): defaults via `resolve_keyring_path(override=keyring_path)` from `kanban.storage_contracts` (STOR-06), removing the hardcoded `/etc/kanban/keys.json` fallback.

5. **Storage Contracts Parity & Verification**
   - `unit-test-results.txt`:
     - `test_sec_opsio_011.py` + `test_storage_and_url_contracts.py`: 41 passed, 0 failed, 0 warnings (`EXIT_CODE=0`). Coverage: `kanban/cli/ctl.py` 96%, `kanban/cli/ops.py` 98%, `kanban/standalone/export_service.py` 99%, TOTAL 98%.
     - `test_ops_coverage.py` + `test_keyring_permissions.py`: 52 passed, 0 failed (`EXIT_CODE=0`).
   - `build-check.txt`: `ruff check .`, `ruff format --check .`, `mypy` (1700 source files), `lint-imports` (2 kept, 0 broken), and `scripts.check_no_dashes --all` all exited `0`.
