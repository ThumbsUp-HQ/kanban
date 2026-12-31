# KAN-953 Verification Proof Packet (Turn 1)

## Ticket
- **ID:** KAN-953 (`[DESIGN-AUDIT-29]`)
- **Branch:** `feat/KAN-953` (base `main` at `b6e3197ce`)
- **Scope:** UI-only changes to Cumulative Flow Diagram (`CfdAreaChart.tsx`, `FlowAnalyticsPage.css`, `FlowAnalyticsPage.test.tsx`).

## Turn-1 Primary Source Files
- `kanban/web/src/features/analytics/charts/CfdAreaChart.tsx` (`L13-L41`, `L50-L103`, `L125-L160`, `L214-L265`) - `computeYTicks`, `computeXTicks`, `startedStates` breakdown note, opaque `fillOpacity="1"` SVG `<path>` fills, and matching `.kb-cfd-dot-*` legend swatches.
- `kanban/web/src/features/analytics/FlowAnalyticsPage.css` (`L252-L304`) - `.kb-cfd-legend-dot`, `.kb-cfd-badge-{completed,started,unstarted,backlog}`, `.kb-cfd-dot-{completed,started,unstarted,backlog}`, and `.kb-cfd-wip-note`.
- `kanban/web/src/features/analytics/__tests__/FlowAnalyticsPage.test.tsx` (`L739-L922`) - Unit tests covering opaque fills/swatches, multi-month `maxTotal > 100` Y/X ticks, started-state breakdown note, and `maxTotal === 0` plus small/large/single-month/10-month tick edge cases.

## Requirements Satisfied
1. **Opaque fills matching legend swatches:** All 4 SVG `<path>` elements use `fillOpacity="1"` with `var(--state-{backlog,unstarted,started,completed}-fg)`. Legend dot swatches use `.kb-cfd-dot-{backlog,unstarted,started,completed}` bound to the exact same CSS variables so Light and Dark themes match identically with zero translucent blending. Existing `analyticsContrastAudit.test.tsx` contract assertions remain passing.
2. **Evenly spaced Y-axis ticks & intermediate/monthly X-axis ticks:**
   - `computeYTicks` produces 3-5 evenly spaced integer ticks for multi-month ranges with `maxTotal > 100` (e.g. `0, 100, 200, 300`).
   - `maxTotal === 0` renders a single `0` tick with zero duplicates and zero `NaN`.
   - `computeXTicks` renders monthly boundary ticks between start and end dates across multi-month windows (capped at 5 intermediate ticks), plus intermediate ticks for single-month windows with `n >= 10`.
3. **Started-state breakdown note:** When `states` contains multiple `started`-group entries, renders `data-testid="cfd-started-breakdown-note"` listing their names sorted by `sort_order` to clarify why `ACTIVE WIP COUNT` may exceed a single Board lane. Hidden when only one `started` state exists.

## Proof Artifacts (`docs/qa/KAN-953/`)
- `git-diff.patch` - Scoped diff across the 3 modified files.
- `primary-source-excerpts.md` - Concise line-referenced summary (<85 lines).
- `unit-test-results.txt` - Verbatim Vitest run (`27 passed`, `100%` Stmts, `96.7%` Branch, `100%` Funcs, `100%` Lines, `EXIT=0`).
- `build-check.txt` - Verbatim `typecheck`, `eslint` (changed files, `--max-warnings 0`), `build`, and `check_no_dashes.py --all` (`EXIT=0`).
- `api-specialist-review.md` - `N/A - UI-Only Ticket`.
- `screenshots/cfd-desktop-light.png` - `1440x900` Light theme, 108-day multi-month data, `maxTotal > 100`, 2 started states, zero offline/reconnecting banners (WS/SSE stubbed to OPEN).
- `screenshots/cfd-desktop-dark.png` - `1440x900` Dark theme, same fixture and clean runtime state.
- `screenshots/cfd-tablet-light.png` - `1024x768` Light theme tablet viewport, same fixture and clean runtime state.
- `changed-files-manifest.txt` - Refreshed by `kanban-ctl verify-qa-packets --ticket KAN-953 --refresh-manifests`.

## Environment Guardrail
- Local hermetic execution only. `k.hackedyour.info`, `192.168.1.101`, and `inferrence1` were never touched.
