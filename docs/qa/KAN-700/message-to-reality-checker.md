# Forensic Orientation: KAN-700 (SEC-INFRA-001 / CWE-732)

## Summary of Hardening
Closed `SEC-INFRA-001` (`CWE-732`: standalone keyring parent directory owned by UID 65532 allowing unlink/swap of root-owned `keyring.json`) via additive, fail-closed ownership and symlink hardening across `Dockerfile`, `deploy/standalone/entrypoint.py`, and `deploy/standalone/keyring.py`, with zero changes to `kanban/storage_contracts.py` or external wire contracts.

## Requirement-to-Proof Mapping

1. **`Dockerfile` (`runtime-slim` and `standalone` stages)**
   - **Requirement:** Ensure `/var/lib/kanban/data/secrets` is owned by `0:0` mode `0700` and `/var/lib/kanban/data` is not writable by UID `65532` (blocking directory-swap attacks), while preserving `65532:65532` ownership on `attachments`, `git-mirrors`, `backups`, `imports`, and `/run/kanban`, and `postgres:postgres` `0700` on `pgdata`.
   - **Code Proof:**
     - `Dockerfile` lines 47-53 (`runtime-slim`): `install -d -o 0 -g 0 -m 0755 /var/lib/kanban/data` and `install -d -o 0 -g 0 -m 0700 /var/lib/kanban/data/secrets`.
     - `Dockerfile` lines 136-138 (`standalone`): `install -d -o 0 -g 0 -m 0755 /var/lib/kanban/data` and `install -d -o 0 -g 0 -m 0700 /var/lib/kanban/data/secrets`.
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py::test_sec_infra_001_dockerfile_and_root_keyring_happy_path`, `tests/deploy/test_dockerfile.py`, `kanban/tests/ops/test_dockerfile_stages.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`.

2. **`deploy/standalone/entrypoint.py` (Standalone PID-1 Bootstrap)**
   - **Requirement:** Chown `/var/lib/kanban/data/secrets` to `0:0` mode `0700`, ensure `/var/lib/kanban/data` is `0:0` mode `0755` (not writable by `65532`), reject symlinked `secrets` / keyring parent directories fail-closed with exit `78`, and preserve UI-triggered `backup_schedule.json` writes by pre-creating/chowning `backup_schedule.json` to `65532:65532` mode `0640` safely via `O_CREAT | O_EXCL | O_NOFOLLOW`.
   - **Code Proof:** `deploy/standalone/entrypoint.py` lines 954-1006 (`main`).
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py::test_sec_infra_001_entrypoint_hardens_data_and_secrets_ownership`, `tests/deploy/test_sec_infra_001.py::test_sec_infra_001_rejects_symlinked_parent_in_keyring_and_entrypoint`, `tests/deploy/test_standalone_entrypoint.py` (`97%` coverage on `deploy/standalone/entrypoint.py`).

3. **`deploy/standalone/keyring.py` (`_validate_file_attributes` & `load_or_create_keyring`)**
   - **Requirement:** Enforce `parent` `st_uid == 0` when `os.getuid() == 0`, reject symlinked parent directories and symlinked keyring files using `O_NOFOLLOW + fstat()`, reject non-directory parents (`O_DIRECTORY`) and non-regular keyring files, and eliminate TOCTOU between validation and read via bounded descriptor reads (`_open_validated_keyring_fd`, `_read_keyring_bytes_from_fd`).
   - **Code Proof:**
     - `deploy/standalone/keyring.py` lines 126-162 (`_validate_parent_directory`): `is_symlink()`, `os.open(..., O_RDONLY | O_DIRECTORY | O_NOFOLLOW)`, `os.fstat(dir_fd)`, `st_uid == 0` when `os.getuid() == 0`, `(parent_mode & 0o077) == 0`.
     - `deploy/standalone/keyring.py` lines 165-248 (`_validate_open_keyring_stat`, `_open_validated_keyring_fd`, `_read_keyring_bytes_from_fd`, `_validate_file_attributes`, `_validate_and_load_keyring`): `O_NOFOLLOW + fstat()` and bounded 64 KiB FD read.
     - `deploy/standalone/keyring.py` lines 286-306 & 337-341 (`load_or_create_keyring`): rejects symlinked parents, enforces `st_uid == 0` and `0700` before creating/replacing keyring, and handles symlink race conditions cleanly.
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py` (all 4 required test cases: happy path, UID 65532 + symlink exploit closure, non-root/external-db parity, and `O_NOFOLLOW`/`fstat`/size/race boundaries) + `tests/deploy/test_keyring.py` (`98%` coverage on `deploy/standalone/keyring.py`).

## Verification Summary
- **Unit & Contract Tests:** `18 passed` (`tests/deploy/test_sec_infra_001.py` + `kanban/tests/contracts/test_storage_and_url_contracts.py`, exit code `0`); `145 passed` across the full deploy/security/contract suite (`97%` coverage on `deploy/standalone/entrypoint.py`, `98%` coverage on `deploy/standalone/keyring.py`).
- **Static Gates:** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `scripts.check_compose_networks`, and `scripts.check_docs_taxonomy` all exited `0` (see `build-or-typecheck.txt` and `build-check.txt`).
- **Proof Manifest:** `docs/qa/KAN-700/changed-files-manifest.txt` verified via `sha256sum -c`.
