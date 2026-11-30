# Integration Agent Reality-Based Forensic Report - KAN-575

**Ticket:** `KAN-575` - `[KB-INLINE-COMBOBOX-ENTITY-SWITCHER] In-Place Combobox Workspace & Project Switchers with Viewport-Fit Truncation & Hotkeys`
**Audit Mode:** Clean-Room Passive Forensic Reality-Checker Gate (zero test execution, zero workspace mutations)
**Grade:** `A`
**Status:** `READY`

---

## 1. Reality Check Validation

- **QA Bundle Audited:**
  - `/home/adamoutler/kanban/docs/qa/KAN-575/changed-files-manifest.txt` (25 files: 6 added, 19 modified)
  - `/home/adamoutler/kanban/docs/qa/KAN-575/git-diff.patch` (5,178 lines)
  - `/home/adamoutler/kanban/docs/qa/KAN-575/unit-test-results.txt` (1,347 lines)
  - `/home/adamoutler/kanban/docs/qa/KAN-575/build-check.txt` (28 lines)
  - `/home/adamoutler/kanban/docs/qa/KAN-575/test-results.json` (394 lines)
  - `/home/adamoutler/kanban/docs/qa/KAN-575/ui-specialist-review.md` (`APPROVED`)
  - `/home/adamoutler/kanban/docs/qa/KAN-575/api-specialist-review.md` (`N/A - Frontend WAI-ARIA 1.2 Combobox Consuming KAN-574 Endpoints`)
  - All 10 PNG screenshots in `/home/adamoutler/kanban/docs/qa/KAN-575/screenshots/`
- **Live Source Cross-Check:** Audited `useInPlaceCombobox.ts`, `InPlaceSwitcherDropdown.tsx`, `InPlaceEntitySwitcher.css`, `switcherApi.ts`, `Sidebar.tsx`, `Sidebar.css`, `Breadcrumb.tsx`, `Breadcrumb.css`, `AppShell.tsx`, `Topbar.tsx`, `shortcuts.ts`, `useIssueKeyboardMap.ts`, `ShortcutsCheatSheetModal.tsx`, `tokens.css`, `theme.css`, `useOutsideClickDismiss.ts`, and `e2e/inline-combobox-switcher.spec.ts`.
- **QA Cross-Validation:** Confirmed all specialist claims in `ui-specialist-review.md` and `api-specialist-review.md`. Verified `role="status"` live region sits outside `role="listbox"` (`InPlaceSwitcherDropdown.tsx:248-250`), `.kb-switcher-empty` inside `role="listbox"` uses `role="presentation"` (`InPlaceSwitcherDropdown.tsx:168-172`), and Dark Mode tokens (`--kb-color-primary-light: #60a5fa`, `--badge-fg: #93c5fd`, `--badge-bg: rgba(96, 165, 250, 0.16)`) match the rendered dark screenshot.

---

## 2. Complete System Evidence (10 Screenshots Inspected)

1. `workspace-switcher-closed-before-light-1440x900.png` - Baseline desktop light mode (`1440x900`) on `/projects/KAN/issues?layout=board`. Shows pinned 52px Sidebar Workspace (`Default Workspace`) and Project (`Kanban Platform`) headers, plus Topbar breadcrumb (`Default W... / Kanban...`).
2. `workspace-switcher-open-selected-light-1440x900.png` - Sidebar Workspace Switcher open in light mode. `Default Workspace` transforms in-place into `<input type="text" role="combobox">` with full text highlighted/selected and `0px` vertical/horizontal jump. Dropdown shows unfiltered workspace list (`Default Work...` with `default` key chip and `✓`, `General`, divider, `Workspace Settings`, `+ Create New Workspace`).
3. `workspace-switcher-open-selected-dark-1440x900.png` - Sidebar Workspace Switcher open in dark mode (`[data-theme="dark"]`). Text, `default` badge chip, `✓` checkmark, `Workspace Settings`, and `+ Create New Workspace` are crisp and legible against `#1f232b`.
4. `topbar-project-switcher-open-light-1440x900.png` - Topbar Breadcrumb Project Switcher open in light mode. `Kanban Platf...` is transformed in-place into the `<input role="combobox">` inside `.kb-breadcrumb-combobox-sizer` with `0px` vertical jump against the topbar nav tabs. Listbox displays 20 items (`KAN` through `PRJ14`), `Show more (18 more)...`, divider, and `+ Create Project` with zero scrollbar (`overflow-y: hidden`).
5. `project-switcher-truncated-show-more-1440x900.png` - Confirms clean viewport-fit truncation (`fittingRows - 1 = 20` items + `Show more (18 more)...`) with zero vertical overflow or scrollbar.
6. `project-switcher-expanded-show-all-1440x900.png` - Post-click of `Show more (18 more)...`: transitions to `.kb-switcher-listbox--scroll` (`overflow-y: auto`), reveals `Archive Module 15` (`PRJ15`) onward with active focus indicator (`inset 2px 0 0 var(--accent-primary)`), and clips cleanly at `--kb-switcher-max-h`.
7. `project-switcher-filter-s10-mark-1440x900.png` - Typing `S10` into the Topbar combobox shrinks the inline grid sizer to `S10` and filters the listbox strictly to `Site 101 Delivery [S10]1DL`, `Site 102 Delivery [S10]2DL`, and `Site 103 Delivery [S10]3DL` with amber `<mark class="kb-switcher-match">` highlights and `+ Create Project` below.
8. `project-switcher-short-viewport-min5-1440x360.png` - Ultra-short viewport (`1440x360`) on Sidebar Project Switcher. Enforces `MIN_FITTING_ROWS = 5` (4 project rows `KAN`, `S101DL`, `S102DL`, `S103DL` + `Show more (34 more)...` = 5 options) with `overflow-y: auto` (`isUltraShortViewport = true`) bounded inside the 360px viewport height.
9. `workspace-switched-general-after-1440x900.png` - Post-switch state after `Shift+W` -> `G` -> `Enter`: both Sidebar header and Topbar breadcrumb reflect `General` (`👍`).
10. `switcher-mobile-390x844.png` - Mobile viewport (`390x844`) with Sidebar overlay open and `Site 101 Delivery` combobox open. Input maintains inherited font size (overriding mobile 16px input zoom rule via `font-size: inherit`), option rows enforce `min-height: var(--tap-min)` (`44px`), and horizontal overflow is `0px`.

