## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/ops/backup_service.py` | `L25-L1679` | Primary Source |
| `kanban/tests/ops/test_sec_opsio_007.py` | `L34-L46, L908-L918, L987-L1002` | Test |
| `kanban/tests/ops/test_sec_opsio_008.py` | `L1-L984` | Test |

---
# Verification Packet - KAN-640 (SEC-OPSIO-008)

## Scope
Non-UI / Non-API internal operational security fix for CWE-59 / CWE-22 / CWE-400 vulnerabilities in backup attachment indexing/restoration, tar archive construction, and tar extraction:
- `kanban/ops/backup_service.py` (KAN-805 `pg_dump`/`pg_restore` path hardening and KAN-639 keyring carryover + atomic `0600` secret writes kept 100% intact)
- `kanban/tests/ops/test_sec_opsio_008.py` (new 4-category security test suite)
- `kanban/tests/ops/test_sec_opsio_007.py`:
  - Updated lines 911-915 per coordinator approval (#174) so `_restore_attachments` failing closed with `RestoreError` on staged symlink entries is asserted uniformly.
  - Fixed 4 pre-existing `mypy` type annotations (`cast("KeySource", ...)` on lines 990-1000) per coordinator request (#179) so repo-wide `uv run mypy` exits `0`.

Specialist reviews (`ui-specialist-review.md` and `api-specialist-review.md`) are marked N/A because no UI or HTTP/MCP API surface was modified.

## Definition of Done Traceability

1. **Symlink Rejection & Root Containment in `_index_attachments`, `_verify_extracted_attachments_index`, and `_restore_attachments` (`kanban/ops/backup_service.py:604-816,1535-1695`)**
   - `_validate_no_symlinks_in_tree`, `_assert_path_in_tree`, and `_iter_safe_tree_files` walk directory trees with `os.walk(..., followlinks=False)`, check `is_symlink()` and `os.lstat` (`S_ISLNK`, `S_ISDIR`/`S_ISREG`) BEFORE `is_file()` / `is_dir()`, and verify `candidate.resolve().is_relative_to(root_resolved)` on every directory and regular file.
   - `_open_regular_read_nofollow` opens source files via `os.O_RDONLY | O_NOFOLLOW` and checks `stat.S_ISREG(os.fstat(src_fd).st_mode)` in both `_copy_and_hash_attachment_nofollow` and `_copy_attachment_nofollow`.
   - Any symlinked root, symlinked subdirectory, symlinked file, non-regular file (FIFO), or root-escaping path inside `attachments_dir` raises `BackupError` fail-closed before any archive output is written; any symlinked source/destination/subdir/file in `_restore_attachments` raises `RestoreError` fail-closed.

2. **Eliminate `archive.tar` Self-Inclusion (`kanban/ops/backup_service.py:819-833,1108-1141`)**
   - `create_backup` stages payload files under `work_dir = stage_dir / "work"` and writes `tar_path = stage_dir / "archive.tar"` as a sibling outside `work_dir`.
   - `_build_tar_archive` additionally skips `tar_out_path.resolve()` at top-level iteration and via `filter=_exclude_self_filter` so `archive.tar` can never be archived inside itself even when invoked directly with `tar_out_path` inside `work_dir`.

3. **Hardened `_safe_extract_tar` Containment, Type Allowlist, and Size Bounds (`kanban/ops/backup_service.py:60-61,836-1007`)**
   - Replaced `str(...).startswith(...)` with `PurePosixPath` traversal/NUL/absolute checks, `raw_target.is_symlink()`, `target_path.is_relative_to(dest_resolved)`, and `tarfile.data_filter`, closing sibling-prefix traversal (`../dest_evil/pwn`) and internal symlink overwrites.
   - `_validate_tar_member` rejects symlinks (`issym()`), hardlinks (`islnk()`), devices (`isdev()`), FIFOs (`isfifo()`), non-regular/non-dir types, `sparse` members, and negative sizes before any extraction.
   - Enforces configurable module constants `MAX_BACKUP_TAR_MEMBERS = 100_000` and `MAX_BACKUP_TAR_EXTRACTED_BYTES = 4 * 1024 * 1024 * 1024` during BOTH streaming header pre-scan (`tar.next()`) and chunked stream extraction (`_stream_tar_member_to_fd`) with `O_NOFOLLOW` writes and cleanup on error.

4. **Verification Results**
   - `unit-test-results.txt`:
     - Command 1 (`test_sec_opsio_008.py` + `test_sec_opsio_007.py` + `test_sec_opsio_006.py` + `test_sec_opsio_011.py` + `test_ops_coverage.py` + `test_storage_and_url_contracts.py` with `KB_TEST_DB_PREFIX=kanban_test_kan640` and `-W error`): 118 passed, 0 failed (`kanban/ops/backup_service.py`: 98% coverage - 1059 statements, 21 missed, 318 branches, 7 partial).
     - Command 2 (full `kanban/tests/ops/` suite excluding `test_backup_restore.py` with `KB_TEST_DB_PREFIX=kanban_test_kan640` and `-W error`): 293 passed, 0 failed. (Note: `kanban/tests/ops/test_backup_restore.py` requires host `postgresql-client-16` `pg_dump`/`pg_restore` binaries which are absent on this host.)
   - `build-check.txt`: `ruff check .`, `ruff format --check .` (4288 files), repo-wide `mypy` (1732 source files, 0 errors), `lint-imports` (2 kept, 0 broken), and `scripts.check_no_dashes --all` all exited `0`.
