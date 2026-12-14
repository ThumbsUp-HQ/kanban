## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/ops/backup_service.py` | `L16-L22, L48-L59, L135-L374, L682-L690, L1197-L1205` | Primary Source |
| `kanban/tests/ops/test_sec_opsio_006.py` | `L1-L535` | Test |

---
# Verification Packet - KAN-805 (SEC-OPSIO-006)

## Scope
Non-UI / Non-API internal operational security fix for CWE-427 arbitrary executable hijacking via `/tmp/pg_bin` fallback and untrusted `PATH` / environment override resolution in `kanban/ops/backup_service.py`:
- `kanban/ops/backup_service.py`
- `kanban/tests/ops/test_sec_opsio_006.py` (new 4-category security test suite)

Specialist reviews (`ui-specialist-review.md` and `api-specialist-review.md`) are marked N/A because no UI or HTTP/MCP API surface was modified.

## Definition of Done Traceability

1. **Remove `tempfile.gettempdir()/pg_bin` Fallback (`kanban/ops/backup_service.py:138-371`)**
   - Removed `tmp_fallback = Path(tempfile.gettempdir()) / "pg_bin" / ...` completely from `resolve_pg_dump_bin` and `resolve_pg_restore_bin`.
   - When canonical/system binaries are absent, resolvers return `CANONICAL_PG_DUMP_PATH` (`/usr/lib/postgresql/16/bin/pg_dump`) or `CANONICAL_PG_RESTORE_PATH` (`/usr/lib/postgresql/16/bin/pg_restore`) so `Path(resolve_pg_dump_bin()).is_file()` evaluates to `False` and `_execute_pg_dump` / `_execute_pg_restore` fail closed with `BackupError` / `RestoreError` without ever resolving or executing `/tmp/pg_bin/*`.

2. **Restrict System Resolution to Root-Owned Non-Temp Paths (`kanban/ops/backup_service.py:51-57,138-203,276-351`)**
   - `_is_trusted_system_binary` rejects non-absolute paths, paths inside `_TEMP_ROOT_PATHS` (`/tmp`, `/var/tmp`, `/dev/shm`) or `tempfile.gettempdir()` (both normalized and resolved variants), symlinks resolving into temp directories or broken targets (`_resolve_system_target`), non-regular files, non-root files (`st_uid != 0`), group/world-writable binaries (`st_mode & 0o022 != 0`), and binaries whose parent or resolved target parent directory is non-root or group/world-writable.
   - `_resolve_pg_binary` checks `CANONICAL_PG_*_PATH`, validated `shutil.which` output, and `_TRUSTED_SYSTEM_BIN_DIRS` (`/usr/bin`, `/usr/local/bin`), skipping poisoned `PATH` entries such as `/tmp/pg_bin`.

3. **Fail-Closed Validation on `KB_PG_DUMP_BIN` / `KB_PG_RESTORE_BIN` Overrides and Launch Errors (`kanban/ops/backup_service.py:206-273,685-687,1200-1202`)**
   - `_validate_pg_override` enforces non-empty non-whitespace paths without null bytes, absolute path, non-symlink (`Path.is_symlink()` and `stat.S_ISLNK`), regular file (`stat.S_ISREG`), owner `0` or `os.geteuid()`, non-group/world-writable mode (`st_mode & 0o022 == 0`), valid real non-symlink parent directory (`_validate_override_parent`), and temp-hijack isolation (`_is_safe_from_temp_hijack` / `_has_private_temp_boundary` requiring an `euid`-owned `0700` ancestor below any temp root, preserving hermetic pytest `tmp_path` fixtures while rejecting unprotected `/tmp/pg_bin/*` overrides).
   - Empty string `""` behaves as unset for deployment parity; invalid explicit overrides raise `BackupError` / `RestoreError` immediately.
   - `_execute_pg_dump` and `_execute_pg_restore` catch `OSError` (including `PermissionError`) and raise `BackupError` / `RestoreError`.

4. **Verification Results**
   - `unit-test-results.txt`:
     - `test_sec_opsio_006.py` + `test_storage_and_url_contracts.py` (`-W error`): 27 passed, 0 failed (`EXIT_CODE=0`). All touched resolver and helper lines (`138-371`, `685-687`, `1200-1202`) in `kanban/ops/backup_service.py` have 100% statement and branch coverage across the suite (overall file coverage across unit/contract tests: 75% when run with `test_storage_and_url_contracts.py`; 100% on touched lines when combined with `test_ops_coverage.py`).
     - `kanban/tests/ops/` unit & security regression suite (`test_sec_opsio_006.py`, `test_ops_coverage.py`, `test_backup_crypto.py`, `test_scheduled_backup.py`, `test_sec_opsio_001.py`, `test_sec_opsio_002.py`, `test_sec_opsio_011.py`, `-W error`): 110 passed, 0 failed (`EXIT_CODE=0`). (Note: `test_backup_restore.py` requires host `postgresql-client-16` binaries and was excluded because this host lacks `pg_dump`/`pg_restore`.)
   - `build-check.txt`: `ruff check .`, `ruff format --check .` (4184 files), `mypy` (1702 source files), `lint-imports` (2 kept, 0 broken), and `scripts.check_no_dashes --all` all exited `0`.
