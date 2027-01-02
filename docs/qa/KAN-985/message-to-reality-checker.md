# KAN-985 Verification Packet for Reality Checker (Round 3 Remediation)

## 1. Proof of Real Production Backdrop Class (`clear-veto-modal-backdrop`)
`OUTSIDE_DISMISS_GUARD_SELECTOR` in `kanban/web/src/features/drawer/IssueSurface.tsx:74` uses the real production class **`.clear-veto-modal-backdrop`** (NOT the dead typo `.veto-clear-modal-backdrop`). Verbatim primary-source definitions:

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
- `git grep -n "veto-clear-modal-backdrop" kanban/web/src/` returns **0 matches** (raw output recorded at the top of `docs/qa/KAN-985/unit-test-results.txt`, `TYPO_GREP_CHECK=PASS`).

## 2. Co-Located Test Path Honesty
This repository's pre-existing `IssueSurface.test.tsx` lives at the co-located path:
- `kanban/web/src/features/drawer/IssueSurface.test.tsx` (NOT `kanban/web/src/features/drawer/__tests__/IssueSurface.test.tsx`).

`kanban/web/src/features/drawer/__tests__/` contains only `CommentEditorMobile.test.tsx`, `permissions.test.ts`, and `useIssueSurfaceRoute.test.ts`. We did not duplicate the 3,888-line `IssueSurface.test.tsx` file.

## 3. Intentional Safety Rationale for `!target.isConnected` and `hasOutsideDismissedRef`
- **`!target.isConnected` (`kanban/web/src/features/drawer/IssueSurface.tsx:105`):** When a user clicks an item inside a portaled menu, popover, or modal (e.g., dropdown option or confirmation button) and React unmounts that portal node synchronously before the bubble-phase `document` `click` listener runs, `event.target` is detached from the DOM (`isConnected === false`). Treating detached nodes as inside the guard prevents clicking a portaled action from accidentally dismissing the peek drawer behind it.
- **`hasOutsideDismissedRef` (`kanban/web/src/features/drawer/IssueSurface.tsx:654-659, 706, 755`):** Ensures a single outside-click gesture calls `closeSurface(false)` idempotently (even if duplicate/synthetic clicks fire before the drawer unmounts). It is explicitly reset to `false` (along with `pointerDownOriginRef.current = null`) in a `useEffect` keyed on `[mode, issueKey]`, so switching `?peek=` to a second issue or reopening the drawer always restores outside-click dismiss cleanly.

## 4. Scope
Branch `fix/kan985-r2` rebased onto `main` (`006ed564f`).
Owned code & test files in `docs/qa/KAN-985/git-diff.patch` (cumulative diff from `522d8a428^1`):
- `kanban/web/src/features/board/BoardCard.tsx`
- `kanban/web/src/features/board/BoardCard.test.tsx`
- `kanban/web/src/features/drawer/IssueSurface.tsx`
- `kanban/web/src/features/drawer/IssueSurface.test.tsx`

## 5. Round-3 Fixes Applied (Addressing Reality Checker Grade B- `#c2`)
1. Verified and cited verbatim `ClearVetoLockModal.tsx:186` and `gates.css:766` for `.clear-veto-modal-backdrop`; recorded `0` matches for `.veto-clear-modal-backdrop` in `kanban/web/src/` at the top of `docs/qa/KAN-985/unit-test-results.txt`.
2. Documented co-located `kanban/web/src/features/drawer/IssueSurface.test.tsx` path honesty and `!target.isConnected` / `hasOutsideDismissedRef` safety invariants above.
3. Added explicit positive second-card click test in `kanban/web/src/features/drawer/IssueSurface.test.tsx`:
   - `switches ?peek= to a second .board-card without calling onClose or leaving the old drawer stuck`
   - Uses `createMemoryRouter` + `RouterProvider` with two `.board-card` elements (`KAN-142` and `KAN-143`) and asserts:
     - Clicking `.board-card[data-issue-key="KAN-143"]` does NOT call `onClose`.
     - URL switches cleanly from `?layout=board&peek=KAN-142` to `?layout=board&peek=KAN-143`.
     - Drawer updates to `Verify LDAPS certificate pinning` and removes `Harden Multi-Card OIDC & LDAPS Auth Studio` (no stuck old drawer).
     - After switching `issueKey`, `hasOutsideDismissedRef` resets so clicking whitespace dismisses `KAN-143` (`onClose` called once).
   - Complements existing explicit `>= 6px` (`8px` and exact `6px` boundary) `pointermove` drag-bail test and `< 6px` (`3px`) positive dismiss test.
