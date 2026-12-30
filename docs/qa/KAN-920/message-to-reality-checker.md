# Verification Proof Packet: KAN-920

**Call `repo_read_file` / `repo_view_image` in parallel on the compact primary source and test slices below to verify KAN-920.**

## Turn-1 Primary Source Files

| File | Range | Behavior Verified |
| :--- | :--- | :--- |
| `kanban/web/src/features/board/useBoardRealtimeActivity.ts` | `L500-L618` | Hoisted `entriesRef`, `consumedSweepSeqRef`, idempotent `completeSweepEntry`, and single shared `setTimeout` reaper with unconditional unmount `clearTimeout` |
| `kanban/web/src/features/board/useBoardRealtimeActivity.ts` | `L655-L760` | Bulk storm guard (`>8` cards / `250ms` + `resync_required`), self-echo suppression (`1500ms`), and lock-and-trailing-replay coalescing (`pendingNote`) |
| `kanban/web/src/features/board/BoardCard.tsx` | `L318-L338`, `L432-L515` | Dual `animationend` flip guard (`kb-board-card-flip*` / `kb-card-arrive` / `kb-card-sweep*`), `.board-card-sweep-layer` (`z-index: 0`), zero `[style]` attrs |
| `kanban/web/src/features/board/board.css` | `L907-L1103` | Option A 900ms GPU sweep (`kb-card-sweep-a`/`-b`), 260ms arrival settle (`kb-card-arrive`), solid `--surface-card` pill backing, `prefers-reduced-motion` static fallback |
| `kanban/web/src/features/board/__tests__/useBoardRealtimeActivity.test.tsx` | `L53-L130` | Lock-and-trailing-replay exact sequence (`t=0/100/200/300/900ms`), highest-severity tint coalescing, idempotent unlock, and unmount cleanup |
| `kanban/web/src/features/board/BoardView.test.tsx` | `L1193-L1265` | Live color wash sweep, micro-pill, and cross-column arrival without replaying after virtualized scroll |
| `kanban/web/src/features/board/BoardCard.test.tsx` | `L679-L755` | Zero inline `[style]` attributes and dual `animationend` `animationName` routing (`kb-board-card-flip*`, `kb-card-arrive`, `kb-card-sweep*`) |
| `kanban/web/src/styles/tokens.css` | `L78-L95` | Non-color `--kb-sweep-tint`, `--kb-sweep-max-opacity` (`0.15` light / `0.21` dark), and `--kb-live-pill-shadow` tokens (`:root:not([hidden])` + `[data-theme="dark"]:not([hidden])`) |
| `docs/qa/KAN-920/unit-test-results.txt` | `L1-L39` | Full raw Vitest + coverage output (`7/7` suites, `103/103` passing, cov `99.63%` stmts, `95.11%` branch, `EXIT=0`) |
| `docs/qa/KAN-920/build-check.txt` | `L1-L53` | Full raw `typecheck`, `lint`, `build`, `no_dashes`, `secret_scan` (`EXIT=0`) + `ls -1` file list |

### Additional Modified and Test Files

<details>
<summary>Complete manifest of modified/added KAN-920 source, test, and QA files</summary>

- `kanban/web/src/features/board/BoardView.tsx`
- `kanban/web/src/features/board/BoardColumn.tsx`
- `kanban/web/src/styles/theme.css`
- `kanban/web/src/styles/tokens.css`
- `docs/qa/KAN-920/git-diff.patch`
- `docs/qa/KAN-920/api-specialist-review.md`
- `docs/qa/KAN-920/screenshots/01-board-live-sweep-light-desktop.png`
- `docs/qa/KAN-920/screenshots/02-board-live-sweep-dark-desktop.png`
- `docs/qa/KAN-920/screenshots/03-board-live-sweep-light-tablet.png`
- `docs/qa/KAN-920/screenshots/04-board-live-sweep-dark-tablet.png`
- `docs/qa/KAN-920/screenshots/05-board-live-sweep-light-mobile.png`
- `docs/qa/KAN-920/screenshots/06-board-live-sweep-dark-mobile.png`

</details>

## Visual & Multi-Viewport Playwright Evidence (`docs/qa/KAN-920/screenshots/`)

Inspect all 6 Playwright captures via `repo_view_image`:
- `docs/qa/KAN-920/screenshots/01-board-live-sweep-light-desktop.png`
- `docs/qa/KAN-920/screenshots/02-board-live-sweep-dark-desktop.png`
- `docs/qa/KAN-920/screenshots/03-board-live-sweep-light-tablet.png`
- `docs/qa/KAN-920/screenshots/04-board-live-sweep-dark-tablet.png`
- `docs/qa/KAN-920/screenshots/05-board-live-sweep-light-mobile.png`
- `docs/qa/KAN-920/screenshots/06-board-live-sweep-dark-mobile.png`

- **Desktop `1440x900` Light & Dark (`01`, `02`):** Shows `KAN-101` (`Comment` pill + slate color wash sweep), `KAN-102` (`+5 links` coalesced trailing replay `seq=2`, `sweepPhase='b'`), and `KAN-103` (`Gate passed` + emerald wash + cross-column arrival settle in `Done`), `0px` CLS, `0` `[style]` attrs, `scrollWidth <= innerWidth`.
- **Tablet `1024x768` Light & Dark (`03`, `04`):** Touch-enabled viewport (`2x` DPR) verifying unoccluded sweep layers and crisp contrast across `Backlog` and `In Progress` cards (`0px` CLS, `0` `[style]` attrs).
- **Mobile `390x844` Light & Dark (`05`, `06`):** Touch-enabled viewport (`3x` DPR) verifying `>= 44x44px` `.board-card-touch-action-btn` and `.board-card-state-btn` tap targets remain clear of `.board-card-live-pill`, `0px` CLS, `0` `[style]` attrs, and `scrollWidth <= innerWidth`.
- **Reduced Motion (`prefers-reduced-motion: reduce`):** Verified in Light & Dark that `.board-card-sweep-sheen` is hidden (`display: none`), animations are `none`, static `border-left-color` tint (`rgb(4, 120, 87)` light / `rgb(52, 211, 153)` dark) and static `.board-card-live-pill` remain visible for the 2.5s TTL, and `.board-card--active` stays distinguishable.

## Specialist Reviews & QA Artifacts

- `docs/qa/KAN-920/api-specialist-review.md` (`N/A - Non-API Frontend Board Animation Ticket`)
- `docs/qa/KAN-920/ui-specialist-review.md` (native ux-architect APPROVED review + 6-viewport visual audit)
- `docs/qa/KAN-920/git-diff.patch`
- `docs/qa/KAN-920/unit-test-results.txt`
- `docs/qa/KAN-920/build-check.txt`
