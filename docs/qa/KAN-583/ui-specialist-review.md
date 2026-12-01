# UI Specialist Review - KAN-583

- **Ticket:** `KAN-583` (`[KB-MEDIA-PROXY-AND-TOUCH-CARD-FIX] Fix Unsigned /api/v1/media-proxy 422, MediaViewport Error Overlap & Chopped Touch "Quic mov" Button`)
- **Reviewer:** `ui-spec-3` (UI/UX, Accessibility & Visual Polish Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan583-374af551`
- **Branch / Commit:** `feat/KAN-583-media-proxy-touch-card` @ `defeaa613a53e7127fbfd0c7e2b17914248092d2`
- **Verdict:** **APPROVED**

---

## 1. CSS Design System, Tokens & CSP Compliance

- **`kanban/web/src/styles/tokens.css`:** Untouched in `git diff main..HEAD`. First `:root` block retains all 16 S6.1 declarations (`tokens.test.ts`: 4/4 passed; `cssTokensAudit.test.ts`: 8/8 passed).
- **`kanban/web/src/styles/base.css`:** Defines canonical `.visually-hidden, .sr-only` rules (`position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); clip-path: inset(50%); white-space: nowrap; border: 0;`) at lines 93-105.
- **Zero Inline JSX Styles:** Verified `style={{` is absent from `kanban/web/src/editor/media/MediaViewport.tsx` and `kanban/web/src/features/views/TouchReorderPopover.tsx` (`eslint . --max-warnings 0` exit 0, `tsc -b && vite build` exit 0).

## 2. `MediaViewport` & External Proxy UX (`MediaViewport.tsx` & `MediaViewport.css`)

- **Filename Derivation (`unwrapMediaProxyTarget` & `deriveSafeMediaFilename`):** Unwraps `/api/v1/media-proxy?u=<encoded>` targets, decodes and sanitizes basenames with extensions (e.g., `meatloaf-rookie-card.jpg`, `unavailable-card.jpg`), and falls back to `media.svg` only for `blob:`, `data:`, raw `<svg`/`<?xml`, `attachment://`, or extensionless URLs.
- **Error Fallback & Pointer-Capture Guard:**
  - When `hasError === true`, `.media-viewport__controls` and `MediaLightbox` are unmounted cleanly (zero toolbar overlap).
  - External proxied error links point to `unwrappedExternalUrl` (`resolved.originalUrl`) with `target="_blank" rel="noopener noreferrer"` and label `Open <filename>`.
  - `handlePointerDown` and `handleWheel` bail out when `hasError` is true or `targetEl?.closest('a, button')` matches, and `.media-viewport__canvas--error` restores `cursor: default` so links are clickable without pointer-capture hijack or lightbox activation.
- **Single-Row Floating Toolbar (`MediaViewport.css`):** `.media-viewport__controls` uses `width: max-content; max-width: calc(100% - 24px); flex-wrap: nowrap; overflow-x: auto;` above `640px`, keeping all controls including `⤢` on a single horizontal row (`controlsWidth: 262`, `controlsHeight: 38`, `maxButtonRowTopDiffPx: 2`).

## 3. Touch Board Card & `TouchReorderPopover` (`boardView.css`, `board.css`, `TouchReorderPopover.tsx`)

- **`.board-card-touch-action-btn` & `.board-card-state-btn`:** Both `kanban/web/src/features/views/boardView.css` (lines 16-60) and `kanban/web/src/features/board/board.css` (lines 528-579) style `.board-card-touch-action-btn` with `background: var(--bg-surface-raised)`, `border: 1px solid var(--border-subtle)`, `overflow: hidden`, `flex-shrink: 0`, and `44x44px` dimensions under `@media (max-width: 768px), (pointer: coarse), (any-pointer: coarse)`, matching `.board-card-state-btn` (`min-height: 44px; height: 44px`). Fine-pointer desktop viewports hide `.board-card-touch-action-btn` via `@media (hover: hover) and (pointer: fine)`.
- **`TouchReorderPopover.tsx`:** Portaled to `document.body` via `createPortal` so `.board-card` 3D flip transforms never clip or trap the fixed overlay.

## 4. Visual & Telemetry Verification (`docs/qa/KAN-583/`)

Inspected all 8 live zero-mock Playwright screenshots (`docs/qa/KAN-583/screenshots/`) and `docs/qa/KAN-583/contract-sample.json`:
- **Telemetry:** `"page_errors_count": 0`, `"csp_violations_count": 0`, `"unexpected_console_errors_count": 0`, `"unexpected_http_errors_count": 0`, `"unexpected_422_count": 0`.
- **`01-desktop-external-media-proxy-light.png` & `02-desktop-external-media-proxy-dark.png`:** External `.jpg` renders cleanly through `/api/v1/media-proxy?u=...` (`naturalWidth: 640`, `naturalHeight: 420`, `downloadAttr: "meatloaf-rookie-card.jpg"`), single-row floating toolbar centered at bottom, crisp contrast in both Light and Dark themes.
- **`03-desktop-media-viewport-error-fallback-dark.png` & `04-mobile-media-viewport-error-fallback-light.png`:** `hasError` state hides zoom controls (`controlsPresent: false`, `lightboxPresent: false`), displays centered error status and `Open unavailable-card.jpg` link with zero overlap, and opens externally without triggering lightbox (`postClickLightboxCount: 0`).
- **`05-mobile-touch-board-card-light.png`, `06-mobile-touch-board-card-dark.png`, `07-tablet-touch-board-card-light.png`, `08-tablet-touch-board-card-dark-popover.png`:** `44x44px` `.board-card-touch-action-btn` (`⇅`) sits flush beside `44px` `.board-card-state-btn` on `390x844` and `1024x768` (`hasTouch: true`), zero chopped `"Quic mov"` text (`srSpanWidth: 1`, `srSpanHeight: 1`), `aria-label="Quick move KAN-1"` intact, and `TouchReorderPopover` renders centered and unclipped (`431x444px`).
- **Automated Tests (`docs/qa/KAN-583/unit-test-results.txt`):** `tokens.test.ts` (4/4), `cssTokensAudit.test.ts` (8/8), `MediaViewport.test.tsx` (21/21, 100% statements/branches/functions/lines), `BoardCardQuickMove.test.tsx` (14/14, `TouchReorderPopover.tsx` 97.87% statements / 97.56% branches).