---

## 3. Literal Specification & Security Verification

### A. 7-Step In-Place Combobox Workflow Across All 3 Surfaces - PASS
- **Trigger & Auto-Expand/Re-Collapse (`AppShell.tsx`, `Sidebar.tsx`, `Breadcrumb.tsx`):**
  - `▾` buttons on all 3 surfaces carry `aria-haspopup="listbox"` and `aria-expanded`, toggling cleanly (`onMouseDown` `e.preventDefault()` prevents blur-reopen races).
  - `AppShell.tsx:433-455` registers `Shift+W` and `Shift+P` (`allowInInputs: false`, guarded by `hasModalDialogOpen()`).
  - `Sidebar.tsx:979-1028` auto-expands a collapsed desktop sidebar (or opens mobile sidebar) on `Shift+W` (and `Shift+P` on mobile or Workspace Home `/` via `transientProjectSwitcherOpen`) and re-collapses on `Escape` via `restoreCollapsedIfNeeded` (`Sidebar.tsx:758-788`). When inside a project on desktop (`innerWidth > 767` with `[data-testid="topbar-project-switcher-btn"]` present), `Sidebar` yields `Shift+P` to `Breadcrumb.tsx:252-265`.
- **In-Place Same-Font Transformation & Initial State (`useInPlaceCombobox.ts`, `InPlaceEntitySwitcher.css`, `Sidebar.css`, `Breadcrumb.css`):**
  - Closed `<Link>` and open `<div>` share identical container/typography classes; `.kb-switcher-combobox-input` uses `font: inherit; height: 1.3em; padding: 0; margin: 0; border: 0;`.
  - `useInPlaceCombobox.ts:160-169,190-206` opens with `isFilterDirty = false` (unfiltered initial list) and runs `el.focus()`, `el.select()`, and `el.scrollLeft = 0`.
- **Dynamic Viewport-Fit Truncation & CSP Hygiene (`useInPlaceCombobox.ts:227-292`, `tokens.css:55`, `InPlaceEntitySwitcher.css:79-106`):**
  - Computes `maxDropdownHeightPx` and `fittingRows = Math.max(MIN_FITTING_ROWS, rawFitting)` (`MIN_FITTING_ROWS = 5`), sets `--kb-switcher-max-h` via `listRef.current?.style.setProperty(...)`, slices `visibleItems` to `fittingRows - 1` + `"Show more (N more)..."` when truncated, and switches `.kb-switcher-listbox--fit` (`overflow-y: hidden`) to `.kb-switcher-listbox--scroll` (`overflow-y: auto`) upon `expandAll()` or `isUltraShortViewport`.
  - Confirmed **ZERO JSX `style={{...}}`** across all added and modified TSX files.
- **Case-Insensitive Substring Filtering & Safe `<mark>` Slicing (`useInPlaceCombobox.ts:47-81,215-225`, `InPlaceSwitcherDropdown.tsx:38-59`):**
  - `splitHighlightedMatch` uses `.toLowerCase()` + `.indexOf()` + `.slice()` with a Unicode length-change guard, returning plain strings rendered via React fragments and `<mark className="kb-switcher-match">`. Confirmed **ZERO `dangerouslySetInnerHTML`** and **ZERO `new RegExp`**.
  - Verified against spec queries in both unit tests (`InPlaceSwitcherDropdown.test.tsx`) and Playwright (`inline-combobox-switcher.spec.ts`): `S` / `S10` (`S101DL..S103DL`), `B` (`A543BL`), `L` (all 5), and `G` (`General`).
