## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/auth/setup.py` | `L6-L31, L43-L151, L214-L220, L232-L301` | Primary Source |
| `kanban/tests/api/test_sec_auth_014.py` | `L1-L690` | Test |

---
# KAN-774 (SEC-AUTH-014) Verification Proof Packet for Reality Checker

## Scope and Summary of Changes

- Ticket: `KAN-774` (`SEC-AUTH-014`, CWE-377) - First-Boot Setup Token File Created World-Readable Before chmod 0600 and Falls Back to `/tmp`.
- Branch: `fix/KAN-774-sec`
- UI Scope Note: Non-UI security/auth bootstrap backend ticket; no UI components or templates were modified. Specialist reviews (`docs/qa/KAN-774/api-specialist-review.md` and `docs/qa/KAN-774/ui-specialist-review.md`) are attached and `APPROVED` in `docs/qa/KAN-774/`.
- Modified / Added Files:
  - `kanban/auth/setup.py`
  - `kanban/tests/api/test_sec_auth_014.py`
  - `docs/qa/KAN-774/`

## DoD Mapping to Exact Code Locations

1. **Removal of World-Writable `/tmp` (`tempfile.gettempdir()`) Fallbacks and Explicit Env/Contract Path Resolution:**
   - `kanban/auth/setup.py:46-51` (`SETUP_TOKEN_FILE_ENV_VARS`) and `60-66` (`_resolve_setup_token_path`): resolves explicit setup token overrides (`KB_SETUP_TOKEN_FILE`, `KB_SETUP_TOKEN_PATH`, `KANBAN_SETUP_TOKEN_PATH`, `KANBAN_SETUP_TOKEN_FILE`) first, otherwise delegates to `kanban.storage_contracts.resolve_run_dir(settings=settings) / "setup_token"` (`STOR-07`, defaulting to `/run/kanban/setup_token`).
   - `kanban/auth/setup.py:234-255` (`SetupBootstrapService._build_fallback_paths`): removed `import tempfile` and all `tempfile.gettempdir()` (`/tmp/kanban/setup_token`, `/tmp/setup_token`) fallbacks. Fallbacks are strictly restricted to non-empty `KB_DATA_DIR` / `KANBAN_DATA_DIR` (`<data_dir>/secrets/setup_token`), `KB_RUN_DIR` / `KANBAN_RUN_DIR` (`<run_dir>/setup_token`), and canonical `/var/lib/kanban/...` paths.
   - `kanban/auth/setup.py:258-298` (`SetupBootstrapService._persist_fallback_token`, `SetupBootstrapService._persist_token`): falls back only on `PermissionError`, failing closed (`None`) when all permitted private locations are unwritable, on empty destinations, on non-permission `OSError`, or on any symlink rejection.

2. **Atomic `0o600` File Creation From Birth and Symlink Rejection (Zero TOCTOU Window):**
   - `kanban/auth/setup.py:69-103` (`_reject_symlink_components`, `_ensure_private_parent_dir`): rejects symlinked targets and symlinked ancestor directories (`_SymlinkTargetError(errno.ELOOP)`), and creates missing parent directory components top-down with mode `0o700`.
   - `kanban/auth/setup.py:106-148` (`_replace_if_not_symlink`, `_write_secret_atomic`): creates a unique private temporary file inside the validated parent directory via `os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)`, writes all bytes, calls `os.fsync(fd)`, closes `fd`, verifies neither target nor parent became a symlink, and atomically replaces via `tmp_path.replace(target)` (cleaning up `tmp_path` on any exception). At zero points in time does any file exist on disk with permissions broader than `0o600`, even under `os.umask(0o000)`.

3. **Preserved Existing Contracts:**
   - `CASCADING CONTRACT [STOR-07]` (`/run/kanban/setup_token`) and `CASCADING CONTRACT [CRYP-02]` (`setup/claim-token` HKDF subkey) remain intact; existing `SetupBootstrapService` and `mint_setup_token_if_uninitialized` signatures and `POST /api/v1/setup/claim` response schemas are unchanged.

## Verification Evidence

- **Primary Verification Suite (`docs/qa/KAN-774/unit-test-results.txt`):**
  - Command: `KB_TEST_DB_PREFIX=kanban_test_kan774 KB_TEST_PGHOST=/tmp/kb-pgsock uv run pytest -W error -v kanban/tests/api/test_sec_auth_014.py kanban/tests/contracts/test_storage_and_url_contracts.py kanban/tests/auth/test_setup.py kanban/tests/auth/test_setup_claim.py --cov=kanban.auth.setup --cov-report=term-missing`
  - Result: `49 passed` in 28.86s, `0` failed, `0` warnings (`PYTEST_EXIT=0`).
  - Coverage: `kanban/auth/setup.py` = `97%` (212 stmts, 6 miss, 54 branches, 3 partial).
- **Static Quality Gates (`docs/qa/KAN-774/build-check.txt`):**
  - `uv run ruff check .` -> `All checks passed!` (`RUFF_CHECK_EXIT=0`)
  - `uv run ruff format --check .` -> `4262 files already formatted` (`RUFF_FORMAT_EXIT=0`)
  - `uv run mypy` -> `Success: no issues found in 1725 source files` (`MYPY_EXIT=0`)
  - `uv run lint-imports` -> `Contracts: 2 kept, 0 broken.` (`LINT_IMPORTS_EXIT=0`)
  - `uv run python -m scripts.check_no_dashes --all` -> `CHECK_NO_DASHES_EXIT=0`
- **Sample Contract Output:** `docs/qa/KAN-774/contract-sample.json`
- **Diff and Checksums:** `docs/qa/KAN-774/git-diff.patch` and `docs/qa/KAN-774/changed-files-manifest.txt`
