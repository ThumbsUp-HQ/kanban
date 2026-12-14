## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/jobs/scheduled_backup.py` | `L19-L25, L212-L252, L265-L271, L303-L328` | Primary Source |
| `kanban/ops/backup_service.py` | `L17-L1283` | Primary Source |
| `kanban/tests/ops/test_sec_opsio_005.py` | `L1-L903` | Test |

---
# Verification Packet - KAN-804 (SEC-OPSIO-005)

## Scope
Non-UI / Non-API internal operational security fix for CWE-755 silent zero-row scheduled backups under `kanban_app` (`NOBYPASSRLS` + `FORCE ROW LEVEL SECURITY`) followed by destructive snapshot pruning across:
- `kanban/jobs/scheduled_backup.py`
- `kanban/ops/backup_service.py`
- `kanban/tests/ops/test_sec_opsio_005.py` (new 4-category security and boundary test suite)

Specialist reviews (`ui-specialist-review.md` and `api-specialist-review.md`) are marked N/A because no UI or HTTP/MCP API surface was modified. All `KAN-639`, `KAN-640`, `KAN-805`, and `KAN-636` invariants remain 100% intact.

## Definition of Done Traceability

1. **Dedicated Backup / Migrator DB URL Resolution (`kanban/jobs/scheduled_backup.py:215-269`)**
   - Added `resolve_scheduled_backup_db_url(db_url)` enforcing precedence:
     1. Explicit non-empty `db_url` argument
     2. `KANBAN_BACKUP_DATABASE_URL` / `KB_BACKUP_DATABASE_URL`
     3. `KANBAN_MIGRATOR_DATABASE_URL` / `KB_MIGRATOR_DATABASE_URL` / `settings.migrator_database_url`
     4. Fallback to `settings.database_url` / `DATABASE_URL` (which still undergoes fail-closed `pg_roles` verification prior to `pg_dump`).
   - `run_scheduled_backup_pass` re-raises `BackupError` fail-closed and validates that any returned `BackupSummary` points to a real non-empty archive before updating `last_run_at` / `next_run_at` or calling `prune_old_backups()`.

2. **Pre-Flight `pg_roles` BYPASSRLS / SUPERUSER Assertion (`kanban/ops/backup_service.py:434-502`)**
   - `_assert_backup_role_bypass_rls(conn)` executes `SELECT current_user::text AS role_name, (SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname = current_user) AS can_bypass;` inside `_inspect_db_metadata(db_url, tenant_state_out=...)` prior to `_execute_pg_dump()`.
   - When `can_bypass` is `False` or `None` (such as `kanban_app` with `NOBYPASSRLS`), `create_backup()` and `run_scheduled_backup_pass()` abort immediately with a typed `BackupError` before invoking `pg_dump`, writing any `.kbbak` file, updating schedule timestamps, or calling `prune_old_backups()`.

3. **Live vs Dumped Workspace Parity & Empty-Instance Handling (`kanban/ops/backup_service.py:82-120,461-470,1155-1285`)**
   - `_count_live_workspaces(conn)` queries `SELECT to_regclass('public.workspaces') IS NOT NULL` and counts live `public.workspaces` rows as the verified `BYPASSRLS`/`rolsuper` role.
   - `_verify_dumped_workspace_parity(pgdump_file, live_workspace_count)` + `_count_dumped_workspaces(pgdump_file)` + `_count_dumped_workspaces_sql(sql_text)` inspect `pg_restore --data-only --schema=public --table=workspaces -f - <pgdump_file>` whenever `live_workspace_count > 0`.
   - Any missing/empty dump, `pg_restore` failure, truncated `COPY` block, 0-row dump, or under-count (`dumped_count == 0 or dumped_count < live_workspace_count`) fails closed with `BackupError` before `_atomic_write_encrypted_tar()` writes the archive or `prune_old_backups()` deletes older snapshots.
   - Freshly initialized 0-workspace instances (`live_workspace_count == 0`) succeed cleanly once verified under a `BYPASSRLS` or `rolsuper` role, recording `workspaces_count=0` in `BackupManifest` (optional field `workspaces_count: int | None = None`, preserving backward compatibility with legacy manifests).

4. **Verification Results**
   - `unit-test-results.txt` (`KB_TEST_DB_PREFIX=kanban_test_kan804 uv run pytest -W error` across `test_sec_opsio_005.py`, `test_sec_opsio_006.py`, `test_sec_opsio_007.py`, `test_sec_opsio_008.py`, `test_scheduled_backup.py`, `test_scheduled_backup_kek_guard.py`, `test_ops_coverage.py`, `test_storage_and_url_contracts.py`):
     - **103 passed, 0 failed, 0 warnings** in 20.63s (`EXIT_CODE=0`).
     - Statement+branch coverage: `kanban/jobs/scheduled_backup.py` **96%** (194 stmts, 4 miss, 64 branch, 5 brpart), `kanban/ops/backup_service.py` **98%** (1128 stmts, 21 miss, 344 branch, 7 brpart), combined **98%**.
   - Additional regression run (`test_entrypoint_env.py`, `test_system_status.py` with `-W error`): **37 passed, 0 failed**.
   - `build-check.txt`: `ruff check .`, `ruff format --check .` (4333 files), `mypy` (1745 source files, 0 issues), `lint-imports` (2 kept, 0 broken), and `scripts.check_no_dashes --all` all exited `0`.
