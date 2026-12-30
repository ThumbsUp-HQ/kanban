# Verification Handoff - KAN-932

Ticket: **KAN-932** (`[DESIGN-AUDIT-09] Fix Issue Drawer mobile +149px right clipping and desktop Properties Rail overflow`, including Pass 3 Real-Data & Tablet `1024x768` Addendum)
Branch: `feat/KAN-932`
Specialist Reviews:
- API Specialist (`docs/qa/KAN-932/api-specialist-review.md`): `N/A - UI-Only Ticket`

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/features/drawer-rail/PropertiesRail.css` | `L5-L34`, `L42-L141` | `.surface__rail` sets `min-width: 0; max-width: 100%; overflow-x: hidden;`; `.prop-row` uses `grid-template-columns: minmax(96px, 0.8fr) minmax(0, 1.2fr)` and `flex: 0 0 auto` (plus `.surface__rail > * { flex-shrink: 0; }`) preventing vertical collapse in stacked scroll containers; `.custom-fields-rail-label-text` wraps with `white-space: normal; overflow: visible;` so `Target Environment` never truncates; `.prop-row__value` uses `flex-wrap: wrap; min-width: 0; gap: var(--space-2, 8px);`; `#prop-state-select` and `#prop-cycle-select` reset to `min-width: 0; max-width: 100%; flex: 1 1 96px; text-overflow: ellipsis;`; `.prop-row[data-prop="priority"] .prop-row__select` stays side-by-side with `flex: 1 1 0; min-width: 0;`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.css` | `L165-L228`, `L357-L382`, `L483-L510`, `L554-L566`, `L624-L639`, `L658-L680` | `.assignee-pill` adds `max-width: 100%; min-width: 0;`, `.assignee-pill__text` applies `overflow: hidden; text-overflow: ellipsis; white-space: nowrap;`, avatar/icon and `.assignee-pill__remove` use `flex-shrink: 0;`; `.assignees-menu` and `.labels-dropdown__menu` anchor `left: auto; right: 0; max-width: min(..., calc(100vw - 32px));`; `.parent-row__controls` and `.parent-row__current` wrap cleanly; `@container (max-width: 879px)` and `@media (max-width: 879px)` reset `.surface__rail` to `width: 100%; min-width: 0; max-width: 100%;`. |
| `kanban/web/src/features/drawer/IssueSurface.css` | `L1-L119`, `L289-L399`, `L444-L462` | Adds `min-width: 0; overflow-x: hidden; box-sizing: border-box;` on `.surface--drawer`, `.surface__body`, `.surface__prose`, and `.surface__rail`; wraps `.comment-card__header`, `.comment-card__author-info`, `.comment-card__header-actions`, and `.comment-card__delete-confirm`; adds `grid-auto-rows: max-content;` on single-column `.surface__body` and resets `.surface__rail` to `width: 100%; min-width: 0; max-width: 100%;` across `@container issue-surface (max-width: 879px)`, `@media (max-width: 767px), (max-height: 540px)`, and `.surface--split` breakpoints; resets `.surface__rail #prop-state-select, .surface__rail #prop-cycle-select` to `min-width: 0; max-width: 100%; flex: 1 1 96px;`. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L31-L34`, `L188-L190`, `L206-L246`, `L284-L295` | Adds `formatHandleLabel` so handles containing `@` (e.g. `adamoutler@gmail.com`) never receive a leading `@`; renders compact `display_name` on USER email-as-handle chips with full email in `title` and normalized `Remove adamoutler@gmail.com` `aria-label`; preserves KAN-926 `@alex_rivera` and `AGENT` normalization; adds `title={asg.free_text}` on external pill text. |
| `kanban/web/src/features/drawer-rail/StatePriorityRows.tsx` | `L43-L150` | Removes duplicate `<StateBadge testId="prop-state-badge" />` prefix icon inside the `State` rail cell so `"In Progress"` and custom workflow state emojis retain full select width without clipping. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.test.tsx` | `L640-L731` | Unit test covering email-as-handle compact `display_name`, bare email fallback, empty display name fallback, external pill tooltip, and dropdown suggestion formatting without leading `@`; all KAN-926 tests remain green. |
| `kanban/web/src/features/drawer-rail/StatePriorityRows.test.tsx` | `L150-L229` | Unit tests verifying removal of duplicate `prop-state-badge`, preserved custom emoji `<option>` labels, and `pending`/`rejected`/`approved` gate status pills (`100%` coverage across all metrics). |
| `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx` | `L1005-L1088` | CSS contract tests verifying `flex-wrap: wrap`, `minmax(96px, 0.8fr) minmax(0, 1.2fr)`, `flex: 0 0 auto`, ellipsis truncation, `flex-shrink: 0`, `Target Environment` wrapping override, right-anchored menus, ID select resets, and rendered email-as-handle pill without `prop-state-badge`. |
| `kanban/web/src/features/drawer/IssueSurface.test.tsx` | `L3393-L3432` | CSS contract tests verifying `min-width: 0; overflow-x: hidden;` on `.surface--drawer`/`.surface__body`/`.surface__rail`, mobile `.surface__rail` reset, and comment action wrapping. |
| `docs/qa/KAN-932/unit-test-results.txt` | `L1-L3`, `L975-L988` | Raw Vitest command header, passing summary, and v8 coverage table (`4 passed (4)`, `124 passed (124)`, `All files: 100% Stmts / 98.69% Branch / 100% Funcs / 100% Lines`, `AssigneesRow.tsx: 100% / 98.26% / 100% / 100%`, `StatePriorityRows.tsx: 100% / 100% / 100% / 100%`; full 988-line log on disk). |
| `docs/qa/KAN-932/build-check.txt` | `L1-L36` | Full exit-0 output for `pnpm typecheck`, `pnpm lint` (`--max-warnings 0`), `pnpm build`, and `uv run python -m scripts.check_no_dashes --all`. |
| `docs/qa/KAN-932/git-diff.patch` | `L1-L908` | Commit-scoped diff covering exclusively the 8 target files (`489 insertions(+), 47 deletions(-)`). |

