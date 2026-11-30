# UI Specialist Review: KAN-575 (In-Place Combobox Workspace & Project Switchers)

**Verdict:** `APPROVED`
**Reviewer:** UI Designer Specialist (`.agents/agents/ui-designer.md`)
**Scope Audited:**
- `kanban/web/src/components/entity/InPlaceEntitySwitcher.css`
- `kanban/web/src/components/entity/InPlaceSwitcherDropdown.tsx`
- `kanban/web/src/components/entity/useInPlaceCombobox.ts`
- `kanban/web/src/app/Breadcrumb.css` & `kanban/web/src/app/Breadcrumb.tsx`
- `kanban/web/src/app/Sidebar.css` & `kanban/web/src/app/Sidebar.tsx`
- `kanban/web/src/styles/tokens.css`, `kanban/web/src/styles/theme.css`, and `kanban/web/src/styles/spacing.css`
- All 10 Playwright proof screenshots in `docs/qa/KAN-575/screenshots/`

---

## Executive Summary

All requirements for KAN-575 (`In-Place Combobox Workspace & Project Switchers with Viewport-Fit Truncation & Hotkeys`) pass UI Specialist inspection. Both previously identified defects (Dark Mode WCAG AA contrast on accent/key-chip text and WAI-ARIA 1.2 `role="status"` placement inside `role="listbox"`) have been resolved and verified in the updated source files and re-captured Dark Mode screenshot.

---

## Detailed Verification

### 1. Design Tokens & `tokens.css` Structure - PASS
- `kanban/web/src/styles/tokens.css` first `:root` block (lines 1-23) preserves the exact **16** foundational typography and layout declarations (`--font-sans` through `--section-gap`).
- Second `:root:not([hidden])` block (lines 26-56) defines `--kb-switcher-max-h: calc(100dvh - 120px);` on line 55, paired with dynamic viewport-fit updates via `listRef.current?.style.setProperty('--kb-switcher-max-h', ...)` in `useInPlaceCombobox.ts` (lines 245-248).

### 2. Zero Layout Shift (`0px` Vertical/Horizontal) Across All 3 Switcher Slots - PASS
- **Sidebar Workspace (`Sidebar.tsx` lines 1593-1636, `Sidebar.css` lines 73-99):** Closed `<Link className="kb-sidebar-workspace-home-link">` and open `<div className="kb-sidebar-workspace-home-link">` share `14px` font size, `1.3` line height, and `4px 8px` padding inside the pinned `52px` `.kb-sidebar-workspace-bar`. `.kb-switcher-combobox-input` uses `height: 1.3em; padding: 0; margin: 0; border: 0; font: inherit;` and overrides `base.css`'s mobile `16px` input rule with `font-size: inherit`. Verified in `workspace-switcher-closed-before-light-1440x900.png` vs `workspace-switcher-open-selected-light-1440x900.png`: `0px` vertical or horizontal shift.
- **Sidebar Project (`Sidebar.tsx` lines 1709-1770, `Sidebar.css` lines 142-169):** Closed `<Link>` and open `<div>` share `.kb-sidebar-project-link` (`13px`, `line-height: 1.3`, `4px` padding) with `<EntityAvatar size="md" />` pinned left inside the `52px` `.kb-sidebar-project-bar`. Verified in `project-switcher-short-viewport-min5-1440x360.png` and `switcher-mobile-390x844.png`: `0px` vertical shift.
- **Topbar Breadcrumb Project (`Breadcrumb.tsx` lines 342-408, `InPlaceEntitySwitcher.css` lines 46-77):** Closed `<Link>` and open `<div>` share `.kb-breadcrumb-link.kb-breadcrumb-project-link` (`padding: 3px 6px`, `line-height: 1.3`). The CSS `inline-grid` `.kb-breadcrumb-combobox-sizer` (`::after { content: attr(data-value) " "; height: 1.3em; }`) preserves `0px` vertical shift and dynamically sizes the input width as the user types (`S10` in `project-switcher-filter-s10-mark-1440x900.png`). When opening on an ellipsized project label, the flex breadcrumb item shares width smoothly with the preceding workspace item without wrapping (`topbar-project-switcher-open-light-1440x900.png`).

