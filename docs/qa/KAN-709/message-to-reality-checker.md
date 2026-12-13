## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/security/keys.py` | `L85-L350` | Primary Source |
| `kanban/tests/security/test_sec_perim_007.py` | `L1-L635` | Test |

---

# Verification Proof Packet: KAN-709 (SEC-PERIM-007)

- **Ticket:** KAN-709 (`SEC-PERIM-007`, Medium, `CWE-367`)
- **Branch:** `fix/KAN-709-sec`
- **UI / API Scope:** Internal keyring file loading and permission validation (`ui-specialist-review.md` and `api-specialist-review.md` marked `N/A - Non-UI / Non-API Internal Ticket`)

## Requirement-to-Implementation Mapping

1. **Atomic `O_NOFOLLOW | O_CLOEXEC` Keyring Open (`kanban/security/keys.py:L173-L194`, `L247-L265`):**
   - Replaced path-based `exists()` / `is_symlink()` / `is_file()` / `stat()` checks with atomic `os.open(..., os.O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK, dir_fd=parent_fd)` inside `_open_target_in_parent`.
   - Catches `ELOOP`, `ENOENT`, `EISDIR`/`ENXIO`, and general `OSError` (including `PermissionError`), raising `KeyMaterialError` with `from err` so standalone `PermissionError` env fallback (`err.__cause__`) and existing test exception messages remain intact.
   - Verified in `kanban/tests/security/test_sec_perim_007.py::test_sec_perim_007_happy_path_atomic_fd_validation_and_load` and `test_sec_perim_007_nofollow_blocks_symlink_and_toctou_eloop`.

2. **Open-Descriptor `os.fstat(fd)` Validation (`kanban/security/keys.py:L197-L244`):**
   - `_validate_open_keyring_stat` validates `stat.S_ISREG(st.st_mode)`, `st.st_size <= MAX_KEYRING_FILE_BYTES`, zero execute bits (`0o111`), strict mode `0600` or `0400` (`mode & 0o7077 == 0`), and POSIX UID (`0` for UID 0, or `current_uid` / `0` for non-root via `os.geteuid()`).
   - Non-blocking `O_NONBLOCK` ensures FIFOs are opened without hanging and rejected immediately via `S_ISREG` on `os.fstat(fd)`.
   - Verified in `test_sec_perim_007_fstat_rejects_fifo_and_non_regular_fds` and `test_sec_perim_007_fstat_rejects_non_0600_0400_modes_and_uid_mismatch`.

3. **Bounded Direct Descriptor Read Without Reopening (`kanban/security/keys.py:L268-L294`, `L314-L325`):**
   - `_load_from_keyring_file` reads directly from the validated `fd` via `_read_keyring_text_from_fd` (reading at most `MAX_KEYRING_FILE_BYTES + 1` bytes and failing closed if `total > MAX_KEYRING_FILE_BYTES`), eliminating `target_path.read_text()`.
   - Verified in `test_sec_perim_007_happy_path_atomic_fd_validation_and_load` (`Path.stat` and `Path.read_text` asserted uncalled), `test_sec_perim_007_rejects_oversized_fd_and_bounded_read_toctou_growth`, and `test_sec_perim_007_exact_64kib_boundary_and_concurrent_zero_fd_leak`.

4. **Parent and Ancestor Directory Safety (`kanban/security/keys.py:L95-L170`):**
   - `_open_safe_parent_dir_fd` traverses the full ancestor chain from root down to `abs_target.parent` using `dir_fd` chaining with `O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK`, rejecting symlinked immediate parents and symlinked ancestors via `ELOOP`.
   - `_validate_directory_fd` verifies `stat.S_ISDIR` on `os.fstat(dir_fd)` and rejects both world-writable (`0o002` without sticky bit `0o1000`) and group-writable (`0o020` without sticky bit `0o1000`, e.g. `0o775` and `0o770`), while preserving `/tmp` and sticky `0o1777` hermetic `pytest` `tmp_path` compatibility.
   - Verified in `test_sec_perim_007_rejects_symlink_and_group_or_world_writable_parents` and `test_sec_perim_007_tmp_path_sticky_parent_relative_and_standalone_fallback`.

## Verification Evidence Summary

- **Feature & Storage Contracts (`docs/qa/KAN-709/unit-test-results.txt`):** `uv run pytest kanban/tests/security/test_sec_perim_007.py kanban/tests/contracts/test_storage_and_url_contracts.py --cov=kanban.security.keys --cov-report=term-missing -v -W error` -> `30 passed in 11.37s`, `96%` coverage on `kanban/security/keys.py` (`>=95%` target met), `0` warnings.
- **Full Security Regression (`docs/qa/KAN-709/unit-test-results.txt`):** `uv run pytest kanban/tests/security/ kanban/tests/ops/test_sec_opsio_002.py -q -W error` -> `398 passed in 21.64s`, `0` warnings, `0` regressions (including `test_keyring_permissions.py` and `test_keys.py`).
- **Static Gates (`docs/qa/KAN-709/build-check.txt`):** `ruff check .`, `ruff format --check .` (4197 files), `mypy` (1708 files), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exit `0`.
