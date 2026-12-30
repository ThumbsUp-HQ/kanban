# UI/UX Specialist Review: KAN-920

- **Reviewer:** ArchitectUX (read-only post-implementation review + 6-viewport screenshot audit)
- **Verdict:** **APPROVED**
- **Ticket:** KAN-920 (`[KB-BOARD-LIVE-SWEEP-02] Add Left-Border Color Wash Sweep, Ephemeral Micro-Activity Pill & Cross-Column Arrival on Live Board Updates`)
- **Screenshots (all 6 visually inspected at high resolution):**
  - `docs/qa/KAN-920/screenshots/01-board-live-sweep-light-desktop.png` (`1440x900` Light)
  - `docs/qa/KAN-920/screenshots/02-board-live-sweep-dark-desktop.png` (`1440x900` Dark)
  - `docs/qa/KAN-920/screenshots/03-board-live-sweep-light-tablet.png` (`1024x768` Light `@2x`)
  - `docs/qa/KAN-920/screenshots/04-board-live-sweep-dark-tablet.png` (`1024x768` Dark `@2x`)
  - `docs/qa/KAN-920/screenshots/05-board-live-sweep-light-mobile.png` (`390x844` Light `@3x`)
  - `docs/qa/KAN-920/screenshots/06-board-live-sweep-dark-mobile.png` (`390x844` Dark `@3x`)
- **Verdict:** **APPROVED**

## Scope Inspected

- `docs/qa/KAN-920/git-diff.patch` (full 2,648-line diff reviewed)
- `docs/qa/KAN-920/unit-test-results.txt`
- `docs/qa/KAN-920/build-check.txt`
- `docs/qa/KAN-920/message-to-reality-checker.md`
- All 6 screenshots listed above (`01`..`06`)
- Frontend source surfaces: `kanban/web/src/features/board/useBoardRealtimeActivity.ts`, `BoardCard.tsx`, `BoardView.tsx`, `BoardColumn.tsx`, `board.css`, `kanban/web/src/styles/theme.css`

## Verification Checklist

| Requirement | Status | Evidence |
| :--- | :---: | :--- |
| Option A 900ms GPU sweep (`.board-card-sweep-layer` + `kb-card-sweep-a`/`-b`) | PASS | `BoardCard.tsx` renders an `aria-hidden` `.board-card-sweep-layer` (`position: absolute; inset: 0; border-radius: inherit; overflow: hidden; pointer-events: none; z-index: 0;`) with `.board-card-top`/`.board-card-summary-link`/`.board-card-meta` at `z-index: 1`. `board.css` animates GPU-only `transform: translate3d` + `opacity` using alternating `kb-card-sweep-a`/`kb-card-sweep-b` (`900ms cubic-bezier(0.22, 1, 0.36, 1)`) keyed by `seq % 2` with zero forced reflow. |
| 2.5s solid-backed floating `.board-card-live-pill` (`0px` CLS, WCAG AA, `tabular-nums`) | PASS | `.board-card-live-pill` floats at `right: 10px; bottom: -4px; z-index: 2; pointer-events: none;` with `font-variant-numeric: tabular-nums`, `0px` card height delta, and solid `background-color: var(--surface-card)` behind `background-image: linear-gradient(var(--callout-*-bg), ...)` (or `--kb-live-pill-update-bg`). All 3 theme blocks (`:root`, `[data-theme="dark"]`, `@media (prefers-color-scheme: dark)`) define `--kb-live-pill-update-*` and `--kb-sweep-max-opacity` with strong WCAG AA/AAA contrast (`#1e293b` light, `#e2e8f0` dark, plus callout tokens). |
| 260ms `.board-card--arrived` settle gated against drag/touch/flip | PASS | `board.css` animates `translate3d(0, -6px, 0) scale(0.985)` -> resting (`260ms`). Double-gated in both `BoardCard.tsx` (`!isDragging && !isTouchLifted && !activeFlipDirection`) and CSS `:not(...)` selectors. |
| Dual `animationend` flip guard in `BoardCard.tsx` | PASS | Both the native `el.addEventListener('animationend', ...)` listener and React `onAnimationEnd` filter strictly by `animationName` (`kb-board-card-flip*`, `kb-card-arrive`, `kb-card-sweep*`) with `e.target === e.currentTarget` for card-level animations. Existing `BoardCard.test.tsx` events updated to pass real `animationName`. |
| Zero inline `[style]` attributes (`CSP style-src 'self'`) | PASS | Zero JSX `style={{...}}` and zero JS `el.style.*` calls added in KAN-920; tests assert `0` `[style]` attributes on `.board-card`, `.board-card-sweep-layer`, `.board-card-sweep-sheen`, and `.board-card-live-pill`. |
| `prefers-reduced-motion: reduce` static fallback | PASS | `board.css` disables keyframes/transitions/transforms, sets `.board-card-sweep-sheen { display: none; }`, preserves static `border-left-color: var(--kb-sweep-tint)` on non-active cards, and keeps `.board-card-live-pill` statically visible for the 2.5s TTL. |
| Single shared reaper timer & virtualization safety (`vi.getTimerCount() === 0`) | PASS | `useBoardRealtimeActivity.ts` hoists `entriesRef`, `consumedSweepSeqRef`, idempotent `completeSweepEntry`, `recentLocalMoveRef` (`1500ms`), bulk-storm suppression (`>8` cards / `250ms` + `resync_required`), and one shared `setTimeout` reaper cleared unconditionally on project change and unmount. Zero timers inside `BoardCard`. |
| Lock-and-trailing-replay coalescing & self-echo suppression | PASS | Verified exact `t=0/100/200/300/900ms` sequence preserving highest-severity tint (`gate_rejected > gate_pending > gate_approved > created > update`), coalesced labels (`+5 links`, `Gate vetoed - Moved to Todo`), hydration guard (`issues.length > 0`), and `markLocalMove` across drag-drop, `Alt+Arrow`, state button, touch reorder, and Hard WIP override. |
| Mobile `>= 44x44px` touch targets & zero horizontal overflow | PASS | Verified across `05` and `06` (`390x844`): `.board-card-touch-action-btn` and `.board-card-state-btn` remain unobstructed in `.board-card-top`, clear of `.board-card-live-pill`, with `scrollWidth <= innerWidth`. |

