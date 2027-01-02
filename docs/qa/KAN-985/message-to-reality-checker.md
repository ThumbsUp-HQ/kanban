# KAN-985 Verification Packet for Reality Checker

## First-Step Direct Read List (Start Here)

1. **`repo_read_file`** these two files FIRST:
   - `docs/qa/KAN-985/primary-source-excerpts.md` (`209` lines; programmatically extracted from disk, `VERIFIED_LINES=175`, `EXCERPT_MISMATCHES=0`): full verbatim `OUTSIDE_DISMISS_GUARD_SELECTOR`, `OUTSIDE_DISMISS_DRAG_THRESHOLD_PX = 6`, full `isEventInsideDismissGuard` (`IssueSurface.tsx:67-118`), `hasOutsideDismissedRef` reset and `pointerdown`/`pointercancel`/`click` listeners (`IssueSurface.tsx:653-762`), and verbatim `.clear-veto-modal-backdrop` (`ClearVetoLockModal.tsx:185-189`, `gates.css:765-772`).
   - `docs/qa/KAN-985/ui-specialist-review.md` (note: will be replaced fresh against the final merged commit SHA).
2. **`repo_view_image`** these 4 cross-device/theme captures FIRST (exact filenames on disk):
   - `docs/qa/KAN-985/screenshots/mobile-light-01-drawer-open.png` (`390x844` Light)
   - `docs/qa/KAN-985/screenshots/mobile-light-02-drawer-dismissed.png` (`390x844` Light)
   - `docs/qa/KAN-985/screenshots/tablet-light-01-drawer-open.png` (`768x1024` Light)
   - `docs/qa/KAN-985/screenshots/desktop-dark-01-drawer-open.png` (`1440x900` Dark)
3. Additional Desktop Light captures (`1440x900`):
   - `docs/qa/KAN-985/screenshots/desktop-light-01-drawer-open.png`
   - `docs/qa/KAN-985/screenshots/desktop-light-02-drawer-dismissed.png`
   - `docs/qa/KAN-985/screenshots/desktop-light-03-mid-drag.png` (recaptured with `KAN-142` fully in frame, `selection_len=0`)
   - `docs/qa/KAN-985/screenshots/desktop-light-04-second-card-switch.png` (`?peek=KAN-143`, `Verify LDAPS certificate pinning`)
   - `docs/qa/KAN-985/screenshots/desktop-light-05-full-mode-persists.png` (`FULL_MODE_PERSISTS_AFTER_WHITESPACE_CLICK: true`)

Manifest count: **21 files** in `docs/qa/KAN-985/changed-files-manifest.txt` (`sha256sum -c` OK, `0 FAILED`).

## Ticket Typo vs Real Repo Selector & Test Paths

- **Backdrop selector:** Real production class is `.clear-veto-modal-backdrop` (`ClearVetoLockModal.tsx:186`, `gates.css:766`). Ticket typo `.veto-clear-modal-backdrop` has **0 matches** in `kanban/web/src/` (`TYPO_GREP_CHECK=PASS`).
- **BoardCard test path:** Actual file is `kanban/web/src/features/board/BoardCard.test.tsx` (co-located convention, NOT `__tests__/BoardCard.test.tsx`).
- **IssueSurface test path:** Actual file is `kanban/web/src/features/drawer/IssueSurface.test.tsx` (co-located convention, NOT `__tests__/IssueSurface.test.tsx`).

## Intentional Safety Rationale

- **`!target.isConnected` (`kanban/web/src/features/drawer/IssueSurface.tsx:105`):** Clicking an item inside a portaled menu/popover/modal may synchronously unmount the portal before the bubble-phase `document` `click` listener runs. Treating detached nodes as inside the guard prevents portaled actions from accidentally dismissing the peek drawer behind them.
- **`hasOutsideDismissedRef` (`kanban/web/src/features/drawer/IssueSurface.tsx:654-659, 706, 755`):** Ensures a single outside-click gesture calls `closeSurface(false)` idempotently. Explicitly reset to `false` (with `pointerDownOriginRef.current = null`) in a `useEffect` keyed on `[mode, issueKey]`.

