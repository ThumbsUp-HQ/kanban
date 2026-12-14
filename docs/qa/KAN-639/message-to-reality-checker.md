## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/ops/backup_service.py` | `L38-L44, L57-L63, L511-L603, L804-L810, L816-L827, L1085-L1248` | Primary Source |
| `kanban/ops/compose_export.py` | `L7-L20, L463-L545, L562-L568` | Primary Source |
| `kanban/tests/ops/test_backup_restore.py` | `L472-L478` | Test |
| `kanban/tests/ops/test_compose_export.py` | `L2-L13, L23-L31, L43-L49, L204-L230` | Test |
| `kanban/tests/ops/test_ops_coverage.py` | `L11-L17, L167-L223, L328-L357, L759-L766` | Test |
| `kanban/tests/ops/test_sec_opsio_007.py` | `L1-L1001` | Test |

---
# Verification Packet - KAN-639 (SEC-OPSIO-007)

## Scope
Non-UI / Non-API internal operational security fix for CWE-320 silent regeneration of `MASTER_KEK` / `KB_AUTH_PEPPER`, unvalidated keyring overwrite on backup/restore/export, and non-atomic secret file creation:
- `kanban/ops/backup_service.py` (KAN-805 `resolve_pg_dump_bin` / `resolve_pg_restore_bin` kept 100% intact)
- `kanban/ops/compose_export.py`
- `kanban/tests/ops/test_sec_opsio_007.py` (new 4-category security test suite)
- Superseded legacy test fixtures/assertions updated per coordinator approval (#85):
  - `kanban/tests/ops/test_compose_export.py`
  - `kanban/tests/ops/test_ops_coverage.py`
  - `kanban/tests/ops/test_backup_restore.py`

Specialist reviews (`ui-specialist-review.md` and `api-specialist-review.md`) are marked N/A because no UI or HTTP/MCP API surface was modified.

## Definition of Done Traceability

1. **Fail-Closed Keyring Carryover via `load_key_material()` (`kanban/ops/backup_service.py:514-580,807`, `kanban/ops/compose_export.py:466-480,525-533`)**
   - `_read_secrets_carryover` loads `keyring_path` strictly via `kanban.security.keys.load_key_material(keyring_file=keyring_path)` and raises `BackupError` fail-closed whenever `include_secrets=True` carryover cannot be loaded and validated as 32-byte keys (never silently minting random 32-byte keys).
   - When `keyring_path` (or `KANBAN_KEYRING_FILE`/`KB_KEYRING_PATH`) fails specifically with `PermissionError` (PID-1 hardened `0700`/`0000` `secrets/` directory for standalone `OpsSocketServer` workers) or when `keyring_path is None` with no keyring env path configured, `_read_validated_env_carryover()` validates `KB_MASTER_KEK_B64`/`KANBAN_MASTER_KEK` and `KB_AUTH_PEPPER_B64`/`KANBAN_AUTH_PEPPER` as exact 32-byte base64url keys via `_validate_b64url_32_secret`, failing closed with `BackupError` if either is missing, empty, or malformed.
   - `create_backup` evaluates `_read_secrets_carryover(keyring_path)` before invoking `_inspect_db_metadata` or `pg_dump` when `include_secrets=True`.
   - `_load_standalone_keyring` and `export_production_bundle` load explicit `keyring_path` strictly via `load_key_material(keyring_file=keyring_path)` and raise `ValueError` fail-closed on missing, unreadable, non-0600/0400, symlinked, or malformed keyrings before creating `out_dir` artifacts, while fresh exports invoked with `keyring_path=None` continue generating fresh 32-byte CSPRNG keys.

2. **Pre-Write Validation of `secrets_carryover.json` in `_restore_secrets` (`kanban/ops/backup_service.py:1102-1246`)**
   - `_read_carryover_secrets_file` (`_open_carryover_fd` + `_read_carryover_bytes_from_fd` + `_validate_carryover_b64_key`) opens `secrets_carryover.json` with `O_RDONLY | O_NOFOLLOW`, validates `S_ISREG` and `<= 65536` bytes, parses JSON object, and validates both `MASTER_KEK` and `KB_AUTH_PEPPER` decode as exact 32-byte base64url keys (raising `RestoreError` on any missing, empty, whitespace, invalid base64, or wrong-length key) strictly before touching `target_keyring_path` or its parent directory.
   - Missing `secrets_carryover.json` (`ENOENT`) or `target_keyring_path=None` continues returning `False` cleanly.

3. **Atomic `0600` Secret File Creation from Birth (`kanban/ops/backup_service.py:582-599,819-825,1083-1100`, `kanban/ops/compose_export.py:483-516,563`)**
   - `_write_private_file_exclusive` creates `secrets_carryover.json` in `work_dir` and `tmp_keyring` in `_write_keyring_atomic` atomically with `os.open(..., os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)` plus `os.fchmod(fd, 0o600)`.
   - `_write_env_file_atomic` rejects symlinked `.env.production` targets and writes `.env.production` via `os.open(..., os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)` + `os.fchmod(fd, 0o600)` before atomic `.replace()`.

4. **Verification Results**
   - `unit-test-results.txt`:
     - Command 1 (`test_sec_opsio_007.py` + `test_sec_opsio_006.py` + `test_sec_opsio_011.py` + `test_ops_coverage.py` + `test_compose_export.py` + `test_storage_and_url_contracts.py` + `test_sec_domain_011.py` + `test_sec_infra_001.py` carryover checks with `KB_TEST_DB_PREFIX=kanban_test_kan639` and `-W error`): 115 passed, 0 failed (`kanban/ops/backup_service.py`: 99% coverage; `kanban/ops/compose_export.py`: 96% coverage; combined total: 99% coverage).
     - Command 2 (full `kanban/tests/ops/` unit & security regression suite excluding `test_backup_restore.py` with `-W error`): 191 passed, 0 failed. (Note: `kanban/tests/ops/test_backup_restore.py` requires host `postgresql-client-16` `pg_dump`/`pg_restore` binaries which are absent on this host.)
   - `build-check.txt`: `ruff check .`, `ruff format --check .`, `mypy` (1713 source files), `lint-imports` (2 kept, 0 broken), `scripts.check_no_dashes --all`, and `scripts.check_compose_networks` all exited `0`.