## Visual Screenshot Audit (`01`..`06`)

- **Desktop Light `1440x900` (`01-board-live-sweep-light-desktop.png`):** Clean feathered sweeps across `KAN-101` (slate wash + `Comment`), `KAN-102` (amber wash, trailing replay `seq=2` + `+5 links`), and `KAN-103` (emerald wash + `Gate passed` in `Done`). Crisp readability mid-sweep with solid pill backing and `0px` layout shift.
- **Desktop Dark `1440x900` (`02-board-live-sweep-dark-desktop.png`):** Balanced `--kb-sweep-max-opacity: 0.21` sheen in dark mode with zero washed-out text; solid `--surface-card` backing keeps `Comment`, `+5 links`, and `Gate passed` sharp and legible.
- **Tablet Light & Dark `1024x768` `@2x` (`03`, `04`):** Touch controls (`⇅` and state button) remain clean and crisp above card body; `KAN-101` and `KAN-102` sweeps and pills render unclipped with high contrast in both themes; `KAN-103` clips naturally at the horizontal lane scroll edge.
- **Mobile Light & Dark `390x844` `@3x` (`05`, `06`):** `Backlog` lane fills cleanly with zero horizontal page overflow; `KAN-101` shows smooth slate wash, generous `44x44px` `⇅` and `Backlog` touch targets, crisp `Medium` chip, and unobstructed `Comment` pill at bottom-right in both Light and Dark themes.

## Test & Static Check Evidence

- **Vitest + Coverage (`docs/qa/KAN-920/unit-test-results.txt`):** 7 test files, 103 passed, 0 failed; overall `99.63%` stmts, `95.11%` branch, `99.30%` funcs, `99.87%` lines (`BoardCard.tsx` 100% lines, `BoardColumn.tsx` 100% all, `BoardView.tsx` 100% lines, `useBoardRealtimeActivity.ts` 99.41% stmts / 94.91% branch / 99.7% lines).
- **Build & Security Gates (`docs/qa/KAN-920/build-check.txt`):** `typecheck=0`, `lint=0` (`--max-warnings 0`), `build=0`, `no_dashes=0`, `secret_scan=0`.

## Non-Blocking Notes

1. **Multi-chip narrow-card clearance:** On `01`..`06` each card carries one priority chip so the bottom-right floating `.board-card-live-pill` has generous clearance. If future cards wrap multiple meta chips onto a second line right along the bottom edge, consider adding slight bottom padding clearance or keeping the pill at `bottom: -6px` so chips never touch it.
2. **Last-card virtualizer bottom margin:** `.board-card-live-pill` extends `4px` below `.board-card` into the `12px` card gap; `.board-column-scroll-area` uses `paddingEnd: 4`, keeping adjacent cards clear while leaving tight clearance on the very last card when scrolled to the bottom.
3. **Dual listener idempotency (already safe):** React's `e.stopPropagation()` on `.board-card-sweep-sheen` runs after the native `animationend` listener on `.board-card`, so `onSweepComplete` can be invoked twice for one completion. `completeSweepEntry` guards `entry.locked && entry.active?.seq === seq`, keeping it safely idempotent.
4. **Mid-sweep virtualized remount:** `consumedSweepSeqRef` records consumed sequences when `completeSweepEntry` unlocks (not on initial paint), preventing replays after completion while letting a card scrolled away at `t=200ms` and back at `t=500ms` briefly finish its remaining window before the shared reaper unlocks at `t=900ms`.
5. **Pre-existing out-of-scope chrome:** Filter bar search placeholder truncates beside the desktop sidebar and the `Display` button wraps at `1024x768`, unrelated to KAN-920.

## Final Decision

All KAN-920 Option A visual, motion, CSP, contrast, reduced-motion, virtualization, timer-hygiene, and multi-viewport requirements pass with zero blocking defects.

APPROVED
