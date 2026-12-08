# Forensic Orientation: KAN-700 (SEC-INFRA-001 / CWE-732)

## Summary of Hardening
Closed `SEC-INFRA-001` (`CWE-732`: standalone keyring parent directory owned by UID 65532 allowing unlink/swap of root-owned `keyring.json`) via additive, fail-closed ownership, symlink, and backup/restore handoff hardening across `Dockerfile`, `deploy/standalone/entrypoint.py`, `deploy/standalone/keyring.py`, `kanban/ops/backup_service.py`, and `kanban/ops/storage_audit.py`, with zero changes to `kanban/storage_contracts.py` or external wire contracts.

## Requirement-to-Proof Mapping

1. **`Dockerfile` (`runtime-slim` and `standalone` stages)**
   - **Requirement:** Ensure `/var/lib/kanban/data/secrets` is owned by `0:0` mode `0700` and `/var/lib/kanban/data` is not writable by UID `65532` (blocking directory-swap attacks), while preserving `65532:65532` ownership on `attachments`, `git-mirrors`, `backups`, `imports`, and `/run/kanban`, and `postgres:postgres` `0700` on `pgdata`.
   - **Code Proof:**
     - `Dockerfile` (`runtime-slim` & `standalone`): `install -d -o 0 -g 0 -m 0755 /var/lib/kanban/data` and `install -d -o 0 -g 0 -m 0700 /var/lib/kanban/data/secrets`.
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py::test_sec_infra_001_dockerfile_and_root_keyring_happy_path`, `tests/deploy/test_dockerfile.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`.

2. **`deploy/standalone/entrypoint.py` (Standalone PID-1 Bootstrap & `OpsSocketServer` Split)**
   - **Requirement:** Reject symlinks on `data_dir`, `attachments_dir`, `backups_dir`, `git_mirrors_dir`, `imports_dir`, `run_kanban_dir`, `secrets_dir`, and `keyring_path` before `mkdir`/`chown`/`chmod`; fail closed (exit `78`) when `os.getuid() == 0` if `data_dir` or `secrets_dir` fails `0:0` ownership or non-`65532`-writable verification; pass `KB_MASTER_KEK_B64` and `KB_AUTH_PEPPER_B64` from `self.keyring` during `OpsSocketServer` `scheduled_backup`; and split `restore_backup` so `UID postgres` executes DB-only restore (`_db_only=True`) while PID-1 (`UID 0`) restores root-owned `0:0` `0600` `secrets/keyring.json` and `65532:65532` `attachments/`.
   - **Code Proof:**
     - `deploy/standalone/entrypoint.py` lines 1129-1239 (`_verify_root_dir_hardened`, `_harden_app_owned_dirs`, `_init_and_harden_standalone_dirs`): symlink rejection, `0:0` `0755` `data_dir` and `0:0` `0700` `secrets_dir` hardening and `lstat` verification, `65532:65532` `backup_schedule.json` via `O_CREAT | O_EXCL | O_NOFOLLOW`.
     - `deploy/standalone/entrypoint.py` lines 422-514 & 765-915 (`_resolve_validated_restore_params`, `_restore_files_as_root`, `_op_restore_backup`, `OpsSocketServer._worker_secrets_env`, `OpsSocketServer._dispatch_privileged_op`): worker env carryover for `scheduled_backup` and split `UID postgres` DB restore + `UID 0` secrets/attachments restore.
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py` (`test_sec_infra_001_entrypoint_hardens_data_and_secrets_ownership`, `test_sec_infra_001_rejects_symlinked_parent_in_keyring_and_entrypoint`, `test_sec_infra_001_ops_socket_scheduled_backup_carryover`, `test_sec_infra_001_ops_socket_restore_splits_root_and_postgres`, `test_sec_infra_001_ops_socket_security_guards_and_stdin_limits`, `test_sec_infra_001_restore_param_validation_and_db_only_mode`), `tests/deploy/test_standalone_entrypoint.py`, `kanban/tests/standalone/test_entrypoint_env.py` (`96%` coverage on `deploy/standalone/entrypoint.py`).

