# KAN-985 Verification Packet for Reality Checker

## Scope
Branch `feat/kan985` branched from local `main` (`519c54030`). Strictly modified only:
- `kanban/web/src/features/board/BoardCard.tsx`
- `kanban/web/src/features/board/BoardCard.test.tsx`
- `kanban/web/src/features/drawer/IssueSurface.tsx`
- `kanban/web/src/features/drawer/IssueSurface.test.tsx`
- `docs/qa/KAN-985/*`

`IssueSurface.css`, `PropertiesRail.css`, and `AssigneesRow.tsx` were NOT touched (disjoint from KAN-932).

## Summary of Changes

### 1. `kanban/web/src/features/board/BoardCard.tsx`
- Added `draggable={false}` to:
  - `<a className="board-card-key mono" draggable={false}>`
  - `<a className="board-card-summary-link" draggable={false}>`
  - `<span className="board-card-priority-icon" role="img" draggable={false}>`
  - Note: child `<UserAvatar>` already renders `<img draggable={false} />` in `UserAvatar.tsx`.
- Preserved `href`, right-click, middle-click, `Cmd/Ctrl+Click`, and keyboard `Enter`.
- Did NOT suppress `dragstart` at the card root.
- Added `didDragRef` guard set passively on `onDragStart` (both root `onDragStart` and Pragmatic DnD `draggableFactory` `onDragStart` callback) and reset on `onPointerDown`. Checked `e.defaultPrevented || didDragRef.current` in both `handleAnchorClick` and `handleCardClick` to block synthetic post-drag click navigation.
- Kept normal `user-select` and mobile `touch-action` scroll safety untouched.

### 2. `kanban/web/src/features/drawer/IssueSurface.tsx`
- Added `OUTSIDE_DISMISS_GUARD_SELECTOR`, `OUTSIDE_DISMISS_DRAG_THRESHOLD_PX = 6`, and `isEventInsideDismissGuard(event, root)` checking `event.composedPath()`, `!target.isConnected`, `root.contains(target)`, and negative guard selectors:
  - `#kb-hint-root`, `[role="dialog"]`, `[role="alertdialog"]`, `[role="menu"]`, `[role="listbox"]`, `.kb-modal-backdrop`, `.veto-clear-modal-backdrop`, `.kb-command-palette`, `.kb-toast`
  - `.board-card`, `[data-issue-key]`, `.list-view-row`, `.table-view-row`
- Extracted `closeSurface(restoreFocus: boolean)` helper so `handleClose()` (used by `Escape` and `->` button) restores focus while outside-click dismiss calls `closeSurface(false)` without stealing focus back to the trigger card.
- Strictly when `mode === 'drawer'`, attached `pointerdown` (capture), `pointercancel` (capture), and `click` (bubble) listeners on `document`:
  - Tracks `pointerDownOriginRef = { x, y, pointerId, insideGuard, selectionText }`.
  - Ignores non-primary pointers (`!event.isPrimary`) and non-primary mouse buttons (`event.button !== 0`).
  - Requires BOTH `pointerdown` and `click` outside guards; blocks detached DOM nodes (`!target.isConnected`) from portaled menus unmounting on click.
  - Enforces `>= 6px` drag movement only when a matching `pointerdown` origin was recorded (so bare `fireEvent.click()` in jsdom works).
  - Blocks dismiss when an active non-empty text selection is anchored inside `rootRef.current` or changed during the gesture.
  - Respects unsaved description edit guard (`hasUnsavedDescriptionEdit`) and runs idempotently (`hasOutsideDismissedRef`).
  - Keeps `Escape` closing innermost popover/modal first.

## Automated Verification Evidence
- **Unit Tests (`docs/qa/KAN-985/unit-test-results.txt`):**
  - Command: `pnpm --dir kanban/web test:unit BoardCard IssueSurface --coverage`
  - Result: **7 test files passed (7), 176 tests passed (176)**.
  - Per-file coverage on changed source files:
    - `BoardCard.tsx`: 96.59% statements, 94.78% branches, 91.11% functions, 96.46% lines (uncovered lines 604-606, 813-818 are pre-existing).
    - `IssueSurface.tsx`: 98.83% statements, 93.75% branches, 99.37% functions, 99.32% lines.
  - Note on exit code: `VITEST_EXIT=1` is solely because vitest enforces the repo-wide 95% global coverage threshold across unrelated untested files when running only the `BoardCard` and `IssueSurface` test subset.
- **Typecheck / Lint / Build / Dash Check (`docs/qa/KAN-985/build-check.txt`):**
  - `TYPECHECK_EXIT=0` (`tsc -b --noEmit`)
  - `ESLINT_EXIT=0` (`eslint --max-warnings 0` on all 4 changed TS/TSX files)
  - `BUILD_EXIT=0` (`tsc -b && vite build`, built in 1.64s)
  - `DASHES_EXIT=0` (`uv run python -m scripts.check_no_dashes --all`)

## Visual & E2E Proof (`docs/qa/KAN-985/screenshots/`)
Captured with headless Chromium against the built `kanban/web/dist` bundle with API fixtures:
- `desktop-01-peek-open.png` (1440x900): `KAN-101` peek drawer open over board.
- `desktop-02-peek-dismissed.png` (1440x900): Peek drawer cleanly dismissed after clicking whitespace outside the drawer (logged at `x=240, y=160` in `.kb-sidebar-scroll-region`).
- `desktop-03-card-drag-from-summary.png` (1440x900): `KAN-101` actively dragging via Pragmatic DnD starting from its summary text link (`draggable="false"` on both `.board-card-key` and `.board-card-summary-link`), with no native browser URL drag ghost and `post-drag drawerVisible: false`.
- `mobile-01-board.png` (390x844): Mobile board rendering with `draggable="false"` verified on key and summary anchors.
- `mobile-02-peek-open.png` (390x844): Mobile peek drawer opened cleanly via tapping the summary link.

## Specialist Reviews
- `docs/qa/KAN-985/api-specialist-review.md`: `N/A - UI-Only Ticket`
