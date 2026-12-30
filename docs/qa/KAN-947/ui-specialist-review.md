# UI Specialist Review - KAN-947

Verdict: APPROVED
- **Ticket**: `KAN-947` (`[DESIGN-AUDIT-23] Fix P0 mobile 390px Topbar overflow clipping hamburger and avatar with active public link pill`)
- **Commit Audited**: `cb44f6abd527f066687174612180e3a63d788c9b`
- **Reviewer**: `ui-designer` (Native Read-Only Custom Subagent)

---

## 1. Executive Summary

Audited `kanban/web/src/app/HeaderPills.tsx`, `kanban/web/src/app/Topbar.css`, `docs/qa/KAN-947/git-diff.patch`, `docs/qa/KAN-947/unit-test-results.txt`, `docs/qa/KAN-947/build-check.txt`, every `file:Lstart-Lend` citation in `docs/qa/KAN-947/message-to-reality-checker.md`, and all six Playwright PNG screenshots in `docs/qa/KAN-947/screenshots/` inside worktree `/home/adamoutler/.gemini/antigravity-cli/worktrees/e30c0015-350b-457d-871f-bf850d93a6d9/swarm-b-kan947-6fa04a9f`.

On `390px` mobile viewports with an active Public Share Link pill (`1` or `3` links) across both `Issues` and `Timeline` views, every topbar control (hamburger `left: 6px`, back breadcrumb, layout switcher, `+` new-issue button, compact `[globe 1]` / `[globe 3]` public-share pill, search trigger, notifications bell, and user avatar `right: 384px <= 390px`) fits cleanly inside `390px` (`docScrollWidth = 390`, `topbarScrollWidth = 390`) while preserving `overflow: visible` on `.kb-topbar` so dropdown menus open completely unclipped below the `52px` topbar.

---

## 2. Responsive Layout, Accessibility & Design System Audit

### 2.1 Responsive Public Share Pill & Screen-Reader Parity (`kanban/web/src/app/HeaderPills.tsx`, 278 lines total)
- **Structured Sub-Spans (`HeaderPills.tsx:46-110`)**:
  - `PublicShareHeaderLink` decomposes the pill content into `.kb-header-public-share-pill-icon` (`aria-hidden="true"`), `.kb-header-public-share-pill-count`, and `.kb-header-public-share-pill-label` (`" Public Link Active"` / `" Public Links Active"`), retaining full desktop copy while allowing CSS to hide only the verbose suffix at `<= 639px`.
- **Accessible Naming Across All Variants (`HeaderPills.tsx:55,77-78,91-92,104-105`)**:
  - Applies `aria-label` and `title` (`"1 public link active"` / `"3 public links active"`) uniformly across the in-router `<Link>`, fallback `<a href>`, and non-project `<span role="status">` branches so assistive technologies and pointer hover always expose the full semantic status when the mobile label span is hidden.
- **CSP Hygiene**:
  - Zero inline `style={{...}}` props exist anywhere in `HeaderPills.tsx`.

### 2.2 Mobile `390px` Topbar Flex Budget & Dropdown Overflow Safety (`kanban/web/src/app/Topbar.css`, 767 lines total)
- **No Dropdown Clipping (`Topbar.css:1-19,532-541,599-608,622-631`)**:
  - `.kb-topbar` constrains horizontal width via `width: 100%; max-width: 100%; min-width: 0; box-sizing: border-box;` and explicitly preserves `overflow: visible` (never `overflow: hidden` or `overflow-x: hidden`), ensuring `.kb-avatar-menu`, `NotificationsBell`, `LayoutSwitcher`, and `Breadcrumb` popovers extend cleanly below the `52px` sticky header without vertical clipping.
- **Non-Shrinking Outer Controls (`Topbar.css:48,225-229,268-273,725-740`)**:
  - Enforces `flex-shrink: 0` on `.kb-topbar-hamburger`, `.kb-avatar-wrapper`, and `.kb-avatar-button`, guaranteeing the leftmost hamburger (`44x44px`, `left: 6px`) and rightmost avatar (`44x44px`, `right: 384px`) are never clipped or pushed outside `390px`.
