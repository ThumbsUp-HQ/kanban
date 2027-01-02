# Verification Handoff - KAN-932 (r4)

**FIRST STEP: Call `repo_view_image` on ALL 5 canonical screenshots below before grading:**
1. `docs/qa/KAN-932/screenshots/01-drawer-kan1-desktop-1440x900-light.png` - Desktop `1440x900` Light
2. `docs/qa/KAN-932/screenshots/02-drawer-kan1-desktop-1440x900-dark.png` - Desktop `1440x900` Dark
3. `docs/qa/KAN-932/screenshots/03-drawer-kan1-tablet-1024x768-light.png` - Tablet `1024x768` Light
4. `docs/qa/KAN-932/screenshots/04-drawer-kan1-mobile-390x844-light.png` - Mobile `390x844` Light
5. `docs/qa/KAN-932/screenshots/05-drawer-kan1-mobile-390x844-dark.png` - Mobile `390x844` Dark

All 5 PNGs were freshly captured from the built Vite app by `kanban/web/e2e/kan932-rail-layout.spec.ts` (`PLAYWRIGHT_EXIT=0`, zero offline `Reconnecting...` chips, stale redundant PNGs `06`-`10` pruned).

Ticket: **KAN-932** (`[DESIGN-AUDIT-09] Fix Issue Drawer mobile +149px right clipping and desktop Properties Rail overflow`, r4 bounce fix)
Branch: `fix/kan932-r3` (rebased cleanly onto `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`)
Specialist Reviews:
- API Specialist (`docs/qa/KAN-932/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-932/ui-specialist-review.md`): intact for fresh replacement against merged HEAD.

`IssueSurface.tsx` is untouched (disjoint from KAN-985).

## Exact File & Artifact Counts

- **Manifest entries (`docs/qa/KAN-932/changed-files-manifest.txt`):** `21` verified SHA-256 entries (`sha256sum -c`: `21/21 OK`, `0 FAILED`).
- **`docs/qa/KAN-932/` artifacts in manifest:** `12` (`7` docs/log/patch files + `5` canonical PNG screenshots; excludes `changed-files-manifest.txt` itself).
- **Source & test files in manifest:** `9` (`IssueSurface.css`, `IssueSurface.test.tsx`, `PropertiesRail.css`, `PropertiesRail.test.tsx`, `AssigneesRow.tsx`, `AssigneesRow.test.tsx`, `StatePriorityRows.tsx`, `StatePriorityRows.test.tsx`, `e2e/kan932-rail-layout.spec.ts`).

## r4 Defect Resolutions

1. **Real-layout Playwright E2E test (`kanban/web/e2e/kan932-rail-layout.spec.ts`):**
   - Measures `getBoundingClientRect().right <= window.innerWidth` AND `document.documentElement.scrollWidth <= window.innerWidth` for every visible rail control across Desktop (`1440x900` Light/Dark), Tablet (`1024x768` Light), and Mobile (`390x844` Light/Dark).
   - Asserts full untruncated `Target Environment` label on all 5 viewports and unclipped `In Progress` selector on Desktop & Tablet (`1024x768`).
   - Exact raw output recorded in `docs/qa/KAN-932/unit-test-results.txt` (`1 passed`, `PLAYWRIGHT_EXIT=0`, `page_errors=0`, `console_errors=0`, `csp_notices=10` pre-existing `kanban/web/e2e/support/csp.ts:6` `PRODUCTION_CSP` notice served by `kanban/web/vite.config.ts:19`, documented transparently):

