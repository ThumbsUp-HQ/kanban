# Verification Handoff - KAN-932 (r3)

Ticket: **KAN-932** (`[DESIGN-AUDIT-09] Fix Issue Drawer mobile +149px right clipping and desktop Properties Rail overflow`, r3 bounce fix)
Branch: `fix/kan932-r3` (branched from `main` `17739c13331dd84a0de6e8d112c5932a929f3b37`)
Specialist Reviews:
- API Specialist (`docs/qa/KAN-932/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-932/ui-specialist-review.md`): `APPROVED` (prior r2 audit; r3 edits only `PropertiesRail.test.tsx`, `docs/qa/KAN-932/` evidence, and recaptured `08`/`09` PNGs)

`IssueSurface.tsx` is untouched (disjoint from KAN-985).

## First-Turn Visual Inspection Targets

Inspect these 4 screenshots first:
1. `docs/qa/KAN-932/screenshots/01-drawer-kan1-desktop-1440x900-light.png` - Desktop `1440x900` Light (`Cycle` selector and `vendor-contact@example.com` pill unclipped inside `320px` rail).
2. `docs/qa/KAN-932/screenshots/02-drawer-kan1-desktop-1440x900-dark.png` - Desktop `1440x900` Dark (same verified bounds).
3. `docs/qa/KAN-932/screenshots/08-drawer-kan1-mobile-390x844-rail-light.png` - Mobile `390x844` Light Properties Rail (recaptured r3: **zero `Reconnecting...` pill**; `QA Sentinel Bot`, `vendor-contact@example.com`, `Phase 0 - Foundation [active] (5/12)` Cycle select, wrapped **`Target Environment`** custom field label + `Staging` select + `Staging` badge, and `Advanced Properties` card all clearly visible and unclipped inside `390px`).
4. `docs/qa/KAN-932/screenshots/09-drawer-kan1-mobile-390x844-rail-dark.png` - Mobile `390x844` Dark Properties Rail (recaptured r3: **zero `Reconnecting...` pill**; same verified bounds).

## r3 Defect Resolutions

1. **`PropertiesRail.tsx` branch coverage raised from `94.05%` to `96.26%` (`>= 95.0%`):**
   - Added targeted unit test in `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx` (`PropertiesRail fallback branches (KAN-932 r3)`) covering read-only priority slug fallback, cycle zero `completed_count` fallback (`(0/5)`), and `devLinksCount` filtering (`null`, `pr`, `development`).
   - Exact verbatim Vitest v8 coverage table from `docs/qa/KAN-932/unit-test-results.txt` (`Test Files  4 passed (4)`, `Tests  138 passed (138)`, `EXIT=0`):

| File | % Stmts | % Branch | % Funcs | % Lines | Uncovered Line #s |
| :--- | :---: | :---: | :---: | :---: | :--- |
| All files | 99.42 | 97.16 | 98.9 | 99.37 | |
| `AssigneesRow.tsx` | 100 | 98.31 | 100 | 100 | `109,218` |
| `PropertiesRail.tsx` | 99.07 | 96.26 | 98.27 | 98.97 | `462,731` |
| `StatePriorityRows.tsx` | 100 | 100 | 100 | 100 | |

2. **`build-check.txt` re-run with exact DoD command `uv run python -m scripts.check_no_dashes --all`:**
   - `pnpm --dir kanban/web run typecheck` -> `EXIT=0`
   - `pnpm --dir kanban/web run lint` -> `EXIT=0`
   - `pnpm --dir kanban/web run build` -> `EXIT=0`
   - `uv run python -m scripts.check_no_dashes --all` -> `EXIT=0` (exact DoD command, not bare `python3`)

3. **Mobile rail visual proof recaptured cleanly (`08` and `09`):**
   - `08-drawer-kan1-mobile-390x844-rail-light.png`: `docScrollWidth=390`, `drawerWidth=390`, `railWidth=390`, `envVisible=true` (`envRect: x=16, y=678, w=116, h=33, right=132`), `vendorRect: x=16, y=261, w=236, h=22, right=252`, `reconnectingChip=null`.
   - `09-drawer-kan1-mobile-390x844-rail-dark.png`: `docScrollWidth=390`, `drawerWidth=390`, `railWidth=390`, `envVisible=true` (`envRect: x=16, y=678, w=116, h=33, right=132`), `vendorRect: x=16, y=261, w=236, h=22, right=252`, `reconnectingChip=null`.

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/features/drawer/IssueSurface.css` | `L1-L19`, `L47-L54`, `L84-L90`, `L307-L341` | `.surface--drawer` (`L7`), `.surface__body` (`L50`), and `.surface__rail` (`L87`) all explicitly declare `min-width: 0;` and `overflow-x: hidden;`. Reconciled against `IssueSurface.test.tsx:3452-3469`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.css` | `L19-L28`, `L102-L121`, `L220-L222`, `L244-L256` | Base `.prop-row` keeps `grid-template-columns: minmax(96px, 0.8fr) minmax(0, 1.2fr);`. Full-width stacking on `.prop-row[data-prop="cycle"], .prop-row[data-prop="assignees"]` keeps desktop Cycle select and `vendor-contact@example.com` pill unclipped inside the `320px` rail. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx` | `L1216-L1367` | Verifies `.prop-row` responsive CSS invariants and r3 fallback branches (`PropertiesRail.tsx` branch coverage `96.26%`). |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L27-L34`, `L206-L250` | `normalizeHandle`, `formatHandleLabel`, email-as-handle `display_name` preference, tooltip, and remove button rules. |
| `docs/qa/KAN-932/unit-test-results.txt` | full file | Untruncated Vitest + v8 coverage output (`4 passed (4)`, `138 passed (138)`, literal `EXIT=0`). |
| `docs/qa/KAN-932/build-check.txt` | full file | Untruncated output with literal `EXIT=0` per command including `uv run python -m scripts.check_no_dashes --all`. |
| `docs/qa/KAN-932/api-specialist-review.md` | `L1` | Literal `N/A - UI-Only Ticket`. |

## Full Screenshot Inventory (`docs/qa/KAN-932/screenshots/`)

- `01-drawer-kan1-desktop-1440x900-light.png`: `1440x900` Light. Unclipped Cycle select and `vendor-contact@example.com` pill inside `320px` rail.
- `02-drawer-kan1-desktop-1440x900-dark.png`: `1440x900` Dark. Same verified bounds.
- `03-drawer-kan1-tablet-1024x768-light.png`: `1024x768` Light, Properties Rail.
- `04-drawer-kan1-tablet-1024x768-dark.png`: `1024x768` Dark, Properties Rail.
- `05-drawer-kan1-mobile-390x844-light.png`: `390x844` Light top of drawer.
- `06-drawer-kan1-mobile-390x844-dark.png`: `390x844` Dark top of drawer.
- `07-drawer-kan1-tablet-1024x768-rail-dark.png`: `1024x768` Dark Properties Rail.
- `08-drawer-kan1-mobile-390x844-rail-light.png`: `390x844` Light Properties Rail (r3 recapture, zero `Reconnecting...` chip, `Target Environment` + `Staging` + `vendor-contact@example.com` + `Cycle` all visible and unclipped).
- `09-drawer-kan1-mobile-390x844-rail-dark.png`: `390x844` Dark Properties Rail (r3 recapture, zero `Reconnecting...` chip, same verified bounds).
- `10-drawer-kan1-mobile-390x844-comment-light.png`: `390x844` Light Comment card.
