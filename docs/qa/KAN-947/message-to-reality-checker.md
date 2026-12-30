# Verification Handoff - KAN-947

Ticket: **KAN-947** (`[DESIGN-AUDIT-23] Fix P0 mobile 390px Topbar overflow clipping hamburger and avatar with active public link pill`)
Branch: `feat/KAN-947`
Specialist Reviews:
- API Specialist (`docs/qa/KAN-947/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-947/ui-specialist-review.md`): Pending independent `ui-designer` review

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/app/HeaderPills.tsx` | `L46-L108` | Wraps `PublicShareHeaderLink` icon, count, and verbose label (`" Public Link Active"` / `" Public Links Active"`) in dedicated spans (`.kb-header-public-share-pill-icon`, `.kb-header-public-share-pill-count`, `.kb-header-public-share-pill-label`), sets `aria-label` and `title` to `"1 public link active"` / `"3 public links active"` on `<Link>`, `<a>`, and `<span role="status">`, and preserves exact `textContent` (`🌐 N Public Link(s) Active`) with zero inline styles. |
| `kanban/web/src/app/Topbar.css` | `L1-L19`, `L184-L229`, `L268-L273`, `L674-L707` | Adds `width: 100%; max-width: 100%; min-width: 0;` to `.kb-topbar` while preserving `overflow: visible` at `<= 768px` so `.kb-avatar-menu`, `NotificationsBell`, `LayoutSwitcher`, and `Breadcrumb` popovers never clip vertically. Adds `.kb-header-pills` container rules, sets `flex-shrink: 0;` on `.kb-avatar-wrapper` and `.kb-avatar-button` (hamburger already `flex-shrink: 0;`), hides `.kb-header-public-share-pill-label` at `@media (max-width: 639px)`, and allows `.kb-topbar-views` / `.kb-layout-switcher-mobile-label` to shrink and truncate cleanly without pushing outer controls off-screen. |
| `kanban/web/src/app/HeaderPills.test.tsx` | `L350-L429` | Adds `KAN-947` tests covering singular `<Link>`, plural `<a>`, `<span role="status">`, `aria-label`, responsive spans, zero inline styles, live `PUBLIC_SHARES_CHANGED_EVENT` updates, and fetch error handling (`100%` Stmts / `96.92%` Branch / `100%` Funcs / `100%` Lines on `HeaderPills.tsx`). |
| `kanban/web/src/app/Topbar.test.tsx` | `L1207-L1273` | Verifies `.kb-topbar` bounds, `flex-shrink: 0` on hamburger/avatar, `@media (max-width: 639px)` label hiding and switcher truncation, active public share pill rendering inside `Topbar` with zero inline styles, and unclipped open avatar menu. |
| `docs/qa/KAN-947/unit-test-results.txt` | `L1-L31` | Verbatim Vitest output (`5/5` test files, `82/82` tests passed, `HeaderPills.tsx` `100%` Stmts / `96.92%` Branch / `100%` Funcs / `100%` Lines). |
| `docs/qa/KAN-947/build-check.txt` | `L1-L36` | Verbatim `tsc -b --noEmit`, `eslint --max-warnings 0` on touched TS/TSX files, `vite build`, and `scripts.check_no_dashes --all` (`exit=0` each). |

## Additional Proof Artifacts

- `docs/qa/KAN-947/git-diff.patch` (`L1-L548`): Commit-scoped diff strictly against the 4 target files.

## Turn-2 Visual Proof Screenshots

- `docs/qa/KAN-947/screenshots/01-mobile-390x844-light.png` (Mobile `390x844` Light: `docScrollWidth: 390`, `topbarScrollWidth: 390`, Hamburger `left: 6`, compact pill `🌐 1` `42px` with `aria-label="1 public link active"` and `labelDisplay: "none"`, Avatar `right: 384`, zero `Reconnecting...` toast)
- `docs/qa/KAN-947/screenshots/02-mobile-390x844-dark.png` (Mobile `390x844` Dark: `docScrollWidth: 390`, `topbarScrollWidth: 390`, Hamburger `left: 6`, compact pill `🌐 1` `42px`, Avatar `right: 384`, zero `Reconnecting...` toast)
- `docs/qa/KAN-947/screenshots/03-desktop-1440x900-light.png` (Desktop `1440x900` Light: `docScrollWidth: 1440`, `topbarScrollWidth: 1184`, full pill `🌐 3 Public Links Active` `168px` with `aria-label="3 public links active"`, zero `Reconnecting...` toast)
- `docs/qa/KAN-947/screenshots/04-desktop-1440x900-dark.png` (Desktop `1440x900` Dark: `docScrollWidth: 1440`, `topbarScrollWidth: 1184`, full pill `🌐 3 Public Links Active` `168px`, zero `Reconnecting...` toast)
- `docs/qa/KAN-947/screenshots/05-mobile-390x844-dark-avatar-menu.png` (Mobile `390x844` Dark with open Avatar Menu: menu bounds `top: 55.5, bottom: 831.5, height: 776, right: 384` completely unclipped below `52px` Topbar, compact pill `🌐 3` `45px`, zero `Reconnecting...` toast)
- `docs/qa/KAN-947/screenshots/06-mobile-390x844-light-timeline-3links.png` (Mobile `390x844` Light with `layout=timeline` and `3` links: `docScrollWidth: 390`, `topbarScrollWidth: 390`, Hamburger `left: 6`, truncated switcher `60.9px`, compact pill `🌐 3` `45px`, Avatar `right: 384`, zero `Reconnecting...` toast)
