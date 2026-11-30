# KAN-575 Forensic Verification Packet

## Summary
- **Ticket:** `KAN-575` - `[KB-INLINE-COMBOBOX-ENTITY-SWITCHER] In-Place Combobox Workspace & Project Switchers with Viewport-Fit Truncation & Hotkeys`
- **Branch:** `feat/kan-575` (branched cleanly from `71100727`)
- **UI Specialist Gate:** `APPROVED` (verbatim report in `docs/qa/KAN-575/ui-specialist-review.md`)
- **API Specialist Gate:** `N/A - Consumes KAN-574 Endpoints` (`docs/qa/KAN-575/api-specialist-review.md`)

## Implemented Deliverables
1. **Global Hotkey Hardening (`kanban/web/src/app/shortcuts.ts`, `kanban/web/src/features/views/useIssueKeyboardMap.ts`, `kanban/web/src/app/AppShell.tsx`, `kanban/web/src/app/ShortcutsCheatSheetModal.tsx`):**
   - Tightened `matchesCombo` in `shortcuts.ts` to reject unexpected `Ctrl`/`Meta`/`Alt`/`Shift` modifiers so `Ctrl+W`, `Cmd+W`, `Ctrl+P`, `Cmd+P`, `Alt+W`, `Alt+P` never misfire.
   - Guarded single-key `'p'` in `useIssueKeyboardMap.ts` with `!e.shiftKey` so `Shift+P` never opens the issue Priority popover while an issue row/card is focused.
   - Registered `Shift+W` (`Switch workspace`, `kb:open-workspace-switcher`) and `Shift+P` (`Switch project`, `kb:open-project-switcher`) in `AppShell.tsx` and documented both in `ShortcutsCheatSheetModal.tsx` (`Navigation`).
2. **Reusable WAI-ARIA 1.2 In-Place Combobox Primitives (`kanban/web/src/components/entity/`):**
   - `useInPlaceCombobox.ts`, `InPlaceSwitcherDropdown.tsx`, `InPlaceEntitySwitcher.css`, `switcherApi.ts`.
   - Implements the 7-step interaction contract: `0px` vertical/horizontal shift in-place `<input type="text" role="combobox">` with exact inherited font metrics (including overriding `base.css` mobile `16px` input rule), `.kb-breadcrumb-combobox-sizer` `inline-grid`, prefilled & full-selected initial value (`requestAnimationFrame` + `scrollLeft = 0`), unfiltered initial list (`isFilterDirty === false`), dynamic viewport-fit truncation (`Show more (N more)...` with `overflow-y: hidden` when fitting; `MIN_FITTING_ROWS = 5` + `overflow-y: auto` bounded by `--kb-switcher-max-h` in the second `:root:not([hidden])` block of `tokens.css`), safe `<mark class="kb-switcher-match">` slicing (zero `dangerouslySetInnerHTML`, zero `new RegExp(query)`), flat WAI-ARIA 1.2 `role="listbox"` / `role="option"` structure (empty state uses `role="presentation"` inside listbox + sibling `.kb-switcher-sr-only` `role="status"` outside listbox), WCAG AA Light & Dark Mode token colors, and zero JSX `style={{...}}`.
3. **All 3 Switcher Surfaces + Preload & Fallback (`Sidebar.tsx`, `Sidebar.css`, `Breadcrumb.tsx`, `Breadcrumb.css`, `Topbar.tsx`, `AppShell.tsx`):**
   - Wired Sidebar Workspace Switcher (`sidebar-workspace-switcher-btn` / `sidebar-workspace-combobox-input`), Sidebar Project Switcher (`sidebar-project-switcher-btn` / `sidebar-project-combobox-input`, including transient Workspace Home `/` mounting on `Shift+P`), and Topbar Breadcrumb Project Switcher (`topbar-project-switcher-btn` / `topbar-project-combobox-input`).
   - Added auto-expand on collapsed desktop/mobile sidebar when triggered via `Shift+W`/`Shift+P` (plus `Escape` re-collapse without selection) with CSS width-transition refocus (`transitionend` + `180ms` fallback).
   - Fetches via `GET /api/v1/projects/autocomplete?limit=500` (with fallback to `GET /api/v1/projects`) and `GET /api/v1/workspaces`, plus `120ms` `AbortController`-debounced remote queries when truncated (`has_more === true` or `>= 200` workspaces).

## Verification Results (Post-Final-Edit)
- **No-Dash Check (`uv run python -m scripts.check_no_dashes --all`):** Exit `0` (verified in commit run).
- **Typecheck / Lint / Production Build (`docs/qa/KAN-575/build-check.txt`):**
  - `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`): Exit `0`
  - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`): Exit `0` (0 errors, 0 warnings)
  - `pnpm --dir kanban/web build` (`tsc -b && vite build`): Exit `0` (`dist/` built in `1.31s`)
- **Vitest Unit & Coverage Run (`docs/qa/KAN-575/unit-test-results.txt`):**
  - **35 passed (35) test files, 497 passed (497) tests**, `0` failures
  - Overall scoped coverage: **98.00% Stmts | 95.03% Branch | 96.92% Funcs | 98.75% Lines**
  - `InPlaceSwitcherDropdown.tsx`: 100% Stmts, 100% Branch, 100% Funcs, 100% Lines
  - `useInPlaceCombobox.ts`: 97.29% Stmts, 95.27% Branch, 100% Funcs, 99.42% Lines
  - `switcherApi.ts`: 98.14% Stmts, 95.45% Branch, 100% Funcs, 98.14% Lines
  - `ShortcutsCheatSheetModal.tsx`: 100% across all metrics
  - `shortcuts.ts`: 100% Stmts, 99.03% Branch, 100% Funcs, 100% Lines
- **Playwright Desktop E2E Suite (`docs/qa/KAN-575/test-results.json`):**
  - **4 passed (4 specs, 0 skipped, 0 unexpected, 0 flaky, `37.2s`)** on `E2E_PORT=4215`:
    - `e2e/inline-combobox-switcher.spec.ts`
    - `e2e/topbar-hierarchy-contracted.spec.ts`
    - `e2e/workspace-project-nav-shell.spec.ts`
    - `e2e/shell-cleanup-topbar-new-issue.spec.ts`
- **Visual Proof Artifacts (`docs/qa/KAN-575/screenshots/`):**
  - `workspace-switcher-closed-before-light-1440x900.png`
  - `workspace-switcher-open-selected-light-1440x900.png`
  - `workspace-switcher-open-selected-dark-1440x900.png`
  - `topbar-project-switcher-open-light-1440x900.png`
  - `project-switcher-truncated-show-more-1440x900.png`
  - `project-switcher-expanded-show-all-1440x900.png`
  - `project-switcher-filter-s10-mark-1440x900.png`
  - `project-switcher-short-viewport-min5-1440x360.png`
  - `workspace-switched-general-after-1440x900.png`
  - `switcher-mobile-390x844.png`