| Screenshot | `docScrollWidth` / `innerWidth` | `railOverflowCount` | `targetEnvText` (`right`) | `inProgressText` (`right` / clipped) | `vendorRight` | `reconnectingChip` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `01-drawer-kan1-desktop-1440x900-light.png` | `1440 / 1440` | `0` | `Target Environment` (`1226.6`) | `In Progress` (`770` / `false`) | `1381` | `null` |
| `02-drawer-kan1-desktop-1440x900-dark.png` | `1440 / 1440` | `0` | `Target Environment` (`1226.6`) | `In Progress` (`770` / `false`) | `1381` | `null` |
| `03-drawer-kan1-tablet-1024x768-light.png` | `1024 / 1024` | `0` | `Target Environment` (`465.7`) | `In Progress` (`617.7` / `false`) | `1005.7` | `null` |
| `04-drawer-kan1-mobile-390x844-light.png` | `390 / 390` | `0` | `Target Environment` (`132.4`) | `In Progress` (`309` / `false`) | `252` | `null` |
| `05-drawer-kan1-mobile-390x844-dark.png` | `390 / 390` | `0` | `Target Environment` (`132.4`) | `In Progress` (`309` / `false`) | `252` | `null` |

2. **Mandated boundary unit test fixture & `>= 95%` coverage:**
   - Preserved `mockReset()` / `waitFor` race fixes from `2f4733a04` in `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx`.
   - Added `Target Environment` custom field + long-email-handle (`vendor-contact-engineering-platform@example.com`) boundary test wrapped in `QueryClientProvider` alongside the r3 fallback branch tests.
   - Exact verbatim Vitest v8 coverage table from `docs/qa/KAN-932/unit-test-results.txt` (`Test Files  4 passed (4)`, `Tests  139 passed (139)`, `VITEST_EXIT=0`):

| File | % Stmts | % Branch | % Funcs | % Lines | Uncovered Line #s |
| :--- | :---: | :---: | :---: | :---: | :--- |
| All files | 99.42 | 97.16 | 98.9 | 99.37 | |
| `AssigneesRow.tsx` | 100 | 98.31 | 100 | 100 | `109,218` |
| `PropertiesRail.tsx` | 99.07 | 96.26 | 98.27 | 98.97 | `462,731` |
| `StatePriorityRows.tsx` | 100 | 100 | 100 | 100 | |

3. **Build check (`docs/qa/KAN-932/build-check.txt`):**
   - `pnpm --dir kanban/web run typecheck` -> `EXIT=0`
   - `pnpm --dir kanban/web exec eslint --max-warnings 0 e2e/kan932-rail-layout.spec.ts src/features/drawer-rail/PropertiesRail.test.tsx` -> `EXIT=0`
   - `pnpm --dir kanban/web run build` -> `EXIT=0`
   - `uv run python -m scripts.check_no_dashes --all` -> `EXIT=0`

## Turn-1 Primary Source Files

| File | Purpose |
| :--- | :--- |
| `kanban/web/e2e/kan932-rail-layout.spec.ts` | Real-layout Playwright test verifying zero horizontal overflow, unclipped `Target Environment` and `In Progress`, and capturing the 5 canonical PNGs. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx` | Responsive rail tests, r3 fallback branch tests, and r4 `Target Environment` + long-email-handle boundary test (`PropertiesRail.tsx` branch coverage `96.26%`). |
| `kanban/web/src/features/drawer-rail/PropertiesRail.css` | Base `.prop-row` grid, full-width stacking for `cycle` and `assignees`, `.assignee-pill__text` ellipsis, non-shrinking icon/remove button. |
| `kanban/web/src/features/drawer/IssueSurface.css` | `.surface--drawer`, `.surface__body`, and `.surface__rail` `min-width: 0; overflow-x: hidden;` and `@media (max-width: 767px)` responsive rules. |
| `docs/qa/KAN-932/unit-test-results.txt` | Full raw untruncated Vitest + v8 coverage + Playwright E2E output (`VITEST_EXIT=0`, `PLAYWRIGHT_EXIT=0`). |
| `docs/qa/KAN-932/build-check.txt` | Full raw output with literal `EXIT=0` per command including `uv run python -m scripts.check_no_dashes --all`. |
| `docs/qa/KAN-932/api-specialist-review.md` | Literal `N/A - UI-Only Ticket`. |
