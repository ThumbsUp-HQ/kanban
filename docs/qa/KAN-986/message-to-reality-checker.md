# KAN-986 Verification Proof Packet for `reality-checker` (`r3`)

## `#c2` Bounce Resolution Map
- **Fix #1 (DoD-3 `build-check.txt`):** `docs/qa/KAN-986/build-check.txt` now contains raw outputs for `make check` (`7/7` static gates, `MAKE_CHECK_EXIT=0`), `pnpm --dir kanban/web typecheck` (`TYPECHECK_EXIT=0`), and `pnpm --dir kanban/web build` (`BUILD_EXIT=0`).
- **Fix #2 (Previously failing full-suite Vitest specs):** Re-ran both `markdownPasteUtils.test.ts` (5 tests, 12ms) and `ReportExportModal.test.tsx` (25 tests, 539ms) standalone at `348be2e54` -> `30 passed (30)`, `TWO_SPECS_EXIT=0`, proving those prior parallel-run failures pre-date and are unrelated to KAN-986. Also recorded targeted `pnpm --dir kanban/web test:unit BoardView` (`29 passed`, `BOARDVIEW_EXIT=0`). Raw output saved in `docs/qa/KAN-986/unit-test-results.txt`.
- **Fix #3 (Real PG16/RLS integration test):** Added `test_bulk_reset_rework_breakers_real_pg16_rls_and_audit` (`@pytest.mark.committed_db`) in `kanban/tests/workflows/test_bulk_reset_rework_breakers.py`. It boots against a hardened hermetic `pgvector/pgvector:pg16` container (`scripts/testdb_up.sh`, isolated `KB_TEST_PGSOCKET_DIR=/tmp/kb-pgsock-kan986-r3`, Alembic head `p6_72_customizable_rework_breaker_bounds`, torn down after), exercises the real HTTP endpoint `POST /api/v1/projects/BLK1/reset-rework-breakers` (`FOR UPDATE`, `FORCE RLS`, `skipped_pending_keys`, cross-project isolation against `BLK2`, `MEMBER` `403`, and immutable `ISSUE_FIELD_CHANGED` / `rework_breaker_bulk_reset` rows in `activity_records` with runtime-assembled synthetic secret redacted by `scrub_text`). Result: `6 passed in 2.55s` (`-W error`, `PYTEST_EXIT=0`, 100% statement coverage on `api_bulk_reset_rework_breakers` `issue_workflow.py:569-655`, only partial branch `592->595`).
- **Fix #4 (`isHumanUser` / `['me']` query verification):** Verified `kanban/web/src/app/AppShell.tsx:266-277` globally fetches and caches `qk.me()` (`['me']`) via `GET /api/v1/auth/me` with `enabled: !isPublicRoute && isAuthReady` and `staleTime: 60000` (and `kanban/web/src/app/routes.tsx:831`, `2518`, `2548` share the same key). Therefore `BoardView.tsx:88` and `WorkflowStudioPage.tsx:112` using `useQuery({ queryKey: qk.me(), enabled: false })` safely read the globally populated `['me']` cache without duplicate `/auth/me` requests.

## Summary
Implemented `[KB-VETO-BREAKER-03]` (Project-Wide "Unlock All Locked Tickets" Bulk Veto-Breaker Reset Endpoint & UI Action) on branch `fix/kan986-r3` rooted at `main` (`348be2e544aee99a58ff67fe2ef41e95dd935326`).

- `POST /api/v1/projects/{project_ref}/reset-rework-breakers` in `kanban/api/v1/issue_workflow.py:569-655` enforces rate limiting, `25ms` timing floor, `403 FORBIDDEN_AGENT` for agent/MCP callers, `require_capability` (`ADMIN | EDIT | TRANSITION`), scrubbed 500-char audit note, transactional `SELECT ... FOR UPDATE` excluding deleted/archived/other-project rows, pending-gate skipping into `skipped_pending_keys`, and immutable `ISSUE_FIELD_CHANGED` (`action: "rework_breaker_bulk_reset"`) activity events.
- Extended `ClearVetoLockModal.tsx` and `gates.css` with project-wide bulk mode (`Unlock N locked tickets in <PROJECT>?`, `Confirm Unlock All`, `white-space: nowrap`, `#be123c`/`#ffffff` contrast, `z-index: 10100`, `Escape` cancel, focus trap, `role="alert"` error box, `>= 44x44px` mobile touch target, zero inline styles).
- Added `Unlock All (N)` in `BoardView.tsx` (`isHumanUser && isAdmin && lockedCount >= 1`) and mirrored `Unlock All Locked Tickets (N)` in `WorkflowStudioPage.tsx`.
- Fixed `viewRegistry.tsx` to forward `rework_rejection_streak`, `rework_tripped_at`, `rework_max_attempts`, and `rework_remaining_attempts` into `BoardIssue`.
- Fixed cache invalidation prefix in `BoardView.tsx` and `WorkflowStudioPage.tsx` to `['issues', projectKey]`.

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

## Screenshots
- `docs/qa/KAN-986/screenshots/01-board-unlock-all-desktop-light.png`
- `docs/qa/KAN-986/screenshots/02-bulk-unlock-modal-desktop-dark.png`
- `docs/qa/KAN-986/screenshots/03-board-cleared-desktop-light.png` (`BEFORE_LOCKED_PILLS=3`, `AFTER_TRIPPED_PILLS=0`, `AFTER_VETOED_PILLS=0`, `OFFLINE_BANNERS=0`, `CONSOLE_ERRORS=0`, `PAGE_ERRORS=0`)
- `docs/qa/KAN-986/screenshots/04-workflow-studio-unlock-desktop-light.png`
- `docs/qa/KAN-986/screenshots/05-bulk-unlock-modal-mobile-light.png`

## Verification Artifacts & Follow-Ups
- `docs/qa/KAN-986/unit-test-results.txt`
- `docs/qa/KAN-986/build-check.txt`
- `docs/qa/KAN-986/git-diff.patch`
- `docs/qa/KAN-986/changed-files-manifest.txt`
- `docs/qa/KAN-986/manifest-verify.txt` (`SHA256SUM_EXIT=0`, `FAILED_COUNT=0`)
- Historical note: `frontend-test-results.txt` and `python-checks.txt` are retained as historical r1 snapshots superseded by `unit-test-results.txt` and `build-check.txt`.
- Specialist review files (`api-specialist-review.md`, `ui-specialist-review.md`) are preserved untouched for fresh replacement against merged HEAD.
- Follow-up: remove `apiFetch as unknown as ...` cast in `ClearVetoLockModal.tsx:156` once OpenAPI types are regenerated.
- Follow-up: `WorkflowStudioPage.tsx:127-133` counts locked issues via `fetchAllBoardIssues(..., { maxPages: 10 })` (1,000-issue cap); consider a dedicated count endpoint for very large projects.
