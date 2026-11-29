# UI Specialist Gate Review - KAN-571

**Ticket:** `KAN-571` - `[KB-FLOATING-LOADING-PILL] Move "Loading additional issues..." from Top Flow Banner to Floating Bottom Status Pill (Eliminate Layout Shift)`
**Verdict:** `APPROVED`
**Status:** APPROVED
**Reviewer:** UI Designer Specialist (Read-Only Gate)
**Branch / Commit:** `main` at `944c45e3` (`/home/adamoutler/kanban`)

---

## 1. Executive Summary

`KAN-571` passes the Mandatory UI Specialist Gate. Visual inspection of all 6 Playwright screenshots across active light, active dark, `.bulk-action-bar` clearance, post-load dismissal, tablet (`768x1024`), and mobile (`390x844`) states, alongside unit/E2E results, static build verification, and CSS/TSX inspection, confirms `0px` vertical layout shift on `FilterDisplayBar` and board columns, pass-through `pointer-events: none` behavior, crisp WCAG AA light and dark contrast, clean bulk-bar and mobile status-chip clearance, `prefers-reduced-motion: reduce` safety, and `0px` horizontal overflow across all tested viewports.

---

## 2. Inspected Code & Verification Artifacts

### Implementation & Styling Files (`/home/adamoutler/kanban/kanban/web/src/features/views/`)
- `viewRegistry.tsx` (lines 1658-1668) - Renders `.issues-staged-loading-indicator` (`data-testid="issues-staged-loading-indicator"`) with `role="status"`, `aria-live="polite"`, decorative `<span className="issues-staged-loading-spinner" aria-hidden="true" />`, and `<span className="issues-staged-loading-text">Loading additional issues...</span>`, using zero inline `style` attributes.
- `filterBulk.css` (lines 1141-1230) - Positions `.issues-staged-loading-indicator` at `position: fixed; left: 50%; bottom: calc(20px + env(safe-area-inset-bottom, 0px)); transform: translateX(-50%); z-index: 45; pointer-events: none;`, styled exclusively with design tokens (`--space-2`, `--space-4`, `--space-8`, `--bg-surface-raised`, `--fg-primary`, `--border-strong`, `--radius-full`, `--shadow-lg`, `--font-sans`, `--text-sm`, `--font-medium`, `--border-subtle`, `--accent-primary`). Adds clearance above `.bulk-action-bar` (`84px` desktop, `88px` mobile) and mobile `.realtime-status-chip` (`84px`), and suppresses entry/spin animations under `@media (prefers-reduced-motion: reduce)`.

### QA Evidence Bundle (`/home/adamoutler/kanban/docs/qa/KAN-571/`)
- `unit-test-results.txt` - Targeted Vitest: `4` files / `85` tests passed (`tokens.test.ts`, `cssTokensAudit.test.ts`, `reducedMotionAudit.test.tsx`, `viewRegistry.test.tsx`); full Vitest summary: `303` files / `4747` tests passed (`98.81%` Stmts, `95.21%` Branch, `98.73%` Funcs, `99.24%` Lines); Playwright `e2e/floating-loading-pill.spec.ts`: `1/1` passed.
- `build-check.txt` - `check_no_dashes --all`, `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` (`776 modules transformed`, `1.46s`) all exited `0`.
- `test-results.json` - `status: "PASS"`, `filterDisplayBarDeltaY: 0`, `firstBoardColumnDeltaY: 0`, `role: "status"`, `ariaLive: "polite"`, `position: "fixed"`, `pointerEvents: "none"`, `zIndex: "45"`, `spinnerAriaHidden: "true"`, `inlineStyleCount: 0`, `elementAtCenterIsPill: false`, `reducedMotion: { pillAnimation: "none", spinnerAnimation: "none" }`, `bulkBarClearance` (`desktop_1440x900` `gapPx: 3.55`, `mobile_390x844` `gapPx: 10`), and `overflow: false` across `1440x900`, `768x1024`, and `390x844`.
- `message-to-reality-checker.md` - Scope & verification summary.

---

## 3. Visual Audit of All 6 Playwright Screenshots (`/home/adamoutler/kanban/docs/qa/KAN-571/screenshots/`)

1. **`loading-pill-active-light-1440x900.png`** - PASS. Floating capsule pill (`[spinner] Loading additional issues...`) centers cleanly at the bottom edge with crisp raised surface, subtle border, `--shadow-lg` depth, and zero vertical shift on `FilterDisplayBar` or board columns.
2. **`loading-pill-active-dark-1440x900.png`** - PASS. Dark theme renders crisp `--bg-surface-raised` dark surface, legible light `--fg-primary` typography, bright `--accent-primary` spinner arc, and sharp `--border-strong` border contrast.
3. **`loading-pill-above-bulk-bar-1440x900.png`** - PASS. When `.bulk-action-bar` (`1 selected`) is active at `z-index: 50`, the floating loading pill (`z-index: 45`) elevates cleanly above it (`bottom: calc(84px + env(safe-area-inset-bottom, 0px))`) with clear gap and `0px` overlap.
4. **`loading-pill-dismissed-after-1440x900.png`** - PASS. Once Phase 2 issues finish hydrating (`KAN-201`, `KAN-202`, `KAN-105`), the floating pill unmounts cleanly while `FilterDisplayBar` and board columns remain locked in place (`0px` layout shift).
5. **`loading-pill-tablet-768x1024.png`** - PASS. Tablet `768x1024` displays the centered bottom pill completely within viewport bounds, well clear of the bottom-left `Reconnecting...` chip, with `0px` horizontal overflow (`scrollWidth: 768`).
6. **`loading-pill-mobile-390x844.png`** - PASS. Mobile `390x844` clears the bottom-left `Reconnecting...` status chip cleanly via `body:has(.realtime-status-chip)` (`bottom: calc(84px + env(safe-area-inset-bottom, 0px))`) with legible text and `0px` horizontal overflow (`scrollWidth: 390`).

---

## 4. Accessibility, Motion Safety & Design System Checklist

- [x] **Zero layout shift & pass-through interaction:** `position: fixed`, `z-index: 45`, `pointer-events: none` (`elementAtCenterIsPill: false`), `filterDisplayBarDeltaY: 0`, `firstBoardColumnDeltaY: 0`.
- [x] **Screen reader & reduced-motion support:** `role="status"`, `aria-live="polite"`, decorative spinner `aria-hidden="true"`, and `@media (prefers-reduced-motion: reduce)` animation suppression verified.
- [x] **Design tokens, WCAG AA contrast & zero overflow:** Zero inline `style` attributes (`inlineStyleCount: 0`), full Light/Dark contrast, clean `.bulk-action-bar` & `.realtime-status-chip` clearance, and `0px` overflow across `1440x900`, `768x1024`, and `390x844`.