## Scope & Diff Range

- `docs/qa/KAN-985/git-diff.patch`: cumulative diff from `522d8a428^1..HEAD` across the 4 KAN-985 code/test files:
  - `kanban/web/src/features/board/BoardCard.tsx`
  - `kanban/web/src/features/board/BoardCard.test.tsx`
  - `kanban/web/src/features/drawer/IssueSurface.tsx`
  - `kanban/web/src/features/drawer/IssueSurface.test.tsx`
- Read-only QA gate environment note: all verification logs are pre-generated locally and committed in `docs/qa/KAN-985/`.

## Automated Verification Evidence

- **Unit Tests & Selector Grep (`docs/qa/KAN-985/unit-test-results.txt`):**
  - `TYPO_GREP_CHECK=PASS` (0 matches for `veto-clear-modal-backdrop` in `kanban/web/src/`).
  - `VITEST_UNIT_EXIT=0` (`pnpm --dir kanban/web exec vitest run BoardCard IssueSurface`).
  - `VITEST_SCOPED_COV_EXIT=0` (`COVERAGE_INCLUDE="src/features/board/BoardCard.tsx,src/features/drawer/IssueSurface.tsx"`).
  - **7 test files passed (7), 179 tests passed (179)**.
  - `All files`: **98.31%** stmts, **94.06%** branch, **97.54%** funcs, **98.65%** lines.
  - `BoardCard.tsx`: **96.59%** stmts, **94.78%** branch, **91.11%** funcs, **96.46%** lines (uncovered `604-606,813-818` pre-existing).
  - `IssueSurface.tsx`: **98.83%** stmts, **93.75%** branch, **99.37%** funcs, **99.32%** lines.
  - `OVERALL_EXIT=0`.
  - Key KAN-985 tests in `kanban/web/src/features/drawer/IssueSurface.test.tsx`:
    - `< 6px` (`3px`) positive outside-click dismiss
    - `>= 6px` (`8px` and exact `6px` boundary) `pointermove` drag-bail negative test
    - `switches ?peek= to a second .board-card without calling onClose or leaving the old drawer stuck`
    - `resets hasOutsideDismissedRef when reopening peek for the same issueKey after whitespace dismiss`
    - `does NOT dismiss when clicking inside drawer, portals, alertdialog, toast, cards, or rows` (uses real `.clear-veto-modal-backdrop`)
    - `stays open on whitespace click in mode="full" and mode="split"`
- **Build Checks (`docs/qa/KAN-985/build-check.txt`):**
  - `TYPECHECK_EXIT=0`, `LINT_EXIT=0`, `BUILD_EXIT=0`, `DASHES_EXIT=0`, `OVERALL_EXIT=0`.
- **Playwright Run Log (`docs/qa/KAN-985/playwright-run.log`):**
  - `DRAG_ATTRS_DESKTOP: {"keyDraggable":"false","summaryDraggable":"false"}`
  - `POST_DRAG_DRAWER_VISIBLE: false`
  - `FULL_MODE_PERSISTS_AFTER_WHITESPACE_CLICK: true`
  - `MID_DRAG_STATE: realtime_chips=0 selection_len=0`
  - `SUMMARY: console_errors=0 page_errors=0 realtime_chips=0`
  - `PLAYWRIGHT_EXIT=0`, `PLAYWRIGHT_MID_DRAG_EXIT=0`.

## Specialist Reviews

- `docs/qa/KAN-985/api-specialist-review.md`: `N/A - UI-Only Ticket`
- `docs/qa/KAN-985/ui-specialist-review.md`: Preserved intact; will be replaced fresh against the final merged commit SHA.
