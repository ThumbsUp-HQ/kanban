# Verification Packet: KAN-952

**Summary:** [DESIGN-AUDIT-28] Scope solid crimson Delete override and polish Cycles/Modules width and disclosure.

**Branch:** `feat/KAN-952` (rooted at `98d23668f`)

## Turn-1 Primary Source Files

- `kanban/web/src/features/settings/ProjectSettingsPage.css` - Scope solid crimson `.kb-btn-danger` and `.kb-btn-danger:hover:not(:disabled)` strictly under `.kb-settings-container`
- `kanban/web/src/app/AppShell.css` - Allow Cycles/Modules containers `max-width: 1200px`, restyle `.kb-modules-advanced-fields` as a borderless disclosure, add ghost-danger styling for Cycles/Modules row `Delete` buttons with `--danger-fg` / `--danger-bg` hover/focus, and align `.kb-module-item` actions on a trailing grid column (with mobile stack fallback)
- `kanban/web/src/app/routes.tsx` - Update Modules disclosure `<summary>` text from `"Optional Dates & Description"` to `"+ Add dates & description (optional)"`
- `kanban/web/src/app/routes.test.tsx` - Update existing disclosure summary assertion to match `"+ Add dates & description (optional)"`
- `kanban/web/src/app/routesDeepCoverage.test.tsx` - Add KAN-952 test verifying borderless disclosure copy, CSS rules, and `>= 4.5:1` Light/Dark contrast for `--danger-fg` on `--surface-card` and `--danger-bg`
- `kanban/web/src/features/settings/__tests__/ProjectSettingsPage.test.tsx` - Add KAN-952 test asserting solid `.kb-btn-danger` is scoped strictly under `.kb-settings-container`

## Verification Summary

1. **Scoped solid danger button:** `ProjectSettingsPage.css` now prefixes both `.kb-btn-danger` and `.kb-btn-danger:hover:not(:disabled)` with `.kb-settings-container`, stopping global crimson leakage onto Cycles and Modules.
2. **Ghost-danger row Delete buttons:** Cycles and Modules `.kb-btn-danger` buttons render with `background: transparent`, `color: var(--danger-fg)`, and `border-color: transparent`, switching to `background: var(--danger-bg)` on hover/focus-visible. Verified `>= 4.5:1` contrast in both Light (`#881337` on `#ffffff` and `#ffe4e6`) and Dark (`#fecdd3` on `#151820` and `#4c0519`) themes.
3. **Width, trailing grid, and borderless disclosure:** `[data-testid="project-cycles-view"]` and `[data-testid="project-modules-view"]` allow `max-width: 1200px`. `.kb-module-item` uses `grid-template-columns: minmax(0, 1fr) auto` with `.kb-module-actions { justify-content: flex-end; }` (stacking cleanly on `<= 767px`). `.kb-modules-advanced-fields` is borderless and transparent with `<summary>+ Add dates & description (optional)</summary>`.
4. **Tests:** 6 test files, 174 passed (174), `EXIT=0` (`routesDeepCoverage.test.tsx`, `routes.test.tsx`, `ProjectSettingsPage.test.tsx`, `cssTokensAudit.test.ts`, `reducedMotionAudit.test.tsx`, `theme.test.ts`).
5. **Build and lint:** `tsc -b --noEmit` (`EXIT=0`), `eslint --max-warnings 0` (`EXIT=0`), `vite build` (`EXIT=0`), `check_no_dashes.py --all` (`EXIT=0`).
6. **Visual proof:** 4 Desktop `1440x900` Playwright PNGs captured against built `dist/` with mocked auth session and stubbed `WebSocket`/`EventSource` (`OPEN` state), verified free of offline/reconnecting banners:
   - `docs/qa/KAN-952/screenshots/cycles-desktop-light-1440x900.png` (Light: transparent bg, `rgb(136, 19, 55)`, `1200px`, no offline banner)
   - `docs/qa/KAN-952/screenshots/cycles-desktop-dark-1440x900.png` (Dark: transparent bg, `rgb(254, 205, 211)`, `1200px`, no offline banner)
   - `docs/qa/KAN-952/screenshots/modules-desktop-light-1440x900.png` (Light: ghost Delete, `0px` disclosure border, `729.984px 305.016px` grid)
   - `docs/qa/KAN-952/screenshots/modules-desktop-dark-1440x900.png` (Dark: ghost Delete, `0px` disclosure border, `729.984px 305.016px` grid)
