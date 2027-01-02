# KAN-986 Verification Proof Packet for `reality-checker`

## Summary
Implemented `[KB-VETO-BREAKER-03]` (Project-Wide "Unlock All Locked Tickets" Bulk Veto-Breaker Reset Endpoint & UI Action) on branch `fix/kan986-r2` rooted at `main` (`458811a16b1b07657126d91d6a87a3e24840cdae`).

- Added `POST /api/v1/projects/{project_ref}/reset-rework-breakers` in `kanban/api/v1/issue_workflow.py:576-646` with rate limiting, `25ms` timing floor, `403 FORBIDDEN_AGENT` rejection for agent/MCP callers, `require_capability` (`ADMIN | EDIT | TRANSITION`) on the resolved project, optional scrubbed 500-char audit note, transactional `SELECT ... FOR UPDATE` excluding deleted/archived/other-project rows, pending-gate skipping into `skipped_pending_keys`, and immutable `ISSUE_FIELD_CHANGED` (`action: "rework_breaker_bulk_reset"`) activity events.
- Extended `ClearVetoLockModal.tsx` and `gates.css` with project-wide bulk mode (`Unlock N locked tickets in <PROJECT>?`, `Confirm Unlock All`, `white-space: nowrap` on keys/counts, `#be123c`/`#ffffff` contrast, `z-index: 10100`, `Escape` cancel, focus trap, `role="alert"` error box, `>= 44x44px` mobile touch target, zero inline styles).
- Added `Unlock All (N)` in `BoardView.tsx` (strictly gated on `isHumanUser && isAdmin && lockedCount >= 1`) and mirrored `Unlock All Locked Tickets (N)` in `WorkflowStudioPage.tsx` alongside the `Max Consecutive Gate Rejections` card.
- Fixed `viewRegistry.tsx` to forward `rework_rejection_streak`, `rework_tripped_at`, `rework_max_attempts`, and `rework_remaining_attempts` into `BoardIssue`.
- Fixed cache invalidation prefix in `BoardView.tsx` and `WorkflowStudioPage.tsx` to `['issues', projectKey]` so filtered and unfiltered issue queries both refresh after bulk unlock.

## Turn-1 Primary Source Files
- `kanban/api/v1/issue_workflow.py`
- `kanban/tests/workflows/test_bulk_reset_rework_breakers.py`
- `kanban/web/src/features/gates/ClearVetoLockModal.tsx`
- `kanban/web/src/features/gates/gates.css`
- `kanban/web/src/features/gates/index.ts`
- `kanban/web/src/features/board/BoardView.tsx`
- `kanban/web/src/features/board/board.css`
- `kanban/web/src/features/board/BoardView.test.tsx`
- `kanban/web/src/features/views/viewRegistry.tsx`
- `kanban/web/src/features/workflows/WorkflowStudioPage.tsx`
- `kanban/web/src/features/workflows/__tests__/WorkflowStudioPage.test.tsx`

## Test & Verification Artifacts
- `docs/qa/KAN-986/unit-test-results.txt`:
  - Pytest (`kanban/tests/workflows/test_bulk_reset_rework_breakers.py`) executed against a hardened hermetic `pgvector/pgvector:pg16` container booted via `scripts/testdb_up.sh` (isolated `KB_TEST_PGSOCKET_DIR=/tmp/kb-pgsock-kan986-r2`, Alembic head `p6_72_customizable_rework_breaker_bounds`, torn down after): `5 passed in 0.80s` (`-W error`, `PYTEST_EXIT=0`), including the new `test_bulk_reset_rework_breakers_scrubs_secret_in_note` test asserting `scrub_text` redacts a runtime-assembled synthetic token. `api_bulk_reset_rework_breakers` (`issue_workflow.py:576-646`) has 100% statement coverage (only partial branch `592->595` for whitespace-only note).
  - Targeted Vitest (`BoardView.test.tsx` 29 tests + `WorkflowStudioPage.test.tsx` 22 tests): `51 passed` (`TARGETED_VITEST_TESTS_EXIT=0`). Strengthened tests assert locked `GateStatusPill` elements (`gate-tripped-KAN-10`, `gate-tripped-KAN-11`) exist before unlock and clear after unlock, `announce('Unlocked ... tickets')`, `skipped_pending_keys` toast (`role="alert"`), error `role="alert"` inside modal keeping locks intact, and agent/non-admin hiding `Unlock All Locked Tickets` in `WorkflowStudioPage`.
  - Full Vitest suite (`--coverage`, 353 files): `351 passed | 2 failed` (`5551 passed | 2 failed`). The 2 failures are unrelated to KAN-986 (`markdownPasteUtils.test.ts` `<50ms` timing check under load and `ReportExportModal.test.tsx:1067`).
- `docs/qa/KAN-986/build-check.txt`: full `make check` (`7/7` static gates: `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`).
- `docs/qa/KAN-986/git-diff.patch`: diff against `458811a16b1b07657126d91d6a87a3e24840cdae`.
- `docs/qa/KAN-986/changed-files-manifest.txt`: SHA-256 manifest verified with `sha256sum -c` (0 FAILED).
- `docs/qa/KAN-986/screenshots/`:
  - `01-board-unlock-all-desktop-light.png`
  - `02-bulk-unlock-modal-desktop-dark.png`
  - `03-board-cleared-desktop-light.png` (recaptured against production Vite bundle: `BEFORE_LOCKED_PILLS=3`, `AFTER_TRIPPED_PILLS=0`, `AFTER_VETOED_PILLS=0`, `OFFLINE_BANNERS=0`, `CONSOLE_ERRORS=0`, `PAGE_ERRORS=0`; visually inspected via `read_file`)
  - `04-workflow-studio-unlock-desktop-light.png`
  - `05-bulk-unlock-modal-mobile-light.png`

## Follow-Up Notes
- `ClearVetoLockModal.tsx:156` retains an `apiFetch as unknown as ...` cast until OpenAPI types are regenerated.
- `WorkflowStudioPage.tsx:127-133` counts locked issues via `fetchAllBoardIssues(..., { maxPages: 10 })` (1,000-issue cap); consider a dedicated count endpoint for very large projects.
- `docs/qa/KAN-986/api-specialist-review.md` citation corrected from `issue_workflow.py:31-42` to `issue_workflow.py:576-587`; both specialist review files are left intact for fresh replacement against merged HEAD.
