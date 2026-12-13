## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `Dockerfile` | `L44-L69, L136-L143` | Primary Source |
| `deploy/standalone/entrypoint.py` | `L10-L1417` | Primary Source |
| `deploy/standalone/keyring.py` | `L9-L15, L123-L182, L191-L260, L295-L339, L366-L381` | Primary Source |
| `kanban/ops/backup_service.py` | `L11-L969` | Primary Source |
| `kanban/ops/llms_txt.py` | `L14-L947` | Primary Source |
| `kanban/ops/storage_audit.py` | `L129-L142, L172-L178, L186-L201` | Primary Source |
| `kanban/security/keys.py` | `L81-L111, L145-L166, L247-L272` | Primary Source |
| `kanban/tests/ops/test_ops_coverage.py` | `L181-L192` | Test |
| `tests/deploy/test_sec_infra_001.py` | `L1-L1510` | Test |
| `tests/deploy/test_standalone_entrypoint.py` | `L5-L1123` | Test |

---

# Forensic Orientation: KAN-700 (SEC-INFRA-001 / CWE-732 / CWE-59)

## Summary of Hardening
Closed `SEC-INFRA-001` (`CWE-732`: standalone keyring parent directory owned by UID 65532 allowing unlink/swap of root-owned `keyring.json`, plus `CWE-59` backup and restore symlink-following hardening and `STOR-06` custom keyring handoff / `EACCES` resilience) via additive, fail-closed ownership, symlink, `O_NOFOLLOW` read/write, and backup/restore handoff hardening across `Dockerfile`, `deploy/standalone/entrypoint.py`, `deploy/standalone/keyring.py`, `kanban/ops/backup_service.py`, `kanban/ops/storage_audit.py`, `kanban/ops/llms_txt.py`, and `kanban/security/keys.py`, with zero changes to `kanban/storage_contracts.py` or external wire contracts.

## Requirement-to-Proof Mapping

1. **`Dockerfile` (`runtime-slim` and `standalone` stages)**
   - **Requirement:** Ensure `/var/lib/kanban/data/secrets` is owned by `0:0` mode `0700` and `/var/lib/kanban/data` is not writable by UID `65532` (blocking directory-swap attacks), while preserving `65532:65532` ownership on `attachments`, `git-mirrors`, `backups`, `imports`, and `/run/kanban`, and `postgres:postgres` `0700` on `pgdata`.
   - **Code Proof:**
     - `Dockerfile` (`runtime-slim` & `standalone`): `install -d -o 0 -g 0 -m 0755 /var/lib/kanban/data` and `install -d -o 0 -g 0 -m 0700 /var/lib/kanban/data/secrets`.
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py::test_sec_infra_001_dockerfile_and_root_keyring_happy_path`, `tests/deploy/test_dockerfile.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`.

2. **`deploy/standalone/entrypoint.py` (Standalone PID-1 Bootstrap, Custom Keyring Parent & `OpsSocketServer` Split)**
   - **Requirement:** Reject symlinks on `data_dir`, `attachments_dir`, `backups_dir`, `git_mirrors_dir`, `imports_dir`, `run_kanban_dir`, `secrets_dir`, `keyring_path.parent`, and `keyring_path` before `mkdir`/`chown`/`chmod`; harden `keyring_path.parent` to `0:0` mode `0700` when `keyring_path.parent != secrets_dir`; fail closed (exit `78`) when `os.getuid() == 0` if `data_dir`, `secrets_dir`, or custom `keyring_path.parent` fails `0:0` ownership or non-`65532`-writable verification; pass `KB_MASTER_KEK_B64` and `KB_AUTH_PEPPER_B64` from `self.keyring` during `OpsSocketServer` `scheduled_backup`; split `restore_backup` so `UID postgres` executes DB-only restore (`_db_only=True`) while PID-1 (`UID 0`) validates `keyring_path` non-symlink, restores `attachments/` first, then restores `0:0` `0600` `secrets/keyring.json`, and chowns `attachments/` with `os.lstat` symlink skipping and `os.chown(..., 65532, 65532, follow_symlinks=False)`.
   - **Code Proof:**
     - `deploy/standalone/entrypoint.py` lines 1165-1288 (`_verify_root_dir_hardened`, `_harden_app_owned_dirs`, `_harden_root_dirs`, `_init_and_harden_standalone_dirs`): symlink rejection, `0:0` `0755` `data_dir`, `0:0` `0700` `secrets_dir` and custom `keyring_path.parent` hardening and `lstat` verification, `65532:65532` `backup_schedule.json` via `O_CREAT | O_EXCL | O_NOFOLLOW`.
     - `deploy/standalone/entrypoint.py` lines 423-552 & 823-927 (`_resolve_validated_restore_params`, `_chown_attachments_tree`, `_restore_files_as_root`, `_op_restore_backup`, `OpsSocketServer._worker_secrets_env`, `OpsSocketServer._dispatch_privileged_op`): worker env carryover for `scheduled_backup`, `follow_symlinks=False` `os.chown` + `os.lstat` symlink skipping, and split `UID postgres` DB restore + `UID 0` attachments/secrets restore.
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py` (`test_sec_infra_001_entrypoint_hardens_data_and_secrets_ownership`, `test_sec_infra_001_rejects_symlinked_parent_in_keyring_and_entrypoint`, `test_sec_infra_001_ops_socket_scheduled_backup_carryover`, `test_sec_infra_001_ops_socket_restore_splits_root_and_postgres`, `test_sec_infra_001_restore_rejects_symlinks_in_attachments_tree`, `test_sec_infra_001_chown_nofollow_and_secrets_symlink_rejection`, `test_sec_infra_001_restore_edge_eloop_and_nondir_guards`, `test_sec_infra_001_standalone_custom_keyring_parent_hardened`), `tests/deploy/test_standalone_entrypoint.py`, `kanban/tests/standalone/test_entrypoint_env.py` (`96%` branch+statement coverage on `deploy/standalone/entrypoint.py`).

