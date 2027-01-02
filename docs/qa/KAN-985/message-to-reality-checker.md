# KAN-985 Verification Packet for Reality Checker (Round 2 Remediation)

## Scope
Branch `fix/kan985-r2` branched from `main` (`65c61917376952db7b6faeaa300f71c3c421cb7a`).
Round-2 remediation strictly modified only:
- `kanban/web/src/features/drawer/IssueSurface.tsx`
- `kanban/web/src/features/drawer/IssueSurface.test.tsx`
- `docs/qa/KAN-985/*` (excluding `api-specialist-review.md` and `ui-specialist-review.md`, preserved for coordinator Wave UI Designer re-review against the final merged commit SHA)

Original `KAN-985` scope (`docs/qa/KAN-985/git-diff.patch`, diffed from `522d8a428^1`) covers:
- `kanban/web/src/features/board/BoardCard.tsx`
- `kanban/web/src/features/board/BoardCard.test.tsx`
- `kanban/web/src/features/drawer/IssueSurface.tsx`
- `kanban/web/src/features/drawer/IssueSurface.test.tsx`

## Round-2 Fixes Applied (Addressing Reality Checker Grade B- `#c2`)

### 1. Fixed Dead Typo Selector in `IssueSurface.tsx` and `IssueSurface.test.tsx`
- Changed `OUTSIDE_DISMISS_GUARD_SELECTOR` in `kanban/web/src/features/drawer/IssueSurface.tsx:74` from `.veto-clear-modal-backdrop` to the real production class `.clear-veto-modal-backdrop` (matching `ClearVetoLockModal.tsx:186` and `gates.css:766`). No fake alias was added.
- Updated `kanban/web/src/features/drawer/IssueSurface.test.tsx` to render `.clear-veto-modal-backdrop` directly (removed the fabricated `.veto-clear-modal-backdrop` class).

### 2. Added Explicit `>= 6px` Negative-Boundary `pointermove` Drag-Bail Test
- Added `it('does NOT dismiss when pointerdown is followed by pointermove >= 6px and click', ...)` in `kanban/web/src/features/drawer/IssueSurface.test.tsx`, complementing the `< 6px` (`3px`) positive dismiss test:
  - `pointerdown (100,100)` -> `pointermove (108,100)` (8px) -> `click (108,100)` asserts `onClose` NOT called.
  - `pointerdown (100,100)` -> `pointermove (106,100)` (exact 6px boundary) -> `click (106,100)` asserts `onClose` NOT called.

### 3. Clean Unit Test Output (`docs/qa/KAN-985/unit-test-results.txt`, `EXIT=0`)
- Literal run: `pnpm --dir kanban/web exec vitest run BoardCard IssueSurface` -> `VITEST_UNIT_EXIT=0`
- Scoped V8 coverage run (`COVERAGE_INCLUDE="src/features/board/BoardCard.tsx,src/features/drawer/IssueSurface.tsx"`):
  - **7 test files passed (7), 177 tests passed (177)**
  - `All files`: **98.31%** stmts, **94.06%** branch, **97.54%** funcs, **98.65%** lines
  - `BoardCard.tsx`: **96.59%** stmts, **94.78%** branch, **91.11%** funcs, **96.46%** lines (uncovered lines `604-606,813-818` are pre-existing)
  - `IssueSurface.tsx`: **98.83%** stmts, **93.75%** branch, **99.37%** funcs, **99.32%** lines
  - `VITEST_SCOPED_COV_EXIT=0`
  - `OVERALL_EXIT=0`

### 4. Clean Cross-Device Playwright Screenshots + Log (`EXIT=0`)
- Captured with headless Chromium against the fresh `kanban/web/dist` bundle with `MockWebSocket` and `MockEventSource` injected so ZERO `"Reconnecting..."` / `"fallback channel"` chips appear.
- Log committed at `docs/qa/KAN-985/playwright-run.log`:
  - `DRAG_ATTRS_DESKTOP: {"keyDraggable":"false","summaryDraggable":"false"}`
  - `POST_DRAG_DRAWER_VISIBLE: false`
  - `SUMMARY: console_errors=0 page_errors=0 realtime_chips=0`
  - `PLAYWRIGHT_EXIT=0`
- Screenshots in `docs/qa/KAN-985/screenshots/` (every screenshot visually inspected):
  - `desktop-light-01-drawer-open.png` (1440x900 Light): `KAN-142` peek drawer open over board, no realtime warning chip.
  - `desktop-light-02-drawer-dismissed.png` (1440x900 Light): Peek drawer dismissed cleanly on whitespace outside-click.
  - `desktop-light-03-mid-drag.png` (1440x900 Light): `KAN-142` mid-drag via Pragmatic DnD starting from its summary link (faded source card, no browser native URL drag ghost, drawer stays closed post-drag).
  - `desktop-dark-01-drawer-open.png` (1440x900 Dark): `KAN-142` peek drawer open in dark mode, no realtime warning chip.
  - `tablet-light-01-drawer-open.png` (768x1024 Light): `KAN-142` peek drawer open (`scrollWidth=768 innerWidth=768`).
  - `mobile-light-01-drawer-open.png` (390x844 Light): `KAN-142` peek drawer open (`scrollWidth=390 innerWidth=390`, zero horizontal overflow).
  - `mobile-light-02-drawer-dismissed.png` (390x844 Light): Mobile board after dismissing drawer (`scrollWidth=390 innerWidth=390`, zero horizontal overflow).

### 5. Build Checks (`docs/qa/KAN-985/build-check.txt`, `OVERALL_EXIT=0`)
- `pnpm --dir kanban/web run typecheck` -> `TYPECHECK_EXIT=0`
- `pnpm --dir kanban/web run lint` (`eslint . --max-warnings 0`) -> `LINT_EXIT=0`
- `pnpm --dir kanban/web run build` (`tsc -b && vite build`, built in 1.52s) -> `BUILD_EXIT=0`
- `uv run python -m scripts.check_no_dashes --all` -> `DASHES_EXIT=0`
- `OVERALL_EXIT=0`

## Specialist Reviews
- `docs/qa/KAN-985/api-specialist-review.md`: `N/A - UI-Only Ticket`
- `docs/qa/KAN-985/ui-specialist-review.md`: Preserved verbatim for coordinator Wave UI Designer re-review against the final merged commit SHA.
