# Verification Packet for Reality Checker - KAN-581

Ticket: `KAN-581` (`[KB-BOARD-CARD-REVERSE-FLIP-AND-MARGIN] Reverse-Flip & Close Ticket Detail on Active Board Card Click + Add Top Hover Headroom Margin`)
Branch: `feat/KAN-581-card-reverse-flip`

## Implemented Changes

1. **Reverse-Flip & Close Ticket Detail on Active Card Click:**
   - Widened `onOpenPeek` to `(issueKey: string | null) => void` across `BoardCard`, `BoardColumn`, `BoardView`, `SwimlaneBoardGrid`, `useIssueKeyboardMap`, `IssuesWorkspaceRoute` (`kanban/web/src/features/views/viewRegistry.tsx`), and `ProjectIssuesRoute` (`kanban/web/src/app/routes.tsx`).
   - Updated `ProjectIssuesRoute.handleOpenPeek` and `IssuesWorkspaceRoute.handleOpenPeek` so `onOpenPeek(null)` navigates to `toPeekPath(location, null)` with `{ state: { suppressAutoPeek: true } }`, closing `IssueSurface` cleanly and clearing `boardActiveKey`.
   - Replaced `isFlipping: boolean` in `BoardCard.tsx` with `flipDirection: 'forward' | 'reverse' | null` (`data-flip-direction="forward" | "reverse"`, `aria-expanded={isActive ? 'true' : 'false'}`).
   - Inactive card click / unmodified link click / `Enter` or `Space` plays `.board-card--flipping-forward` (`kb-board-card-flip-y`) and opens `?peek=<issue.key>`.
   - Active card (`isActive === true`) click / unmodified link click / `Enter` or `Space` plays `.board-card--flipping-reverse` (`@keyframes kb-board-card-flip-y-reverse`: `0deg -> -90deg -> 90deg -> 0deg`) and calls `onOpenPeek(null)` while keeping focus on the card.
   - Preserved `Ctrl/Cmd/Shift/Middle-click` new-tab navigation, `.board-card-state-btn` / gate pill isolation, `SwimlaneBoardGrid` parity, and `@media (prefers-reduced-motion: reduce)` instant toggle.

2. **Top & Inline Hover Headroom (`BoardColumn.tsx` + `board.css`):**
   - Configured `paddingStart: 4` and `paddingEnd: 4` on `useVirtualizer` in `BoardColumn.tsx`.
   - Added `padding-top: 2px; padding-bottom: var(--space-1, 4px); margin-inline: calc(-1 * var(--space-1, 4px)); padding-inline: var(--space-1, 4px); scroll-padding-top: 6px;` to `.board-column-scroll-area` (keeping `flex: 1 1 0%; overflow-y: auto; overflow-x: hidden` intact) and tuned `.board-column-header` `margin-bottom: var(--space-2, 8px)`.
   - Zero JSX `style={{...}}` attributes added and `tokens.css` untouched.

## Evidence & Verification Artifacts

- `docs/qa/KAN-581/unit-test-results.txt` - 9 test files, 216 passed tests (`>=95%` Stmts/Funcs/Lines across touched files, `BoardColumn.tsx` 100%, `BoardCard.tsx` 98.68% lines, `SwimlaneBoardGrid.tsx` 96.84% lines, `useIssueKeyboardMap.ts` 99.34% lines, `viewRegistry.tsx` 97.29% lines).
- `docs/qa/KAN-581/build-or-typecheck.txt` - `npm --prefix kanban/web run build` (`tsc -b && vite build`, 780 modules, exit 0) and `python3 scripts/check_no_dashes.py --all` (exit 0).
- `kanban/web/e2e/board-card-reverse-flip-margin.spec.ts` - Playwright E2E spec (3/3 passed) verifying `cardBox.y >= scrollAreaBox.y + 2` on topmost card `:hover` and `.board-card--active:hover` in Light & Dark `1440x900`, `board-card--flipping-reverse` + drawer close + focus preservation on active card click, Card A -> Card B switch, and Mobile `390x844` with `0px` horizontal overflow.
- `docs/qa/KAN-581/screenshots/` - 5 Playwright screenshots (`board-card-hover-headroom-light-1440x900.png`, `board-card-active-hover-light-1440x900.png`, `board-card-reverse-flip-closed-1440x900.png`, `board-card-active-hover-dark-1440x900.png`, `board-card-mobile-390x844.png`).
- Screenshot: /home/adamoutler/.gemini/antigravity-cli/brain/38283204-322e-4449-b182-6ca18f281134/board-card-active-hover-light-1440x900.png
- Screenshot: /home/adamoutler/.gemini/antigravity-cli/brain/38283204-322e-4449-b182-6ca18f281134/board-card-active-hover-dark-1440x900.png
- `docs/qa/KAN-581/git-diff.patch`