4. Added 2 new desktop screenshots (`desktop-light-04-second-card-switch.png` and `desktop-light-05-full-mode-persists.png`) so all 4 core behaviors are visually proven alongside dark/tablet/mobile captures.

## 6. Automated Verification Evidence
- **Unit Tests & Selector Grep (`docs/qa/KAN-985/unit-test-results.txt`):**
  - `TYPO_GREP_CHECK=PASS` (0 matches for `veto-clear-modal-backdrop` in `kanban/web/src/`).
  - `VITEST_UNIT_EXIT=0` (`pnpm --dir kanban/web exec vitest run BoardCard IssueSurface`).
  - `VITEST_SCOPED_COV_EXIT=0` (`COVERAGE_INCLUDE="src/features/board/BoardCard.tsx,src/features/drawer/IssueSurface.tsx"`).
  - **7 test files passed (7), 178 tests passed (178)**.
  - `All files`: **98.31%** stmts, **94.06%** branch, **97.54%** funcs, **98.65%** lines.
  - `BoardCard.tsx`: **96.59%** stmts, **94.78%** branch, **91.11%** funcs, **96.46%** lines (uncovered `604-606,813-818` pre-existing).
  - `IssueSurface.tsx`: **98.83%** stmts, **93.75%** branch, **99.37%** funcs, **99.32%** lines.
  - `OVERALL_EXIT=0`.
- **Build Checks (`docs/qa/KAN-985/build-check.txt`):**
  - `TYPECHECK_EXIT=0`, `LINT_EXIT=0`, `BUILD_EXIT=0`, `DASHES_EXIT=0`, `OVERALL_EXIT=0`.

## 7. Visual & E2E Proof (`docs/qa/KAN-985/screenshots/` + `docs/qa/KAN-985/playwright-run.log`)
Headless Chromium against fresh `kanban/web/dist` with mocked `WebSocket` and `EventSource`:
- `DRAG_ATTRS_DESKTOP: {"keyDraggable":"false","summaryDraggable":"false"}`
- `POST_DRAG_DRAWER_VISIBLE: false`
- `FULL_MODE_PERSISTS_AFTER_WHITESPACE_CLICK: true`
- `SUMMARY: console_errors=0 page_errors=0 realtime_chips=0`
- `PLAYWRIGHT_EXIT=0`

All 9 screenshots visually inspected:
- `desktop-light-01-drawer-open.png` (1440x900 Light): `KAN-142` peek drawer open over board.
- `desktop-light-02-drawer-dismissed.png` (1440x900 Light): Peek drawer dismissed cleanly on whitespace outside-click.
- `desktop-light-03-mid-drag.png` (1440x900 Light): (a) Pragmatic DnD drag from summary text (faded source card, no browser URL drag ghost, drawer stays closed post-drag).
- `desktop-light-04-second-card-switch.png` (1440x900 Light): (c) Clicking second card `KAN-143` switches `?peek=KAN-143` and renders `Verify LDAPS certificate pinning` without leaving `KAN-142` stuck.
- `desktop-light-05-full-mode-persists.png` (1440x900 Light): (d) Full mode `/projects/KAN/issues/KAN-142` persists after clicking outside whitespace.
- `desktop-dark-01-drawer-open.png` (1440x900 Dark): `KAN-142` peek drawer open in dark theme, zero realtime chips.
- `tablet-light-01-drawer-open.png` (768x1024 Light): `KAN-142` peek drawer open (`scrollWidth=768 innerWidth=768`).
- `mobile-light-01-drawer-open.png` (390x844 Light): `KAN-142` peek drawer open (`scrollWidth=390 innerWidth=390`, zero overflow).
- `mobile-light-02-drawer-dismissed.png` (390x844 Light): Mobile board after dismissing drawer (`scrollWidth=390 innerWidth=390`, zero overflow).

## 8. Specialist Reviews
- `docs/qa/KAN-985/api-specialist-review.md`: `N/A - UI-Only Ticket`
- `docs/qa/KAN-985/ui-specialist-review.md`: Preserved for coordinator to prepend Round-3 `Wave UI Designer` `APPROVED` sign-off against the final merged commit SHA.
