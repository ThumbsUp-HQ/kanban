# Message to Reality Checker - KAN-571

## Ticket
- `KAN-571`: `[KB-FLOATING-LOADING-PILL] Move "Loading additional issues..." from Top Flow Banner to Floating Bottom Status Pill (Eliminate Layout Shift)`

## Implemented Changes
1. **Non-Shifting Floating Status Pill Markup (`kanban/web/src/features/views/viewRegistry.tsx`, L1629-L1639):**
   - Preserved `data-testid="issues-staged-loading-indicator"`, `className="issues-staged-loading-indicator"`, `role="status"`, `aria-live="polite"`, and exact visible text `"Loading additional issues..."`.
   - Added decorative spinner `<span className="issues-staged-loading-spinner" aria-hidden="true" />` paired with `<span className="issues-staged-loading-text">Loading additional issues...</span>` with zero inline `style` attributes.
2. **Token-Only CSS, Pass-Through Pointer Events, Bulk-Bar Clearance & Reduced Motion (`kanban/web/src/features/views/filterBulk.css`):**
   - Styled `.issues-staged-loading-indicator` with `position: fixed`, `left: 50%`, `bottom: calc(20px + env(safe-area-inset-bottom, 0px))`, `transform: translateX(-50%)`, `z-index: 45` (above touch-lifted cards `30` and filter popovers `40`, below `.bulk-action-bar` `50` and modals `70+`), `pointer-events: none`, and verified tokens (`--space-2`, `--space-4`, `--space-8`, `--bg-surface-raised`, `--fg-primary`, `--border-strong`, `--radius-full`, `--shadow-lg`, `--font-sans`, `--text-sm`, `--font-medium`).
   - Styled `.issues-staged-loading-spinner` using `--radius-full`, `--border-subtle`, `--accent-primary` and `@keyframes kb-staged-loading-spin` (`750ms linear infinite`).
   - Added `.issues-workspace:has(.bulk-action-bar) .issues-staged-loading-indicator` clearance (`bottom: calc(84px + env(safe-area-inset-bottom, 0px))` on desktop, `bottom: calc(88px + env(safe-area-inset-bottom, 0px))` under `@media (max-width: 767px)` plus mobile `body:has(.realtime-status-chip)` clearance at `bottom: calc(84px + env(safe-area-inset-bottom, 0px))`).
   - Added `.issues-staged-loading-indicator` and `.issues-staged-loading-spinner` to `@media (prefers-reduced-motion: reduce)` (`animation: none !important; transition: none !important;`).
3. **Unit & Playwright E2E Verification (`viewRegistry.test.tsx`, `e2e/floating-loading-pill.spec.ts`):**
   - Expanded `KAN-309` / `KAN-571` unit tests in `kanban/web/src/features/views/viewRegistry.test.tsx` verifying `role="status"`, `aria-live="polite"`, `.issues-staged-loading-spinner[aria-hidden="true"]`, zero inline `[style]`, immediate Phase 1 rendering, coexistence with `.bulk-action-bar`, and removal upon Phase 2 completion.
   - Added Playwright spec `kanban/web/e2e/floating-loading-pill.spec.ts` verifying `0px` layout shift (`filterDisplayBarDeltaY === 0`, `firstBoardColumnDeltaY === 0`), `pointer-events: none` pass-through (`elementAtCenterIsPill === false` and clickable underlying board card), bulk-bar clearance (`4.24px` desktop gap, `9.35px` mobile gap, `0px` overlap), `prefers-reduced-motion: reduce` (`animationName === 'none'`), and `0px` horizontal overflow across `1440x900`, `768x1024`, and `390x844`.

## Verification Artifacts
- Unit & full coverage report (`303` files / `4747` tests passed; `98.81%` Stmts, `95.21%` Branch, `98.73%` Funcs, `99.24%` Lines; targeted `4` files / `85` tests passed; Playwright `1` passed): `docs/qa/KAN-571/unit-test-results.txt`
- Static & build verification (`check_no_dashes --all`, `typecheck`, `lint`, `build`): `docs/qa/KAN-571/build-check.txt`
- Playwright structured DOM/geometry evidence JSON: `docs/qa/KAN-571/test-results.json`
- 6 light/dark/bulk-bar/dismissed/tablet/mobile screenshots: `docs/qa/KAN-571/screenshots/`
- API specialist scope note: `docs/qa/KAN-571/api-specialist-review.md`
- 3-dot git diff and changed files manifest: `docs/qa/KAN-571/git-diff.patch`, `docs/qa/KAN-571/changed-files-manifest.txt`
