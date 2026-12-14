## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/admin/imports.py` | `L4-L17, L32-L46, L74-L259, L333-L339, L414-L487` | Primary Source |
| `kanban/tests/ops/test_sec_opsio_003.py` | `L1-L815` | Test |

---
# Verification Packet - KAN-802 (SEC-OPSIO-003)

## Scope
Hardening of `kanban/api/v1/admin/imports.py` to close CWE-22 prefix-match path traversal, unchecked symlink file reads, and unbounded memory reads in Admin Imports:
- `kanban/api/v1/admin/imports.py`
- `kanban/tests/ops/test_sec_opsio_003.py` (new 4-category security and regression test suite)

## Definition of Done Traceability

1. **Eliminate Prefix-Match Path Traversal and Unresolved Symlink Acceptance in `_resolve_bundle_path` (`kanban/api/v1/admin/imports.py:98-138`)**
   - Rejects symlinked `imports_dir` root (`imports_dir.is_symlink()`) and unresolved symlinked candidate paths (`raw_target.is_symlink()`) BEFORE calling `.resolve()`, raising RFC 7807 `422 PATH_TRAVERSAL_DETECTED`.
   - Replaced `str(target_path).startswith(str(base_dir))` with `target_path.is_relative_to(base_dir)` (plus `target_path == base_dir` rejection) where `base_dir = imports_dir.resolve()`, closing sibling prefix directory escapes such as `/var/lib/kanban/data/imports_secret`.
   - Uses `os.lstat(target_path)` and `stat.S_ISDIR` / `stat.S_ISREG` checks so non-regular files (FIFOs, sockets, devices) fail closed with `422 BUNDLE_INVALID` and missing bundles return `404 BUNDLE_NOT_FOUND`.

2. **Harden `_load_generic_data`, Plane Bundle Tree Validation, and File Reads (`kanban/api/v1/admin/imports.py:141-254,405-485`)**
   - Added `_open_regular_import_fd`, `_read_fd_bounded`, and `_read_bounded_import_file` enforcing `is_symlink()` rejection, `resolved_file.is_relative_to(base_dir)` containment, `os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK` open semantics (preventing FIFO blocking and `ELOOP` TOCTOU symlinks), and `stat.S_ISREG(st.st_mode)` validation.
   - Enforced configurable module-level `MAX_IMPORT_BUNDLE_FILE_BYTES` (`50 * 1024 * 1024` default) BEFORE reading bytes via both `os.fstat(fd).st_size > limit` and a bounded chunked `os.read(fd, ...)` loop up to `limit + 1`, raising deterministic RFC 7807 `413 PAYLOAD_TOO_LARGE` without buffering oversized payloads.
   - Updated `_load_generic_data` (via `_load_generic_file` and `_load_generic_dir`) to reject symlinked candidate files (`issues.json`, `export.json`, `bundle.json`, `jira.json`, `github.json`, `linear.json`) fail-closed with `422 PATH_TRAVERSAL_DETECTED` and map corrupt JSON / non-UTF-8 payloads to `422 BUNDLE_INVALID` (zero unhandled 500s).
   - Added `_validate_plane_bundle_tree` before `PlaneClient.load_bundle_from_dir` in `import_plane_bundle` to reject symlinks, escaping paths, non-regular entries, and oversized files inside Plane bundles.

3. **Mandatory Feature Unit Tests & Verification Results**
   - `kanban/tests/ops/test_sec_opsio_003.py` covers all 4 required test categories:
     1. Authorized happy-path non-regression for single JSON/CSV files, staged bundle directories, inline `bundle_data`, `/api/v1/admin/imports/{jira,github,linear}`, target workspace fallback, and deterministic importer error mapping.
     2. Exploit closure for sibling `imports_secret` symlinks, bypassed `is_symlink()` defense-in-depth, symlinked candidate files pointing to simulated `secrets/keyring.json`, direct/dangling symlinks, symlinked `imports_dir`, `ELOOP`, and Plane attachment symlinks.
     3. Storage contract (`STOR-01`/`STOR-05`) standalone (`KB_DATA_DIR`) vs production (`KANBAN_IMPORTS_DIR`/`KB_IMPORTS_DIR`) parity plus deterministic `422 BUNDLE_INVALID` on non-UTF-8 / corrupt JSON.
     4. Exact `MAX_IMPORT_BUNDLE_FILE_BYTES` boundary (`cap` succeeds, `cap + 1` fails closed before `os.read` and under `fstat` spoofing), FIFOs/subdirectories, `413` zero-mutation verification under `kanban_app` `FORCE ROW LEVEL SECURITY`, and `SAVEPOINT`-isolated RLS rollback safety.
   - `unit-test-results.txt`: 24/24 passed (`-W error`, `PYTEST_EXIT=0`) across `test_sec_opsio_003.py`, `test_admin_imports.py`, and `test_storage_and_url_contracts.py`; `kanban/api/v1/admin/imports.py` achieves `99%` coverage (`264 Stmts, 0 Miss, 82 Branch, 1 BrPart`). (Note: `--cov=kanban/api/v1/admin` was used instead of dotted `--cov=kanban.api.v1.admin.imports` to avoid a `coverage.Coverage(source=[dotted])` + `numpy` single-phase C-extension double-load `ImportError` during `conftest.py` startup; focused `coverage report -m --include="kanban/api/v1/admin/imports.py"` confirms 99%.)
   - `build-check.txt`: `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `scripts.check_no_dashes --all` all exited `0`.
