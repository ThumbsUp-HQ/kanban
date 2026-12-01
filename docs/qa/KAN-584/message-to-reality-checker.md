# Forensic Verification Packet - KAN-584

## Ticket Summary
`KAN-584` (`[KB-STORAGE-CONTRACTS-AND-PERSISTENCE] Fix /tmp Attachment & Backup Data-Loss Bugs, Mount Compose Volumes & Enforce CASCADING CONTRACT Guardrails`) eliminates `/tmp` ephemeral defaults, singular/plural environment alias drift, missing Compose named volumes, backup/export attachment drops, `external_db` `os.execv` environment loss, cutover runbook `MASTER_KEK`/`AUTH_PEPPER` regeneration hazards, and unprefixed paste attachment URIs, while freezing all storage, persisted URI, and HKDF/AEAD domain-separation contracts behind `kanban/storage_contracts.py` and `kanban/tests/contracts/test_storage_and_url_contracts.py`.

---

## Requirement-by-Requirement Forensic Mapping

### 1. Canonical Storage, Persisted URI & Crypto Contract Registry (`kanban/storage_contracts.py` + `kanban/settings.py`)
- **`kanban/storage_contracts.py`**:
  - Defines typed frozen contracts for `STORAGE_CONTRACTS` (`STOR-01`..`STOR-08`), `PERSISTED_URI_CONTRACTS` (`URI-01`..`URI-04`), and `CRYPTO_DERIVATION_CONTRACTS` (`CRYP-01`..`CRYP-04`).
  - Freezes exact production HKDF `purpose` strings (`MASTER_KEK_HKDF_PURPOSES`, `STANDALONE_KBKP_HKDF_INFO`, `AUTH_PEPPER_HKDF_PURPOSES`, `SESSION_HMAC_HKDF_PURPOSES`) and AES-256-GCM `AAD` builders (`kanban/card-secret/v1|...`, `kanban/card-dek/v1|...`, `kanban/bound_dek/v1|...`, `<ws>|<proj>|<provider>`, `KBBAK1:...`).
  - Provides unified resolvers (`resolve_data_dir`, `resolve_attachments_dir`, `resolve_git_mirrors_dir`, `resolve_backups_dir`, `resolve_imports_dir`, `resolve_keyring_path`, `resolve_run_dir`, `resolve_runner_state_dir`) with zero `/tmp` production defaults.
- **`kanban/settings.py`**:
  - Unifies `data_dir`, `attachments_dir`, `git_mirrors_dir`, `backups_dir`, `imports_dir`, `keyring_path`, `run_dir`, and `runner_state_dir` under `KB_DATA_DIR=/var/lib/kanban/data` via `AliasChoices` accepting all singular/plural legacy aliases (`KANBAN_ATTACHMENT_DIR`, `KANBAN_ATTACHMENTS_DIR`, `KB_ATTACHMENT_DIR`, `KANBAN_REPO_MIRROR_DIR`, `KANBAN_GIT_MIRRORS_DIR`, `KB_BACKUP_DIR`, `KANBAN_IMPORTS_DIR`, `KANBAN_KEYRING_FILE`, `KB_KEYRING_PATH`, `KB_RUN_DIR`, `KB_RUNNER_STATE_DIR`).

### 2. Storage, Compose, Importer, Exporter, Backup, Cutover & Paste Fixes
- **Attachment, Icon & Avatar Storage**:
  - `kanban/attachments/storage.py`, `kanban/api/v1/attachments.py`, `kanban/services/entity_icons.py`, and `kanban/api/v1/user_settings.py` resolve through `resolve_attachments_dir()` with zero `/tmp` production defaults.
- **Importers & Portable Exporter**:
  - `kanban/importer/plane_importer.py`, `github_importer.py`, `jira_importer.py`, `linear_importer.py`, `kanban/api/v1/admin/imports.py`, `kanban/cli/import_plane.py`, and `kanban/exporter/portable_bundle.py` share `resolve_attachments_dir()` and `resolve_imports_dir()`, eliminating the `KANBAN_ATTACHMENT_DIR` vs `KANBAN_ATTACHMENTS_DIR` split-brain that previously produced 0-byte portable bundle attachments.
- **Git Mirrors & Remote Runner State**:
  - `kanban/repos/mirror.py` resolves via `resolve_git_mirrors_dir()` (`/var/lib/kanban/data/git-mirrors`).
  - `agent/remote_runner/cli.py` + `Dockerfile` (`agent-runner` stage) configure `KB_RUNNER_STATE_DIR=/var/lib/kanban-runner` (`0700`, `65532:65532`) with `VOLUME ["/var/lib/kanban-runner"]` instead of `Path.home() / ".config/kanban-runner"` under `HOME=/nonexistent`.
