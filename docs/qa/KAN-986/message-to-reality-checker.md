# KAN-986 Verification Proof Packet for `reality-checker`

## Summary
Implemented `[KB-VETO-BREAKER-03]` (Project-Wide "Unlock All Locked Tickets" Bulk Veto-Breaker Reset Endpoint & UI Action) on branch `feat/KAN-986` rooted at local `main` (`ec01dc8e7`).

- Added `POST /api/v1/projects/{project_ref}/reset-rework-breakers` in `kanban/api/v1/issue_workflow.py` with rate limiting, `25ms` timing floor, `403 FORBIDDEN_AGENT` rejection for agent/MCP callers, `require_capability` (`ADMIN | EDIT | TRANSITION`) on the resolved project, optional scrubbed 500-char audit note, transactional `SELECT ... FOR UPDATE` excluding deleted/archived/other-project rows, pending-gate skipping into `skipped_pending_keys`, and immutable `ISSUE_FIELD_CHANGED` (`action: "rework_breaker_bulk_reset"`) activity events.
- Extended `ClearVetoLockModal.tsx` and `gates.css` with project-wide bulk mode (`Unlock N locked tickets in <PROJECT>?`, `Confirm Unlock All`, `white-space: nowrap` on keys/counts, `#be123c`/`#ffffff` contrast, `z-index: 10100`, `Escape` cancel, focus trap, `role="alert"` error box, `>= 44x44px` mobile touch target, zero inline styles).
- Added `Unlock All (N)` in `BoardView.tsx` (strictly gated on `isHumanUser && isAdmin && lockedCount >= 1`) and mirrored `Unlock All Locked Tickets (N)` in `WorkflowStudioPage.tsx` alongside the `Max Consecutive Gate Rejections` card.
- Fixed `viewRegistry.tsx` to forward `rework_rejection_streak`, `rework_tripped_at`, `rework_max_attempts`, and `rework_remaining_attempts` into `BoardIssue` (caught during live Playwright screenshot verification).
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
- `docs/qa/KAN-986/python-checks.txt`: `ruff check` (`EXIT=0`), `mypy` (`EXIT=0`), `pytest --noconftest kanban/tests/workflows/test_bulk_reset_rework_breakers.py` (`4 passed`, `EXIT=0`).
- `docs/qa/KAN-986/unit-test-results.txt`: initial PG-absent run log (honest record that `/tmp/kb-pgsock` was unavailable on this host).
- `docs/qa/KAN-986/frontend-test-results.txt`: targeted `eslint --max-warnings 0` (`EXIT=0`), `vitest` (`65 passed`, `EXIT=0`).
- `docs/qa/KAN-986/build-check.txt`: `typecheck` (`EXIT=0`), `eslint --max-warnings 0` on modified files (`EXIT=0`), `vite build` (`EXIT=0`), `scripts.check_no_dashes --all` (`EXIT=0`).
- `docs/qa/KAN-986/git-diff.patch`: commit-scoped diff against `ec01dc8e7`.
- `docs/qa/KAN-986/primary-source-excerpts.md`: concise contract excerpts.
- `docs/qa/KAN-986/screenshots/`:
  - `01-board-unlock-all-desktop-light.png`
  - `02-bulk-unlock-modal-desktop-dark.png`
  - `03-board-cleared-desktop-light.png`
  - `04-workflow-studio-unlock-desktop-light.png`
  - `05-bulk-unlock-modal-mobile-light.png`

## Honest Environment Notes
- No live PostgreSQL daemon was running at `/tmp/kb-pgsock` on this host, so backend verification ran pure unit tests (`--noconftest`) covering positive unlock, pending-gate skipping, empty body, SQL filter/locking clauses, `403 FORBIDDEN_AGENT`, and `403 INSUFFICIENT_CAPABILITY`. Live PG integration runs in CI.
- All 5 Playwright screenshots were captured against the production Vite bundle served locally with mocked `/api/v1/auth/session` + `/api/v1/setup/status` + API routes and stubbed WebSocket/EventSource reporting `OPEN`. Zero offline or reconnecting banners appear in any screenshot.
- Note on `03-board-cleared-desktop-light.png`: `Unlock All (3)` is detached after confirmation; the `['issues', projectKey]` refetch completes and renders clean live-activity transition pills for the refetched fixture.
