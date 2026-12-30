# Verification Handoff - KAN-946

Ticket: **KAN-946** (`[DESIGN-AUDIT-22] Fix P0 Tablet 1024x768 List View 4-column split-pane crush (~40px title column)`)
Branch: `feat/KAN-946`
Specialist Reviews:
- API Specialist (`docs/qa/KAN-946/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-946/ui-specialist-review.md`): `Verdict: APPROVED` (independent clean-room `ui-rev-946` audit across diff, telemetry, and all 7 PNGs)

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/features/views/listTable.css` | `L864-L870`, `L918-L945` | Raises split-layout lock to `min-width: 1280px`; adds neutral `scrollbar-width: thin` and `var(--border-strong)` / `var(--surface-well)` scrollbar rules on `.kb-split-list-pane` and `.list-rail__scroll`. |
| `kanban/web/src/features/views/listTable.css` | `L1011-L1032`, `L1265-L1324`, `L1330-L1336` | Collapses `.kb-split-layout` to block and `.kb-split-list-pane` to `width: 100%` at `max-width: 1279px`; hides `.kb-split-resizer, .issue-rail-width-control` at `max-width: 1279px`; styles `.issue-rail-width-slider` with neutral `var(--surface-well)` track and `var(--border-strong)` thumb (zero `var(--accent-primary)`). |
| `kanban/web/src/features/drawer/IssueSurface.css` | `L342-L388` | Neutral scrollbar rules on `.surface__body`, `.surface__main`, `.surface__rail`; `@media (max-width: 1279px), (max-height: 540px)` full-width `.surface--split` overlay keeping KAN-932 `767px` rule intact. |
| `kanban/web/src/features/drawer/IssueSurface.css` | `L421-L473`, `L1113-L1164` | Raises `@container issue-surface` to `679px`, adds tablet `min-width: 360px` floor on `.split-main-col`, raises `.surface--split .surface__body` and `.split-body-grid` collapse breakpoints to `max-width: 1279px`, stacks `.split-right-column` full-width below body, adds neutral scrollbar tokens on `.surface__body--split`. |
| `kanban/web/src/features/drawer/IssueSurfaceSplitMasterDetail.test.tsx` | `L862-L891` | Contract test asserting `1279px` overlay/collapse, `679px` container collapse, `360px` tablet body floor, neutral scrollbars, and KAN-932 mobile rules preserved. |
| `kanban/web/src/features/views/viewRegistry.test.tsx` | `L3516-L3543` | Contract test asserting `1280px`/`1279px` lockstep breakpoints, `.list-rail__scroll` neutral scrollbars, and neutral `.issue-rail-width-slider` styling. |
| `docs/qa/KAN-946/unit-test-results.txt` | `L1-L3`, `L637-L646` | Raw Vitest output starting with `$ pnpm exec vitest run ...` and summary (`4 passed (4)`, `172 passed (172)`, `Duration 18.78s`; full 646-line log on disk). |
| `docs/qa/KAN-946/build-check.txt` | `L1-L36` | Full exit-0 output for `pnpm typecheck`, `pnpm lint` (`--max-warnings 0`), `pnpm build` (`1.53s`), and `scripts.check_no_dashes --all`. |

*(Turn-1 Primary Source Line Sum: `7 + 28 + 22 + 60 + 7 + 47 + 53 + 52 + 30 + 28 + 13 + 36 = 383` lines, strictly `<= 400` lines.)*

## Additional Proof Artifacts

- `docs/qa/KAN-946/git-diff.patch` (`L1-L401`): Commit-scoped diff covering exclusively the 4 target files (`246 insertions(+), 10 deletions(-)`), zero inline `style={{}}`, `viewRegistry.tsx` untouched.
- `docs/qa/KAN-946/screenshots/dom-metrics.json`: Automated bounding-box telemetry across all 7 captures plus worst-case `localStorage.kb.listSplitWidthPx = 620` stress check at `1024x768`.

## Turn-2 Visual Proof Screenshots

All 7 PNGs captured via headless Chromium against the built `kanban/web/dist` bundle with mocked APIs and silent-open WebSocket (`docOverflow: false`, `hasReconnecting: false` across every viewport):

- `docs/qa/KAN-946/screenshots/01-list-split-desktop-1440x900-light.png` - Desktop Light (`scrollWidth=1440`, `sidebarVisible: true`, `listW: 340`, `splitW: 765`, `mainColW: 484`, `rightColW: 280`, `rightColSideBySide: true`, neutral slider `accentColor: rgb(209, 213, 219)`).
- `docs/qa/KAN-946/screenshots/02-list-split-desktop-1440x900-dark.png` - Desktop Dark (`scrollWidth=1440`, same side-by-side layout, neutral slider `accentColor: rgb(63, 71, 86)`).
- `docs/qa/KAN-946/screenshots/03-list-split-tablet-1024x768-light.png` - Tablet Light (`scrollWidth=1024`, `sidebarVisible: false`, `resizerVisible: false`, `sliderCtrlVisible: false`, `splitPosition: fixed`, `splitW: 1024`, `mainColW: 1023`, `titleW: 991`, `rightColBelowMain: true`).
- `docs/qa/KAN-946/screenshots/04-list-split-tablet-1024x768-dark.png` - Tablet Dark (`scrollWidth=1024`, identical uncrushed `991px` title width and single-column stack).
- `docs/qa/KAN-946/screenshots/05-list-split-mobile-390x844-light.png` - Mobile Light (`scrollWidth=390`, `splitPosition: fixed`, `splitW: 390`, `mainColW: 389`, `titleW: 357`, `rightColBelowMain: true`).
- `docs/qa/KAN-946/screenshots/06-list-split-mobile-390x844-dark.png` - Mobile Dark (`scrollWidth=390`, identical zero-overflow containment).
- `docs/qa/KAN-946/screenshots/07-list-split-tablet-1024x768-rail-dark.png` - Tablet Dark scrolled to bottom showing the full-width stacked Metadata Rail (`Action Toolbar`, `PEOPLE`, `DATES`, `DEVELOPMENT`) cleanly below the Workpad with top divider border.