3. **`deploy/standalone/keyring.py` (`_validate_parent_directory`, `load_or_create_keyring`)**
   - **Requirement:** Enforce `parent` `st_uid == 0` when `os.getuid() == 0`, reject symlinks and non-directory/non-regular objects via `O_NOFOLLOW + O_DIRECTORY + fstat()`, guard initial `path.exists() or path.is_symlink()` and parent inspection against `OSError` -> `KeyringError`, and use `os.fchmod` on the opened `O_NOFOLLOW | O_DIRECTORY` fd when setting `KEYRING_DIR_MODE`.
   - **Code Proof:** `deploy/standalone/keyring.py` lines 126-172 (`_validate_parent_directory`), lines 295-333 (`_inspect_keyring_path`, `_prepare_keyring_parent`, `load_or_create_keyring`).
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py`, `tests/deploy/test_keyring.py` (`97%` coverage on `deploy/standalone/keyring.py`).

4. **`kanban/ops/backup_service.py` & `kanban/ops/storage_audit.py` (Fail-Closed Carryover & Audit Normalization)**
   - **Requirement:** In `_read_secrets_carryover`, return env `MASTER_KEK` / `KB_AUTH_PEPPER` immediately without touching `keyring_path` when both are set; fail closed with `BackupError` on `PermissionError`, non-`ENOENT` `OSError`, invalid JSON, or non-object JSON (allowing random fallback only when no keyring file exists and env vars are unset). In `storage_audit.py:_normalize_target_path`, check `_safe_path_exists(target)` and `_safe_path_exists(target.parent)` separately so `PermissionError` on `target` still normalizes via `target.parent`.
   - **Code Proof:** `kanban/ops/backup_service.py` lines 233-288 (`_load_keyring_secrets_strict`, `_read_secrets_carryover`), `kanban/ops/storage_audit.py` lines 186-197 (`_normalize_target_path`).
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py::test_sec_infra_001_unreadable_root_secrets_dir_no_eacces_crash_for_app_uid`, `kanban/tests/ops/test_backup_restore.py`, `kanban/tests/ops/test_backup_crypto.py`, `kanban/tests/ops/test_scheduled_backup.py` (`98%` coverage on `kanban/ops/storage_audit.py`).

## Verification Summary
- **Unit & Contract Tests:** `145 passed` (`kanban/tests/contracts/test_storage_and_url_contracts.py`, `tests/deploy/test_sec_infra_001.py`, `tests/deploy/test_keyring.py`, `tests/deploy/test_dockerfile.py`, `tests/deploy/test_standalone_entrypoint.py`, `kanban/tests/standalone/test_entrypoint_env.py`, `kanban/tests/security/test_keyring_permissions.py`, `kanban/tests/ops/test_backup_restore.py`, `kanban/tests/ops/test_backup_crypto.py`, `kanban/tests/ops/test_scheduled_backup.py`, exit code `0`, `96%` coverage on `deploy/standalone/entrypoint.py`, `97%` on `deploy/standalone/keyring.py`, `98%` on `kanban/ops/storage_audit.py`).
- **Note on Out-of-Scope Pre-Existing Test:** `kanban/tests/ops/test_ops_coverage.py::test_read_secrets_carryover` (line 184, outside `KAN-700` file ownership) asserts random fallback on invalid JSON and will need to be updated to `pytest.raises(BackupError)` to match the fail-closed requirement.
- **Static Gates:** `ruff check`, `ruff format --check`, and `mypy` all exited `0` across all 5 `KAN-700` code/test files (see `build-check.txt` and `build-or-typecheck.txt`).
- **Proof Manifest:** `docs/qa/KAN-700/changed-files-manifest.txt` verified via `sha256sum -c`.