- **Compact Mobile Pill & Flexible Switcher Truncation (`Topbar.css:674-707`)**:
  - Under `@media (max-width: 639px)`, `.kb-header-public-share-pill-label` sets `display: none` and `.kb-header-public-share-pill` tightens to `gap: 4px; padding: 0 8px;` (`42px-45px` total width), while `.kb-topbar-views` (`flex: 0 1 auto; min-width: 0;`) and `.kb-layout-switcher-mobile-label` (`overflow: hidden; text-overflow: ellipsis; white-space: nowrap;`) allow longer view names (`Issues` -> `Iss...`, `Timeline` -> `Tim...`) to truncate cleanly while maintaining `min-width: 44px` touch targets.

---

## 3. Verification Handoff Line-Range Audit

Verified every `file:Lstart-Lend` citation in `docs/qa/KAN-947/message-to-reality-checker.md` against actual `wc -l` file line counts:

| File | Actual Line Count | Cited Ranges in `message-to-reality-checker.md` | Status |
| :--- | :---: | :--- | :---: |
| `kanban/web/src/app/HeaderPills.tsx` | 278 | `L46-L108` | PASS (<= 278 and exact) |
| `kanban/web/src/app/Topbar.css` | 767 | `L1-L19`, `L184-L229`, `L268-L273`, `L674-L707` | PASS (all <= 767 and exact) |
| `kanban/web/src/app/HeaderPills.test.tsx` | 577 | `L350-L429` | PASS (<= 577; suite spans `L350-L576`) |
| `kanban/web/src/app/Topbar.test.tsx` | 1274 | `L1207-L1273` | PASS (<= 1274 and exact) |
| `docs/qa/KAN-947/unit-test-results.txt` | 31 | `L1-L31` | PASS (exact 31 lines; 82/82 tests passed, `HeaderPills.tsx` 100% Stmts / 96.92% Branch / 100% Funcs / 100% Lines) |
| `docs/qa/KAN-947/build-check.txt` | 36 | `L1-L36` | PASS (exact 36 lines; `typecheck`, `eslint --max-warnings 0`, `vite build`, `check_no_dashes --all` all `exit=0`) |
| `docs/qa/KAN-947/git-diff.patch` | 548 | `L1-L548` | PASS (exact 548 lines) |

---

## 4. Visual & Responsive Screenshot Inspection (6 PNGs)

1. **`01-mobile-390x844-light.png` & `02-mobile-390x844-dark.png` (Mobile 390x844 Light & Dark - `1` Active Link)**:
   - Hamburger (`left: 6px`), back breadcrumb chevron, `Iss...` layout switcher, `44x44px` `+` button, compact `[globe 1]` warning pill (`42px` wide), `44x44px` search button, notifications bell, and `44x44px` `AO` avatar (`right: 384px`) all fit inside the `390px` viewport with zero horizontal scroll or clipping.
   - Warning callout pill tokens (`--callout-warning-bg`, `--callout-warning-border`, `--callout-warning-fg`) provide crisp WCAG AA legibility in both Light and Dark themes. Zero `"Reconnecting..."` banner.
2. **`03-desktop-1440x900-light.png` & `04-desktop-1440x900-dark.png` (Desktop 1440x900 Light & Dark - `3` Active Links)**:
   - Desktop topbar displays the full verbose `[globe 3 Public Links Active]` pill (`168px` wide) cleanly between `+ New Issue` and `System Search Ctrl+K` with generous horizontal spacing and zero regressions in Light or Dark mode. Zero `"Reconnecting..."` banner.
3. **`05-mobile-390x844-dark-avatar-menu.png` (Mobile 390x844 Dark - Open Avatar Menu Dropdown + `3` Active Links)**:
   - Confirms `.kb-topbar` `overflow: visible`: the `.kb-avatar-menu` popover extends cleanly from `top: 55.5px` down to `bottom: 831.5px` (`right: 384px`) below the `52px` topbar with zero vertical or horizontal clipping while `[globe 3]` remains compact in the header bar. Zero `"Reconnecting..."` banner.
4. **`06-mobile-390x844-light-timeline-3links.png` (Mobile 390x844 Light - `Timeline` Layout + `3` Active Links)**:
   - With `Timeline` active and `3` public links, the mobile layout switcher truncates cleanly to `Tim...` (`60.9px`) so hamburger (`left: 6px`), `[globe 3]` (`45px`), bell, and `AO` avatar (`right: 384px`) all stay strictly within `390px` (`docScrollWidth = 390`). Zero `"Reconnecting..."` banner.

---

## 5. Final Verdict

Verdict: APPROVED