## Turn-2 Visual Proof Screenshots

All 10 PNGs captured via headless Chromium against the built `kanban/web/dist` bundle with mocked APIs (`clipped: []`, `overlaps: []`, `docOverflow: false`, `badgeCount: 0`, `hasDoubleAt: false`, `hasReconnecting: false`, `hasOfflineToast: false` across every viewport):

- `docs/qa/KAN-932/screenshots/01-drawer-kan1-desktop-1440x900-light.png` - Desktop Light (`scrollWidth=1440`, `State`: `In Progress` 71px text in 155px select, `Adam Outler` chip with full email in `title`, wrapped `Target Environment` `82x33` `scrollW=82`, unclipped comment `# Edit Delete`).
- `docs/qa/KAN-932/screenshots/02-drawer-kan1-desktop-1440x900-dark.png` - Desktop Dark (same verified bounds and full `Target Environment` wrapping).
- `docs/qa/KAN-932/screenshots/03-drawer-kan1-tablet-1024x768-light.png` - Tablet Light top of drawer (`scrollWidth=1024`, zero right clipping).
- `docs/qa/KAN-932/screenshots/04-drawer-kan1-tablet-1024x768-dark.png` - Tablet Dark top of drawer (`scrollWidth=1024`, zero right clipping).
- `docs/qa/KAN-932/screenshots/05-drawer-kan1-mobile-390x844-light.png` - Mobile Light top of drawer (`scrollWidth=390`, zero right clipping).
- `docs/qa/KAN-932/screenshots/06-drawer-kan1-mobile-390x844-dark.png` - Mobile Dark top of drawer (`scrollWidth=390`, zero right clipping).
- `docs/qa/KAN-932/screenshots/07-drawer-kan1-tablet-1024x768-rail-dark.png` - Tablet Dark scrolled to Properties Rail (`overlaps: []`, `Cycle`: `Phase 0 - Foundation [active] (5/12)` 224px text in 391px select, `Target Environment` single line `121x16` `scrollW=121`, wrapped assignee chips and `+ Assignee`).
- `docs/qa/KAN-932/screenshots/08-drawer-kan1-mobile-390x844-rail-light.png` - Mobile Light scrolled to Properties Rail (`overlaps: []`, all 4 chips + `x` + 44px `+ Assignee` within `390px`, `Target Environment` wrapped `116x33` `scrollW=116`).
- `docs/qa/KAN-932/screenshots/09-drawer-kan1-mobile-390x844-rail-dark.png` - Mobile Dark scrolled to Properties Rail (same verified bounds and zero overlap).
- `docs/qa/KAN-932/screenshots/10-drawer-kan1-mobile-390x844-comment-light.png` - Mobile Light scrolled to Comment card (header wraps cleanly onto 2 lines, `# Edit Delete` actions stay within bounds).

## Out-of-Scope Pre-Existing Observations

- `CreatedByRow.tsx` (outside KAN-932 target file list) still prepends `@` to email-as-handle values (observed as `@adamoutler@gmail.com` inside `Advanced Properties` during DOM audit when `provenance.created_by.handle` is an email address).
- On Desktop `1440x900` inside the `320px` rail (`155px` select width), `Cycle` displays `Phase 0 - Found...` because `DatesCycleModulesRows.tsx` (outside target file list) appends ` [active] (5/12)` to the option text (`224px` total width). At Tablet `1024x768` (`391px` select width), the full `Phase 0 - Foundation [active] (5/12)` string fits unclipped.
