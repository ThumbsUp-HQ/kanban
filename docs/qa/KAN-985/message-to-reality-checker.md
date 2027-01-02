# KAN-985 Verification Packet for Reality Checker (Round 4 Prep)

## 1. Verbatim Primary-Source Citations

### `hasOutsideDismissedRef` Reset (`kanban/web/src/features/drawer/IssueSurface.tsx:654-659`)
```tsx
  const hasOutsideDismissedRef = useRef(false);

  useEffect(() => {
    hasOutsideDismissedRef.current = false;
    pointerDownOriginRef.current = null;
  }, [mode, issueKey]);
```
Verified by explicit test `resets hasOutsideDismissedRef when reopening peek for the same issueKey after whitespace dismiss` in `kanban/web/src/features/drawer/IssueSurface.test.tsx` (open `KAN-142` -> dismiss via whitespace click [`dismissSpy` = 1] -> re-open same `KAN-142` -> dismiss via whitespace click again [`dismissSpy` = 2]).

### Real Production Backdrop Class (`clear-veto-modal-backdrop`)
`OUTSIDE_DISMISS_GUARD_SELECTOR` in `kanban/web/src/features/drawer/IssueSurface.tsx:74` uses `.clear-veto-modal-backdrop` (NOT the dead typo `.veto-clear-modal-backdrop`). Verbatim definitions:

- `kanban/web/src/features/gates/ClearVetoLockModal.tsx:185-188`:
  ```tsx
    <div
      className="clear-veto-modal-backdrop"
      role="presentation"
      data-testid="clear-veto-lock-backdrop"
  ```
- `kanban/web/src/features/gates/gates.css:766-768`:
  ```css
  .clear-veto-modal-backdrop {
    position: fixed;
    inset: 0;
  ```
- `git grep -n "veto-clear-modal-backdrop" kanban/web/src/` returns **0 matches** (raw output at the top of `docs/qa/KAN-985/unit-test-results.txt`, `TYPO_GREP_CHECK=PASS`).

### Exact 9 Screenshot Filenames in `docs/qa/KAN-985/screenshots/`
1. `desktop-dark-01-drawer-open.png`
2. `desktop-light-01-drawer-open.png`
3. `desktop-light-02-drawer-dismissed.png`
4. `desktop-light-03-mid-drag.png`
5. `desktop-light-04-second-card-switch.png`
6. `desktop-light-05-full-mode-persists.png`
7. `mobile-light-01-drawer-open.png`
8. `mobile-light-02-drawer-dismissed.png`
9. `tablet-light-01-drawer-open.png`

## 2. Co-Located Test Path Honesty & `!target.isConnected` Rationale
- Pre-existing `IssueSurface.test.tsx` lives at `kanban/web/src/features/drawer/IssueSurface.test.tsx` (co-located convention; `kanban/web/src/features/drawer/__tests__/` holds only `CommentEditorMobile.test.tsx`, `permissions.test.ts`, and `useIssueSurfaceRoute.test.ts`).
- `!target.isConnected` (`kanban/web/src/features/drawer/IssueSurface.tsx:105`): Clicking an item inside a portaled menu/popover/modal may synchronously unmount the portal before the bubble-phase `document` `click` listener runs. Treating detached nodes as inside the guard prevents portaled actions from accidentally dismissing the peek drawer behind them.

## 3. Scope
Branch `fix/kan985-r2` rebased onto `main` (`d8989a3b0`).
Cumulative diff in `docs/qa/KAN-985/git-diff.patch` (from `522d8a428^1`):
- `kanban/web/src/features/board/BoardCard.tsx`
- `kanban/web/src/features/board/BoardCard.test.tsx`
- `kanban/web/src/features/drawer/IssueSurface.tsx`
- `kanban/web/src/features/drawer/IssueSurface.test.tsx`

## 4. Round-4 Prep Additions
- Added `resets hasOutsideDismissedRef when reopening peek for the same issueKey after whitespace dismiss` in `kanban/web/src/features/drawer/IssueSurface.test.tsx` (complements existing `< 6px` dismiss, `>= 6px` `pointermove` 8px/6px bail, and second-card `?peek=KAN-142 -> KAN-143` switch tests).
- No UI code changed, so the existing 9 visually inspected screenshots in `docs/qa/KAN-985/screenshots/` and `docs/qa/KAN-985/playwright-run.log` (`SUMMARY: console_errors=0 page_errors=0 realtime_chips=0`, `PLAYWRIGHT_EXIT=0`) remain valid and exact.

## 5. Automated Verification Evidence
- **Unit Tests & Selector Grep (`docs/qa/KAN-985/unit-test-results.txt`):**
  - `TYPO_GREP_CHECK=PASS` (0 matches for `veto-clear-modal-backdrop` in `kanban/web/src/`).
  - `VITEST_UNIT_EXIT=0` (`pnpm --dir kanban/web exec vitest run BoardCard IssueSurface`).
  - `VITEST_SCOPED_COV_EXIT=0` (`COVERAGE_INCLUDE="src/features/board/BoardCard.tsx,src/features/drawer/IssueSurface.tsx"`).
  - **7 test files passed (7), 179 tests passed (179)**.
  - `All files`: **98.31%** stmts, **94.06%** branch, **97.54%** funcs, **98.65%** lines.
  - `BoardCard.tsx`: **96.59%** stmts, **94.78%** branch, **91.11%** funcs, **96.46%** lines (uncovered `604-606,813-818` pre-existing).
  - `IssueSurface.tsx`: **98.83%** stmts, **93.75%** branch, **99.37%** funcs, **99.32%** lines.
  - `OVERALL_EXIT=0`.
- **Build Checks (`docs/qa/KAN-985/build-check.txt`):**
  - `TYPECHECK_EXIT=0`, `LINT_EXIT=0`, `BUILD_EXIT=0`, `DASHES_EXIT=0`, `OVERALL_EXIT=0`.

## 6. Specialist Reviews
- `docs/qa/KAN-985/api-specialist-review.md`: `N/A - UI-Only Ticket`
- `docs/qa/KAN-985/ui-specialist-review.md`: Left ready for coordinator complete fresh replacement (no stale Round-1 filenames or SHAs).