- **Scheduled Backups, Standalone Entrypoint & Restore Integrity**:
  - `kanban/jobs/scheduled_backup.py`, `kanban/cli/ops.py`, `kanban/ops/backup_service.py`, and `deploy/standalone/entrypoint.py` (`_op_scheduled_backup` + `_op_restore_backup`) archive and restore `attachments/` (both `sha256/` content-addressed blobs and `icons/` custom SVGs) plus `secrets/keyring.json`, verifying SHA-256 digests against `attachments_index.json` during both `verify_backup()` and `restore_backup()`.
  - `deploy/standalone/entrypoint.py` (`external_db` mode) executes `os.execve(cmd[0], cmd, child_env)` instead of `os.execv(...)` and forwards all `KB_*` / `KANBAN_*` storage env vars in `_PASSTHROUGH_ENV_VARS`.
- **Compose Topologies & Cutover Runbook**:
  - `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, and `kanban/standalone/export_service.py` declare persistent named volumes (`attachments_data`, shared `git_mirrors_data` on both API and `agent-runtime`, `backups_data`, `imports_data`) plus `/run/kanban` `tmpfs`, keeping `agent-runtime` strictly off `data_net`.
  - `kanban/standalone/export_service.py` cutover runbook instructs carrying over existing `MASTER_KEK` and `KB_AUTH_PEPPER` from `keyring.json` and explicitly warns never to mint random replacements during DB migration/restore.
- **Canonical Paste Attachment URI**:
  - `kanban/web/src/editor/clipboard/autoConvertPaste.ts` normalizes uploaded paste assets to `attachment://att_<uuid>` (stripping any duplicate `att_` prefix), while `kanban/content/html_to_gfm.py`, `kanban/web/src/editor/media/mediaUrlResolver.ts`, `kanban/web/src/editor/schema.ts`, and `kanban/web/src/features/activity/SafeMarkdownPreview.tsx` preserve all three historical URI forms (`attachment://att_<uuid>`, `attachment://<uuid>`, `/api/v1/attachments/<uuid>`).

### 3. `# CASCADING CONTRACT [<ID>]:` Markers, Docs & Runtime Storage Audit
- Machine-verified `# CASCADING CONTRACT [<ID>]:` markers added across all storage roots (`STOR-01`..`STOR-08`), URI serializers/allowlists/models (`URI-01`..`URI-04`), HKDF/AEAD sites (`CRYP-01`..`CRYP-04`), `Dockerfile`, and Compose manifests.
- Documented Core Invariant #7 in `AGENTS.md` (`GEMINI.md` symlink), module `GEMINI.md` manifests (`kanban/`, `database/`, `agent/`, `mcp/`), and Section 6 + `--attachments-dir` / `--restore-attachments-dir` examples in `docs/PROMOTION_AND_BACKUP.md`.
- `kanban/ops/storage_audit.py` runs in `kanban/app.py` `lifespan`, logging `EPHEMERAL_STORAGE_WARNING [<CONTRACT_ID>]` and exposing `ephemeral_storage_warnings` on `GET /api/v1/system/status` strictly to `SERVER_ADMIN` principals (`[]` for non-admin callers, never leaking host paths). `kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`, and `kanban/web/src/app/useSystemStatus.ts` are synchronized (`check:api` exit `0`).

---

## QA Evidence Inventory (`docs/qa/KAN-584/`)
- `compose-storage-check.txt` - `docker compose config --quiet` exit `0` across root & `deploy/compose`, volume/mount parity across all 5 Compose/exporter specs, and `storage_audit.py` persistent vs `/tmp`/`overlay` warning output.
- `contract-gate-output.txt` - Raw `pytest kanban/tests/contracts/test_storage_and_url_contracts.py -v` (`11 passed`, exit `0`) + `scripts.check_no_dashes --all` (exit `0`).
- `unit-test-results.txt` - Raw backend `pytest` + `coverage report -m` (`95%-100%` across all 27 functionally touched Python modules; `100%` on `storage_audit.py`, `99%` on `storage_contracts.py` and `settings.py`) + frontend `vitest` results (`100%` statements and `>=98.59%` branches across touched frontend files; full 309-file / 4873-test suite `98.7%` stmts / `95%` branches).
- `build-check.txt` - Raw outputs and exit codes (`0`) for `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check-migrations --static-only`, `eslint --max-warnings 0`, `vite build`, `check:api`, and `check_no_dashes --all`.
- `api-specialist-review.md` & `ui-specialist-review.md` - Dual specialist audits (`@api-spec-3` and `@ui-spec-3`).
- `git-diff.patch` & `changed-files-manifest.txt` - Complete diff against `main` and `sha256sum -c` verified file manifest.