3. **`deploy/standalone/keyring.py` (`_validate_parent_directory`, `load_or_create_keyring`)**
   - **Requirement:** Enforce `parent` `st_uid == 0` when `os.getuid() == 0`, reject symlinks and non-directory/non-regular objects via `O_NOFOLLOW + O_DIRECTORY + fstat()`, guard initial `path.exists() or path.is_symlink()` and parent inspection against `OSError` -> `KeyringError`, and use `os.fchmod` on the opened `O_NOFOLLOW | O_DIRECTORY` fd when setting `KEYRING_DIR_MODE`.
   - **Code Proof:** `deploy/standalone/keyring.py` lines 126-172 (`_validate_parent_directory`), lines 295-322 (`_inspect_keyring_path`, `_prepare_keyring_parent`), lines 323-394 (`load_or_create_keyring`).
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py`, `tests/deploy/test_keyring.py` (`97%` branch+statement coverage on `deploy/standalone/keyring.py`).

4. **`kanban/ops/backup_service.py`, `kanban/ops/storage_audit.py`, `kanban/ops/llms_txt.py` & `kanban/security/keys.py` (`CWE-59` Backup/Restore Hardening, `EACCES`-Safe Skills Signing, Audit Normalization & `STOR-06` Standalone Handoff)**
   - **Requirement:**
     - In `_open_keyring_carryover_nofollow` / `_load_keyring_secrets_strict` / `_read_secrets_carryover`, return env `MASTER_KEK` / `KB_AUTH_PEPPER` immediately without touching `keyring_path` when both are set; reject symlinked `keyring_path` (`BackupError`) and open with `O_RDONLY | O_NOFOLLOW` (mapping `ENOENT` to missing fallback, `ELOOP` and other `OSError` / `PermissionError` / invalid JSON / non-object JSON to `BackupError`).
     - In `_index_attachments`, reject symlinked `attachments_dir`, walk `attachments_dir` with `os.walk(..., followlinks=False)` rejecting any symlinked dir or file (`BackupError`), and open source files with `O_RDONLY | O_NOFOLLOW` (`_copy_and_hash_attachment_nofollow`) instead of `shutil.copy2`.
     - In `_restore_attachments`, reject symlinked `dest_dir`, walk existing `dest_dir` with `os.walk(..., followlinks=False)` rejecting any symlinked dir or file (`RestoreError`), verify every intermediate parent component is a real non-symlink directory, and write destination files via `os.open(..., os.O_WRONLY | os.O_CREAT | os.O_TRUNC | O_NOFOLLOW, 0o640)` instead of `shutil.copy2`.
     - In `_restore_secrets`, reject symlinked `target_keyring_path` or `target_keyring_path.parent` (`RestoreError`), read existing `db_roles` with `O_NOFOLLOW`, and write `tmp_keyring` via `os.open(..., os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW, 0o600)`.
     - In `storage_audit.py:_normalize_target_path` and `llms_txt.py` (`_safe_path_exists` at `_resolve_source_descriptor` / `_resolve_signing_root_kek`), guard non-explicit `keyring_path.exists()` against `OSError`/`PermissionError` (`EACCES`) so `/api/v1/system/skills`, `/llms-skills`, and `/llms-skills/{slug}.md` deterministically return `503 SIGNING_KEY_UNAVAILABLE` (or `200` in non-fail-closed pytest mode) instead of unhandled HTTP `500`.
     - In `kanban/security/keys.py` (`_validate_file_attributes`, `_validate_posix_ownership_and_parent`, `load_key_material`), wrap `exists()`/`is_symlink()`/`is_file()`/`stat()`/`parent.exists()`/`parent.stat()` `OSError`s into `KeyMaterialError(...) from err`, preserve explicit `keyring_file` arg and non-standalone `KANBAN_KEYRING_FILE`/`KB_KEYRING_PATH` precedence, and allow standalone mode (`KB_DEPLOYMENT_MODE` in `("standalone", "standalone_embedded_pg")`) to resolve PID-1 injected env keys when `KeyMaterialError.__cause__` is `PermissionError`.
   - **Code Proof:** `kanban/ops/backup_service.py` lines 235-332 (`_open_keyring_carryover_nofollow`, `_load_keyring_secrets_strict`, `_read_secrets_carryover`), lines 335-389 (`_copy_and_hash_attachment_nofollow`, `_index_attachments`), and lines 840-966 (`_restore_secrets`, `_validate_no_symlinks_in_tree`, `_ensure_real_attachment_parent_dirs`, `_copy_attachment_nofollow`, `_restore_attachments`); `kanban/ops/storage_audit.py` lines 186-197 (`_normalize_target_path`); `kanban/ops/llms_txt.py` lines 202-309 (`_safe_path_exists`, `_resolve_source_descriptor`, `_resolve_signing_root_kek`); `kanban/security/keys.py` lines 81-164 & 244-280 (`_validate_file_attributes`, `_validate_posix_ownership_and_parent`, `load_key_material`).
   - **Test Proof:** `tests/deploy/test_sec_infra_001.py` (`test_sec_infra_001_unreadable_root_secrets_dir_no_eacces_crash_for_app_uid`, `test_sec_infra_001_standalone_keyring_handoff_past_eacces`, `test_sec_infra_001_keys_oserror_wrapped_as_key_material_error`, `test_sec_infra_001_llms_skills_unreadable_secrets_no_500`, `test_sec_infra_001_backup_carryover_rejects_symlinked_keyring`, `test_sec_infra_001_restore_rejects_symlinks_in_attachments_tree`, `test_sec_infra_001_chown_nofollow_and_secrets_symlink_rejection`, `test_sec_infra_001_restore_edge_eloop_and_nondir_guards`, `test_sec_infra_001_backup_index_attachments_rejects_symlinks`), `kanban/tests/ops/test_backup_restore.py`, `kanban/tests/ops/test_backup_crypto.py`, `kanban/tests/ops/test_scheduled_backup.py`, `kanban/tests/ops/test_ops_coverage.py`, `kanban/tests/ops/test_sec_opsio_002.py`, `kanban/tests/api/test_llms_txt.py`, `kanban/tests/security/`, `kanban/tests/contracts/test_storage_and_url_contracts.py` (`95%` coverage on `kanban/ops/backup_service.py`, `99%` on `kanban/ops/llms_txt.py`, `98%` on `kanban/ops/storage_audit.py`, `98%` on `kanban/security/keys.py`).

## Verification Summary
- **Strict KAN-700 Gate Suite (`kanban-ci-base:9c7b9991851b546f`, `-q -W error`, 0 warnings):**
  - Non-root (`--user $(id -u):$(id -g)`): `170 passed in 27.92s` (`EXIT_CODE=0`).
  - Root (`UID 0`): `169 passed, 1 skipped in 27.28s` (`EXIT_CODE=0`).
- **Dual-Identity Full Security & Contract Verification (`kanban-ci-base:9c7b9991851b546f`):**
  - Non-root (`--user $(id -u):$(id -g)`): `476 passed in 37.81s` (`EXIT_CODE=0`) across `tests/deploy/test_sec_infra_001.py`, `tests/deploy/test_standalone_entrypoint.py`, `tests/deploy/test_keyring.py`, `kanban/tests/standalone/test_entrypoint_env.py`, `kanban/tests/security/`, and `kanban/tests/contracts/test_storage_and_url_contracts.py`.
  - Root (`UID 0`): `475 passed, 1 skipped in 38.02s` (`EXIT_CODE=0`; the 1 skip is the explicit `os.geteuid() == 0` guard in `test_sec_infra_001_unreadable_root_secrets_dir_no_eacces_crash_for_app_uid`).
- **Split-Pass 6-Module Branch + Statement Coverage (`-q -W error`, 0 warnings):** `96%` on `deploy/standalone/entrypoint.py`, `97%` on `deploy/standalone/keyring.py`, `95%` on `kanban/ops/backup_service.py`, `99%` on `kanban/ops/llms_txt.py`, `98%` on `kanban/ops/storage_audit.py`, `98%` on `kanban/security/keys.py` (`TOTAL 96%`, see `unit-test-results.txt`).
- **All 8 Static Gates (`kanban-ci-base:9c7b9991851b546f` + Host):** `ruff check .`, `ruff format --check .`, `mypy` (1693 repo files + 2 deploy test files), `lint-imports --no-cache`, `python -m scripts.check_no_dashes --all`, `python -m scripts.check_docs_taxonomy`, `python -m database.migrations.cli check-migrations --static-only`, and host `python3 -m scripts.check_compose_networks` all exited `0` (identical logs in `build-check.txt` and `build-or-typecheck.txt`).
- **Proof Manifest:** `docs/qa/KAN-700/changed-files-manifest.txt` verified via `sha256sum -c` (`EXIT_CODE=0`).
