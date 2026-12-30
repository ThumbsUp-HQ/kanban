## UI Specialist Review - KAN-946

Reviewed `docs/qa/KAN-946/git-diff.patch` (4 files: `IssueSurface.css`, `listTable.css`, `IssueSurfaceSplitMasterDetail.test.tsx`, `viewRegistry.test.tsx`), `docs/qa/KAN-946/screenshots/dom-metrics.json`, live CSS excerpts (`IssueSurface.css`, `listTable.css`), and all 7 Playwright screenshots in `docs/qa/KAN-946/screenshots/` (desktop 1440x900 light/dark, tablet 1024x768 light/dark + dark scrolled rail, mobile 390x844 light/dark). No files edited.

### Criteria Evaluation

1. **Lockstep `1279px` / `1280px` split-pane breakpoints (`listTable.css` & `IssueSurface.css`) - PASS:**
   - `listTable.css`: `@media (min-width: 1280px)` gates side-by-side split canvas layout (was `768px`); `@media (max-width: 1279px)` switches `.kb-split-layout` to `display: block; min-width: 0; overflow: hidden;` and `.kb-split-list-pane` to `width: 100%; max-width: 100%;` (was `767px`) and hides pill columns (was `1024px`); `@media (max-width: 1279px), (max-height: 540px)` hides `.kb-split-resizer` and `.issue-rail-width-control` (was `1023px`).
   - `IssueSurface.css`: `@media (max-width: 1279px), (max-height: 540px)` elevates `.surface--split` to a full-width reachable overlay (`position: fixed; top: var(--topbar-h, 52px); left: 0; right: 0; bottom: 0; width: 100vw; max-width: 100%; height: calc(100dvh - var(--topbar-h, 52px)); z-index: 100;` with safe-area/keyboard bottom padding). `@media (max-width: 1279px)` collapses `.surface--split .surface__body` and `.split-body-grid` to `minmax(0, 1fr)` (was `1024px` / `900px`) and stacks `.split-right-column` full-width with `border-left: none; border-top: 1px solid var(--border-subtle, #333842);`. Container query raised to `679px` to match, and `@media (min-width: 768px) and (max-width: 1279px)` sets `.surface--split .split-main-col { min-width: 360px; }`. Zero breakpoint gap across `768px-1279px`.

2. **Desktop `1440x900` light/dark master-detail layout - PASS:**
   - Visually verified in `01` (light) and `02` (dark) and confirmed via `dom-metrics.json`: `sidebarVisible: true`, `resizerVisible: true`, `sliderCtrlVisible: true`, `splitPosition: "static"`, `listW: 340`, `splitW: 765`, `mainColW: 484`, `titleW: 452`, `rightColW: 280`, `rightColBelowMain: false`, `rightColSideBySide: true`, `docOverflow: false` (`1440/1440`). Clean 4-column desktop balance with crisp typography and theme contrast.

3. **Tablet `1024x768` (incl. scrolled rail) & Mobile `390x844` readability - PASS:**
   - Tablet `03` (light), `04` (dark), `07` (dark scrolled rail): `splitPosition: "fixed"`, `sidebarVisible: false`, `resizerVisible: false`, `sliderCtrlVisible: false`, `splitW: 1024`, `mainColW: 1023` (well above `>= 360px`), `titleW: 991`, `rightColW: 1023`, `rightColBelowMain: true`, `rightColSideBySide: false`, `docOverflow: false` (`1024/1024`). `Back to list` is prominent and reachable. Scrolled rail (`07`) stacks `WORKPAD`, action controls, `PEOPLE`, `DATES`, and `DEVELOPMENT` cleanly below the body.
   - Mobile `05` (light), `06` (dark): `splitPosition: "fixed"`, `splitW: 390`, `mainColW: 389`, `titleW: 357`, `rightColW: 389`, `rightColBelowMain: true`, `rightColSideBySide: false`, `docOverflow: false` (`390/390`). Header wraps cleanly across 2 rows. Zero `~40px` crush or horizontal overflow on any viewport.

4. **Neutral scrollbar & width slider styling, zero inline `style={{}}` - PASS:**
   - `IssueSurface.css` (`.surface__body`, `.surface__main`, `.surface__rail`, `.surface__body--split`) and `listTable.css` (`.kb-split-list-pane`, `.list-rail__scroll`) use `scrollbar-width: thin`, `scrollbar-color: var(--border-strong) ...`, and 8px WebKit track/thumb tokens (`var(--surface-well)` / `var(--border-strong)`).
   - `.issue-rail-width-slider` uses `appearance: none; background: transparent; accent-color: var(--border-strong);` with 4px neutral track and 12px neutral circular thumb across WebKit and Gecko (`sliderAppearance: "none"`, `sliderAccent: "rgb(209, 213, 219)"` light / `"rgb(63, 71, 86)"` dark). Visually verified in `01` & `02`: subtle neutral slider above the list cards, zero bright thick blue bar.
   - Zero inline `style={{}}` added anywhere in the KAN-946 diff (diff touches only `.css` and `.test.tsx` files).

5. **Zero `"Reconnecting..."` toast & KAN-932 mobile containment preserved - PASS:**
   - `hasReconnecting: false` across all 7 captures in `dom-metrics.json`; zero toast visible in any screenshot.
   - KAN-932 `@media (max-width: 767px), (max-height: 540px)` rule block at `IssueSurface.css:307-341` is preserved verbatim and asserted by `IssueSurfaceSplitMasterDetail.test.tsx`.

### Non-Blocking Polish Notes
- `listTable.css:915-926` duplicates `scrollbar-width: thin` / `scrollbar-color` on `.kb-split-list-pane` (once in its own block, once in `.kb-split-list-pane, .list-rail__scroll`).
- Desktop captures `01`/`02` show a crisp thin vertical blue line on the left border of the split pane (pre-existing outside this diff).
- In `07-list-split-tablet-1024x768-rail-dark.png`, the `Subscribe` button sits slightly tight against the adjacent icon button in the stacked action row (pre-existing outside this diff).

Verdict: APPROVED
