# Primary Source Excerpts - KAN-953

## `kanban/web/src/features/analytics/charts/CfdAreaChart.tsx`
- Y-axis tick computation (`computeYTicks`, lines 13-41):
  - `safeMax === 0` returns `{ ticks: [0], scaleMax: 1 }` (single `0`, zero NaN).
  - `safeMax === 1` returns `{ ticks: [0, 1], scaleMax: 1 }`; `safeMax === 2` returns `{ ticks: [0, 1, 2], scaleMax: 2 }`.
  - Larger ranges pick a nice step (`1, 2, 2.5, 5, 10 * 10^k`) yielding 3-5 evenly spaced integer ticks.
- X-axis tick computation (`computeXTicks`, lines 50-103):
  - Preserves start (`anchor: 'start'`) and end (`anchor: 'end'`) dates.
  - Detects `YYYY-MM` monthly boundaries across multi-month windows (`minGap = ceil((n - 1) * 0.12)`).
  - Caps intermediate monthly ticks at 5 using stride sampling; single-month windows with `n >= 10` get intermediate ticks.
- Started-state breakdown note (lines 229-233):
  - Renders `data-testid="cfd-started-breakdown-note"` when `startedStates.length > 1`, listing state names sorted by `sort_order`.
- Opaque fills and matching legend swatches (lines 214-227, 259-262):
  - All 4 `<path>` layers use `fillOpacity="1"` with `var(--state-{backlog,unstarted,started,completed}-fg)`.
  - Legend dots use `.kb-cfd-dot-{backlog,unstarted,started,completed}` referencing the exact same tokens.

## `kanban/web/src/features/analytics/FlowAnalyticsPage.css`
- Added `.kb-cfd-legend-dot`, `.kb-cfd-badge-{completed,started,unstarted,backlog}`, `.kb-cfd-dot-{completed,started,unstarted,backlog}`, and `.kb-cfd-wip-note` (lines 252-304).
- All swatches resolve directly to `--state-{completed,started,unstarted,backlog}-fg` tokens so Light and Dark themes match the SVG paths identically.

## `kanban/web/src/features/analytics/__tests__/FlowAnalyticsPage.test.tsx`
- Added 3 unit tests covering opaque fills/legend swatches, multi-month `maxTotal > 100` Y/X ticks + started-state breakdown note, and `maxTotal === 0` + small/large/single-month/10-month tick edge cases.