### 3. Typography, Theme Tokens & WCAG AA Contrast (Light & Dark Modes) - PASS
- **Light Mode (`theme.css` lines 2-84):**
  - `--fg-primary` (`#111827`) on `--bg-surface-raised` (`#ffffff`) / `--bg-hover` (`#f1f3f5`) / `--bg-surface-selected` (`#eff6ff`): `17.9:1` / `16.1:1` / `16.5:1` (AAA).
  - `--fg-secondary` (`#4b5563`) on `#ffffff`: `7.57:1` (AAA).
  - `<mark class="kb-switcher-match">` (`--warn-fg: #78350f` on `--warn-bg: #fef3c7`): `8.70:1` (AAA). Verified in `project-switcher-filter-s10-mark-1440x900.png`.
  - `.kb-switcher-option--create`, `.kb-switcher-show-more`, `.kb-switcher-option-check` (`--kb-color-primary-light: #2563eb` on `#ffffff` / `#f1f3f5`): `5.17:1` / `4.66:1` (AA).
  - `.kb-switcher-option-key` (`--badge-fg: #2563eb` on `--badge-bg: rgba(59, 130, 246, 0.12)` over `#ffffff` / `#eff6ff`): `4.54:1`+ (AA).
- **Dark Mode (`theme.css` lines 86-272, `[data-theme="dark"]` & `@media (prefers-color-scheme: dark)`):**
  - `--fg-primary` (`#f9fafb`) on `--bg-surface-raised` (`#1f232b`): `15.08:1` (AAA).
  - `--fg-secondary` (`#9ca3af`) on `#1f232b`: `5.95:1` (AA).
  - `<mark class="kb-switcher-match">` (`--warn-fg: #fde68a` on `--warn-bg: #451a03`): `12.3:1` (AAA).
  - `.kb-switcher-option--create`, `.kb-switcher-show-more`, `.kb-switcher-option-check` (`--kb-color-primary-light: #60a5fa` on `#1f232b` / `#262b35` / `#20325b` selected): `6.19:1` / `5.58:1` / `5.17:1` (AA).
  - `.kb-switcher-option-key` (`--badge-fg: #93c5fd` on composited `--badge-bg` over `#1f232b` / `--bg-surface-selected`): `6.82:1` / `5.42:1` (AA).
  - Verified visually in the re-captured `workspace-switcher-open-selected-dark-1440x900.png`: `+ Create New Workspace`, `✓`, and the `default` key chip are crisp and legible against the dark surface.

### 4. Viewport-Fit Truncation, Short Viewport & Mobile Touch Targets - PASS
- **Desktop Fitting (`1440x900`):** `topbar-project-switcher-open-light-1440x900.png` and `project-switcher-truncated-show-more-1440x900.png` render 20 items + `Show more (18 more)...` + divider + `+ Create Project` using `.kb-switcher-listbox--fit` (`overflow-y: hidden`) with zero scrollbar.
- **Expanded Scroll (`1440x900`):** `project-switcher-expanded-show-all-1440x900.png` transitions to `.kb-switcher-listbox--scroll` (`overflow-y: auto`), keeps active focus indicator (`Archive Module 15` with `inset 2px 0 0 var(--accent-primary)`), and stays bounded by `--kb-switcher-max-h`.
- **Short Viewport (`1440x360`):** `project-switcher-short-viewport-min5-1440x360.png` enforces `MIN_FITTING_ROWS = 5` (4 items + `Show more (34 more)...`) and enables scroll (`isUltraShortViewport = true`) so footer actions remain reachable inside the `236px` dropdown height.
- **Mobile Touch Targets (`390x844`):** `switcher-mobile-390x844.png` and `InPlaceEntitySwitcher.css` lines 235-240 enforce `min-height: var(--tap-min); height: var(--tap-min);` (`44px`) on `.kb-switcher-option` under `@media (max-width: 767px), (pointer: coarse)`, matching `MOBILE_ROW_H = 44` in `useInPlaceCombobox.ts`.
- **Workspace Switch End-to-End:** `workspace-switched-general-after-1440x900.png` confirms clean post-switch state in both sidebar and topbar breadcrumb (`General`).

### 5. WAI-ARIA 1.2 Semantics, Security Hygiene & Zero Inline Styles - PASS
- **Zero JSX `style={{...}}` & Zero `dangerouslySetInnerHTML`:** Confirmed in `InPlaceSwitcherDropdown.tsx`, `Breadcrumb.tsx`, `Sidebar.tsx`, and `useInPlaceCombobox.ts` (safe `splitHighlightedMatch` React fragment + `<mark>` rendering).
- **Combobox / Listbox / Option Wiring:** All 3 inputs declare `role="combobox"`, `aria-expanded`, `aria-haspopup="listbox"`, `aria-autocomplete="list"`, `aria-controls={listboxId}`, and `aria-activedescendant={activeOptionId}`, paired with `role="listbox"` and flat `role="option"` entries (zero nested interactive elements).
- **Empty State ARIA Compliance (`InPlaceSwitcherDropdown.tsx` lines 168-172 & 248-250):** Inside `role="listbox"`, `.kb-switcher-empty` uses `role="presentation"`, while the polite screen-reader announcement (`<div role="status" aria-live="polite" className="kb-switcher-sr-only">`) is rendered as a sibling outside `role="listbox"`, keeping `role="listbox"` strictly compliant with `aria-required-children`.
