# Verification Proof Packet - KAN-558 (`[KB-LIST-SPLIT-SLIDER]`)

## Summary of Changes
Implemented a user-resizable split-pane divider, synchronized rail header width slider, fluid card/summary expansion, and `localStorage` persistence for the 3-pane issues list/detail workspace on branch `feat/kan-558`:

1. **Bounds & Persistence Helper (`kanban/web/src/features/list/splitWidth.ts`):**
   - Defined `LIST_SPLIT_STORAGE_KEY = 'kb.listSplitWidthPx'`, `LIST_SPLIT_MIN_PX = 260`, `LIST_SPLIT_DEFAULT_PX = 340`, `DETAIL_PANE_MIN_PX = 420`, and `SPLIT_RESIZER_WIDTH_PX = 8`.
   - Implemented `computeSplitWidthBounds(containerWidthPx, viewportWidthPx)` enforcing `maxPx = Math.max(260, Math.min(Math.floor(viewportWidthPx * 0.65), Math.floor(containerWidthPx - 428)))` so `minPx <= maxPx` even on narrow tablet viewports.
   - Implemented safe `try/catch` `readStoredSplitWidth()` and `writeStoredSplitWidth()` rejecting corrupt, zero, negative, or non-finite values with `340px` fallback.
2. **Split-Pane Resizer & Synchronized Header Slider (`kanban/web/src/features/views/viewRegistry.tsx`, `kanban/web/src/features/list/ListView.tsx`, `kanban/web/src/features/list/ListRow.tsx`):**
   - Registered `--kb-list-split-w: 340px;` in `kanban/web/src/styles/tokens.css`.
   - Added `ResizeObserver` + window resize tracking in `IssuesWorkspaceRoute` (`kanban/web/src/features/views/viewRegistry.tsx`), updating `--kb-list-split-w` via `useLayoutEffect` and pointer move without overwriting the user's stored preferred width during transient window shrinks.
   - Added `<div role="separator" aria-orientation="vertical" data-testid="split-list-resizer" ...>` with pointer-capture drag, `ArrowLeft`/`ArrowRight` (`+/-24px`, `+/-64px` with `Shift`), `Home`/`End`, and double-click reset to `340px`.
   - Added synchronized `<input type="range" data-testid="issue-rail-width-slider" ...>` inside `.issue-rail-header` in `ListView.tsx` and `title={issue.summary}` tooltips on `.issue-card-summary` (`ListView.tsx`) and `.list-row-summary` (`ListRow.tsx`).
   - Zero inline JSX `style={{...}}` attributes and zero new npm dependencies.
3. **Fluid Card & Summary Expansion CSS (`kanban/web/src/features/views/listTable.css`):**
   - Configured `.kb-split-list-pane` width via `var(--kb-list-split-w, 340px)` with `min-width: 260px` and `max-width: min(65vw, calc(100% - 428px))`, and full-width expansion when `[data-split-open="false"]`.
   - Added `width: 100%; max-width: none; min-width: 0;` across `.list-view`, `.list-table`, `.issue-card-list`, `.list-rows`, `.issue-list-card`, `.issue-card-line-2` (`display: grid; grid-template-columns: minmax(0, 1fr)`), `.issue-card-summary`, `.list-row`, `.list-row-left`, and `.list-row-summary`.
   - Hid `.kb-split-resizer` and `.issue-rail-width-control` under `@media (max-width: 1023px), (max-height: 540px)`.

## Automated Verification & Coverage
- **Vitest Coverage (`docs/qa/KAN-558/unit-test-results.txt`):**
  - 4 test files, 98 tests passed (`splitWidth.test.ts` 6, `ListRow.test.tsx` 7, `ListView.test.tsx` 20, `viewRegistry.test.tsx` 65).
  - V8 Coverage across `splitWidth.ts`, `ListView.tsx`, and `ListRow.tsx`: **99.3% Statements, 95.84% Branches, 100% Functions, 99.63% Lines** (all >= 95%).
  - Note on `src/styles/__tests__/cssTokensAudit.test.ts`: 6/7 tests pass and zero undefined CSS variables exist in `tokens.css` or `listTable.css`; the single failing assertion is pre-existing on `main` (`2b43478a`) for `--kb-color-primary-light` in `features/settings/AgentOnboardingPromptCard.css` and `features/settings/McpAccessStudio.css`.
- **Build & Static Checks (`docs/qa/KAN-558/build-check.txt`):**
  - `uv run python -m scripts.check_no_dashes --all` exited `0`
  - `pnpm --dir kanban/web typecheck` exited `0`
  - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`) exited `0`
  - `pnpm --dir kanban/web build` (`tsc -b && vite build`) exited `0`
- **Playwright Chromium Screenshots (`docs/qa/KAN-558/screenshots/`):**
  - `desktop-default-340-light-1440x900.png` (pane 340px, card 328px, summary 300px, detail 780px, resizer + slider visible)
  - `desktop-widened-620-light-1440x900.png` (real pointer drag: pane 620px, card 608px, summary 580px, detail 500px, resizer + slider visible)
  - `desktop-widened-620-dark-1440x900.png` (dark theme at 620px)
  - `tablet-landscape-1024x768.png` (pane 340px, detail 620px, resizer + slider visible)
  - `tablet-portrait-768x1024.png` (pane 284px, detail 428px, resizer + slider hidden)
  - `mobile-390x844.png` (pane 366px, resizer + slider hidden)