- **WAI-ARIA 1.2 Selection & Outside Cancel (`useInPlaceCombobox.ts:346-400`, `useOutsideClickDismiss.ts`):**
  - `role="combobox"`, `aria-expanded`, `aria-haspopup="listbox"`, `aria-autocomplete="list"`, `aria-controls`, `aria-activedescendant`, `ArrowDown`/`ArrowUp` wrap-around with `scrollIntoView({ block: 'nearest' })`, `Enter` activation, `Escape` focus restoration, and press-and-release outside click cancel via `useOutsideClickDismiss`.

### B. Global Hotkey Safety - PASS
- `shortcuts.ts:121-142`: `matchesCombo` checks exact equality for `ctrlKey`, `metaKey`, and `altKey`, plus exact `shiftKey` for alphanumeric target keys (`/^[a-z0-9]$/i`). `Ctrl+W`, `Ctrl+P`, `Cmd+W`, `Cmd+P`, `Ctrl+Shift+W`, `Cmd+Shift+P`, and `Alt+W`/`Alt+P` are all rejected while `?` (`Shift+/`) continues to match.
- `useIssueKeyboardMap.ts:284`: Priority shortcut is guarded with `if (lowerKey === 'p' && !e.shiftKey)` so `Shift+P` never triggers the issue Priority popover.
- `ShortcutsCheatSheetModal.tsx:28-29`: Documents `Shift+W` ("Switch workspace") and `Shift+P` ("Switch project") under `Navigation`.

### C. Unit Tests, Build Hygiene & E2E Evidence - PASS
- **Unit Tests (`unit-test-results.txt`):** `35` test files passed (`35`), `497` tests passed (`497`), `0` failed, `0` skipped. Overall coverage: `98.00%` Stmts / `95.03%` Branch / `96.92%` Funcs / `98.75%` Lines.
- **Build Hygiene (`build-check.txt`):** `tsc -b --noEmit` (0 errors), `eslint . --max-warnings 0` (0 warnings/errors), and `tsc -b && vite build` (780 modules, 1.31s) all exited cleanly.
- **Playwright E2E (`test-results.json`):** `4/4` suites passed (`inline-combobox-switcher.spec.ts`, `shell-cleanup-topbar-new-issue.spec.ts`, `topbar-hierarchy-contracted.spec.ts`, `workspace-project-nav-shell.spec.ts`) on `desktop` (`1440x900`) against production `vite preview`, `expected: 4`, `skipped: 0`, `unexpected: 0`, `flaky: 0`, `errors: []`.

---

## 4. Forensic Observations (Non-Blocking)

1. **`test-results.json` Overwrite Artifact:** `inline-combobox-switcher.spec.ts:564-590` writes custom DOM metric JSON to `docs/qa/KAN-575/test-results.json` during test execution, which is subsequently overwritten by Playwright's `--reporter=json` output file (`test-results.json` contains the 4-suite Playwright report). All metric assertions (`Math.abs(wsBarHeight) <= 0.5`, font parity, selection range, `overflowY`, `optionHeight >= 44`) ran and passed inside the spec itself; no functional impact.
2. **Per-File Branch Coverage Note:** While aggregate touched-module coverage meets the `>=95%` threshold (`98.00%` Stmts / `95.03%` Branch), pre-existing large components `Sidebar.tsx` (`92.87%` branch), `Breadcrumb.tsx` (`94.28%` branch), and `useIssueKeyboardMap.ts` (`94.26%` branch) remain slightly under 95% on individual branch totals due to legacy unrelated branches, whereas all new KAN-575 modules (`useInPlaceCombobox.ts` `95.27%`, `InPlaceSwitcherDropdown.tsx` `100%`, `switcherApi.ts` `95.45%`, `shortcuts.ts` `99.03%`, `ShortcutsCheatSheetModal.tsx` `100%`, `AppShell.tsx` `96.29%`) exceed `95%`.
3. **rAF `select()` Timing:** `useInPlaceCombobox.ts:190-206` schedules a `requestAnimationFrame` re-running `el.select()` on frame 1 after open (helpful for animated/collapsed sidebars), which assumes the user does not begin typing before the first animation frame completes (~16ms).

---

## 5. Final Certification

- **Overall Quality Rating:** `A`
- **Design Implementation Level:** `Excellent`
- **System Completeness:** `100%` of literal `KAN-575` requirements verified
- **Production Readiness:** `READY`

---
**Integration Agent:** TestingRealityChecker (Passive Forensic Mode)
**Evidence Location:** `/home/adamoutler/kanban/docs/qa/KAN-575/`
**Re-assessment Required:** No - ready for ticket closure.
