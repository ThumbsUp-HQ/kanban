# API, Security & Storage Architecture Specialist Review - KAN-584

- **Ticket:** `KAN-584` (`[KB-STORAGE-CONTRACTS-AND-PERSISTENCE]`)
- **Reviewer:** `api-spec-3` (Backend Architecture & Security Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan584-410bed75`
- **Reviewed Commit:** `35b1eaff6e973890bd4776c71fbd766bb69af626` (`feat/KAN-584-storage-contracts-persistence`)
- **Status:** `APPROVED`

## 1. Contract Registry & Settings Unification (`kanban/storage_contracts.py`, `kanban/settings.py`)

- **Registry Completeness:** `kanban/storage_contracts.py` defines typed `STORAGE_CONTRACTS` (`STOR-01`..`STOR-08`), `PERSISTED_URI_CONTRACTS` (`URI-01`..`URI-04`), and `CRYPTO_DERIVATION_CONTRACTS` (`CRYP-01`..`CRYP-04`).
- **Settings & AliasChoices Precedence:** `Settings` in `kanban/settings.py` derives `attachments_dir`, `git_mirrors_dir`, `backups_dir`, `imports_dir`, and `keyring_path` under `KB_DATA_DIR` (`/var/lib/kanban/data`) via `_derive_storage_paths`, while specific legacy env aliases (`KANBAN_ATTACHMENT_DIR`, `KANBAN_ATTACHMENTS_DIR`, `KB_ATTACHMENT_DIR`, `KANBAN_REPO_MIRROR_DIR`, `KANBAN_GIT_MIRRORS_DIR`, `KB_BACKUP_DIR`, `KANBAN_IMPORTS_DIR`, `KANBAN_KEYRING_FILE`, `KB_KEYRING_PATH`) take precedence with zero `/tmp` production defaults.
- **Merge-Safe Boundaries:** `kanban/settings.py` edits are localized below `enable_issue_import` and `effective_rp_id`, avoiding overlap with `KAN-583`.
- **Frozen HKDF & AES-GCM AAD Contracts:** All production HKDF `purpose` strings (`MASTER_KEK`, `KB_AUTH_PEPPER`, `SESSION_HMAC_KEY`) and AES-GCM `AAD` formats (`card-secret`, `card-dek`, `bound_dek`, `totp`, `repo-binding`, `webhook-sub`, `ai-provider`, `crypto-shred`, `backup_crypto`) are preserved byte-for-byte and covered by KAT vectors in `kanban/tests/contracts/test_storage_and_url_contracts.py`.

## 2. Storage, Compose, Backup, Importer & Entrypoint Wiring

- **Blob & Importer/Exporter Parity:** `attachments.py`, `entity_icons.py`, `user_settings.py`, `PlaneImporter` / `admin/imports.py`, `portable_bundle.py`, `mirror.py`, and `scheduled_backup.py` resolve through unified storage contract helpers (fixing the plural `KANBAN_ATTACHMENTS_DIR` mismatch and `/tmp/kanban-attachments` fallbacks).
- **Entrypoint & Backups (`deploy/standalone/entrypoint.py`, `kanban/ops/backup_service.py`):**
  - `external_db` mode uses `os.execve(cmd[0], cmd, child_env)` with storage and media-proxy env vars preserved in `_PASSTHROUGH_ENV_VARS`.
  - `_op_scheduled_backup`, `_op_restore_backup`, `run_scheduled_backup_pass`, and `system_status.py` pass `attachments_dir` and `keyring_path`, archiving and restoring `sha256/...` blobs, `icons/...` entity icons, and keyring metadata with `attachments_index.json` SHA-256 verification.
- **Compose, Dockerfile & Cutover Runbook:** Persistent named volumes (`attachments_data`, shared `git_mirrors_data` on API and `agent-runtime`, `backups_data`, `imports_data`, plus `/run/kanban` tmpfs) are wired across `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, and `kanban/standalone/export_service.py`. `Dockerfile` configures `KB_RUNNER_STATE_DIR=/var/lib/kanban-runner` + `VOLUME`, and `export_service.py` cutover runbook instructs carrying over `MASTER_KEK` and `KB_AUTH_PEPPER`.

## 3. Startup Ephemeral-Mount Audit & Anti-Enumeration (`kanban/ops/storage_audit.py`, `GET /api/v1/system/status`)

- `run_startup_storage_audit(app)` runs in `kanban/app.py` `lifespan` and logs `EPHEMERAL_STORAGE_WARNING [<CONTRACT_ID>]` when any stateful path resolves to `/tmp`, `tmpfs`, `ramfs`, `overlay`, or anonymous Docker volumes outside tests.
- `SystemStatusResponse.ephemeral_storage_warnings` is populated in `kanban/api/v1/system_status.py` **only when `is_server_admin` is `True`** (`[]` for non-`SERVER_ADMIN` callers, preventing host path leakage).
- `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` are synchronized (`npm --prefix kanban/web run check:api` exited `0`).

## 4. Independent Verification

- `.venv/bin/pytest kanban/tests/contracts/test_storage_and_url_contracts.py -q`: `11 passed in 3.65s`.
- `npm --prefix kanban/web run check:api`: exited `0`.
- `uv run python scripts/check_no_dashes.py --all`: exited `0`.
