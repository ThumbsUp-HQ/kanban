# Verification Handoff - KAN-932 (r2)

Ticket: **KAN-932** (`[DESIGN-AUDIT-09] Fix Issue Drawer mobile +149px right clipping and desktop Properties Rail overflow`, including Pass 3 Real-Data & Tablet `1024x768` Addendum and r2 bounce fix)
Branch: `feat/KAN-932-r2`
Specialist Reviews:
- API Specialist (`docs/qa/KAN-932/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-932/ui-specialist-review.md`): `APPROVED` (prior Pass 3 audit; r2 changes only `StatePriorityRows.tsx:130` to drop duplicate emoji prefix in `<option>`)

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/features/drawer-rail/StatePriorityRows.tsx` | `L115-L138` | Drops duplicate `<StateBadge testId="prop-state-badge" />` AND drops duplicate emoji prefix icon in `<option>` labels (`{s.name}` at `L130`). |
| `kanban/web/src/features/drawer-rail/StatePriorityRows.test.tsx` | `L132-L185` | Verifies `Crazy_Ideas` and `In Progress` render plain text without duplicate emoji prefixes (scoped `within(stateSelect)`) and `prop-state-badge` is absent. |
| `kanban/web/src/features/drawer/IssueSurface.css` | `L290-L305`, `L333-L341`, `L524-L538`, `L1280-L1293` | `@container` and `@media (max-width: 767px)` `.surface__rail` `width: 100%; min-width: 0; max-width: 100%;` reset, ID select resets, and note that `L1286` is `@media (prefers-reduced-motion: reduce)`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.css` | `L5-L30`, `L42-L65`, `L165-L215`, `L658-L680` | `.surface__rail` `min-width: 0; overflow-x: hidden;`, `.prop-row` proportional grid, `.assignee-pill` ellipsis with `flex-shrink: 0` icon/`x`, mobile reset. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L31-L34`, `L206-L238` | `formatHandleLabel` prevents leading `@` on email-as-handle; compact `display_name` with full email tooltip and `Remove <email>` `aria-label`. |
| `docs/qa/KAN-932/primary-source-excerpts.md` | `L1-L80` | Verbatim excerpts for `StatePriorityRows.tsx:115-138` and `IssueSurface.css:290-305,333-341,1280-1293`. |
| `docs/qa/KAN-932/unit-test-results.txt` | `L1-L491` | Verbatim Vitest + v8 coverage log (`4 passed (4)`, `125 passed (125)`, `All files: 100% Stmts / 98.67% Branch / 100% Funcs / 100% Lines`, `StatePriorityRows.tsx: 100% / 100% / 100% / 100%`, `AssigneesRow.tsx: 100% / 98.26% / 100% / 100%`, literal `EXIT=0` at `L491`). |
| `docs/qa/KAN-932/build-check.txt` | `L1-L37` | Verbatim build checks with literal `EXIT=0` per command: `pnpm typecheck`, `pnpm lint` (`eslint . --max-warnings 0`), `pnpm build` (`tsc -b && vite build`), and `scripts.check_no_dashes --all`. |
| `docs/qa/KAN-932/git-diff.patch` | `L1-L64` | Commit-scoped r2 diff covering `StatePriorityRows.tsx` and `StatePriorityRows.test.tsx`. |

## Turn-2 Visual Proof Screenshots

All 10 PNGs captured against built `kanban/web/dist` with mocked APIs (zero offline/reconnecting banners, zero right clipping, unclipped `In Progress` plain label without duplicate state badge):

- `docs/qa/KAN-932/screenshots/01-drawer-kan1-desktop-1440x900-light.png` - Desktop `1440x900` Light (`State`: plain `In Progress`, wrapped `Target Environment`, wrapped assignee chips).
- `docs/qa/KAN-932/screenshots/02-drawer-kan1-desktop-1440x900-dark.png` - Desktop `1440x900` Dark (same verified bounds).
- `docs/qa/KAN-932/screenshots/03-drawer-kan1-tablet-1024x768-light.png` - Tablet Light top of drawer.
- `docs/qa/KAN-932/screenshots/04-drawer-kan1-tablet-1024x768-dark.png` - Tablet Dark top of drawer.
- `docs/qa/KAN-932/screenshots/05-drawer-kan1-mobile-390x844-light.png` - Mobile Light top of drawer (`scrollWidth=390`).
- `docs/qa/KAN-932/screenshots/06-drawer-kan1-mobile-390x844-dark.png` - Mobile Dark top of drawer (`scrollWidth=390`).
- `docs/qa/KAN-932/screenshots/07-drawer-kan1-tablet-1024x768-rail-dark.png` - Tablet Dark scrolled to Properties Rail.
- `docs/qa/KAN-932/screenshots/08-drawer-kan1-mobile-390x844-rail-light.png` - Mobile Light scrolled to Properties Rail.
- `docs/qa/KAN-932/screenshots/09-drawer-kan1-mobile-390x844-rail-dark.png` - Mobile Dark scrolled to Properties Rail.
- `docs/qa/KAN-932/screenshots/10-drawer-kan1-mobile-390x844-comment-light.png` - Mobile Light scrolled to Comment card.

## Out-of-Scope Pre-Existing Observations

- `CreatedByRow.tsx` (outside KAN-932 target file list) still prepends `@` to email-as-handle values inside `Advanced Properties`.
- On Desktop `1440x900` inside the `320px` rail, `Cycle` displays `Phase 0 - Found...` because `DatesCycleModulesRows.tsx` (outside target file list) appends ` [active] (5/12)` to the option text.
