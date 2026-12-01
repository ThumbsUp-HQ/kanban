# Integration Agent Reality-Based Report

- **Ticket:** `KAN-584` (`[KB-STORAGE-CONTRACTS-AND-PERSISTENCE] Fix /tmp Attachment & Backup Data-Loss Bugs, Mount Compose Volumes & Enforce CASCADING CONTRACT Guardrails`)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan584-410bed75`
- **Commit:** `0fbe5247596e07a874cbd58977ce4be2996b07e1`
- **Mode:** Passive Forensic Audit (zero test/build execution, zero git mutations)
- **Overall Quality Rating:** `A`
- **Production Readiness Assessment:** `READY`

## Reality Check Validation

**Files Inspected:**
- `docs/qa/KAN-584/message-to-reality-checker.md`
- `docs/qa/KAN-584/api-specialist-review.md`
- `docs/qa/KAN-584/ui-specialist-review.md`
- `docs/qa/KAN-584/compose-storage-check.txt`
- `docs/qa/KAN-584/contract-gate-output.txt`
- `docs/qa/KAN-584/unit-test-results.txt`
- `docs/qa/KAN-584/build-check.txt`
- Source cross-checks: `kanban/storage_contracts.py`, `kanban/ops/storage_audit.py`, `deploy/standalone/entrypoint.py`, `kanban/web/src/editor/clipboard/autoConvertPaste.ts`

**QA Cross-Validation:**
- Confirmed `@api-spec-3` (`api-specialist-review.md`: `APPROVED`) and `@ui-spec-3` (`ui-specialist-review.md`: `APPROVED`) audits match the raw logs in `build-check.txt`, `contract-gate-output.txt`, `compose-storage-check.txt`, and `unit-test-results.txt`.
- Screenshots: `N/A - Non-UI Storage, Backup & Compose Contract Ticket` (as explicitly specified in `KAN-584`).

## Specification vs. Implementation

1. **Contract Registry & Settings Unification (`kanban/storage_contracts.py`, `kanban/settings.py`):**
   - `STORAGE_CONTRACTS` (`STOR-01`..`STOR-08`), `PERSISTED_URI_CONTRACTS` (`URI-01`..`URI-04`), and `CRYPTO_DERIVATION_CONTRACTS` (`CRYP-01`..`CRYP-04`) are defined with zero `/tmp` production defaults and `AliasChoices` for all singular/plural legacy env aliases.
   - **Status:** PASS

2. **Storage, Compose, Importer, Exporter, Backup, Cutover & Paste Fixes:**
   - `attachments.py`, `entity_icons.py`, `user_settings.py`, `PlaneImporter`/`imports.py`, `portable_bundle.py`, `mirror.py`, `scheduled_backup.py`, and `deploy/standalone/entrypoint.py` (`os.execve` + `attachments_dir`/`keyring_path`) are wired to unified resolvers.
   - `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, and `kanban/standalone/export_service.py` mount `attachments_data`, `git_mirrors_data`, `backups_data`, `imports_data`, and `/run/kanban` tmpfs (`docker compose config --quiet` exit `0`).
   - `autoConvertPaste.ts` normalizes paste fallback URIs to `attachment://att_<uuid>` while preserving compatibility for all 3 historical URI forms.
   - **Status:** PASS

3. **Startup Ephemeral-Mount Detector & CI Parity Gate:**
   - `kanban/ops/storage_audit.py` logs `EPHEMERAL_STORAGE_WARNING [<CONTRACT_ID>]` and surfaces `ephemeral_storage_warnings` on `GET /api/v1/system/status` strictly for `SERVER_ADMIN` callers.
   - `kanban/tests/contracts/test_storage_and_url_contracts.py` passed (`11 passed in 3.60s`, exit `0`).
   - **Status:** PASS

4. **Test, Coverage & Static Gates:**
   - Backend pytest: `99 passed` (`kanban`) + `74 passed` (`agent`), `TOTAL 96%` coverage (`>=95%` met).
   - Frontend vitest: `7 passed (7)`, `95 passed (95)` (`100%` statements, `>=98.59%` branches on touched files).
   - `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check-migrations --static-only`, `eslint --max-warnings 0`, `vite build`, `check:api`, and `scripts.check_no_dashes --all`: all exit `0`.
   - **Status:** PASS
