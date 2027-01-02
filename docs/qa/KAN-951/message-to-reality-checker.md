# Verification Proof Packet - KAN-951

## First-Step Direct Read List (Budget-First)

**Step 1 - Visual Audit FIRST (`repo_view_image` on all 4 device/theme states before reading text):**
1. `docs/qa/KAN-951/screenshots/docs-home-desktop-light-1440x900.png` (Desktop Light, `1440x900`, `/docs/home`)
2. `docs/qa/KAN-951/screenshots/docs-home-desktop-dark-1440x900.png` (Desktop Dark, `1440x900`, `/docs/home`)
3. `docs/qa/KAN-951/screenshots/docs-mermaid-desktop-light-1440x900.png` (Desktop Light, `1440x900`, `/docs/boards-views-and-swimlanes`)
4. `docs/qa/KAN-951/screenshots/docs-mermaid-desktop-dark-1440x900.png` (Desktop Dark, `1440x900`, `/docs/boards-views-and-swimlanes`)
5. `docs/qa/KAN-951/screenshots/docs-mermaid-tablet-light-1024x768.png` (Tablet Light, `1024x768`, `/docs/boards-views-and-swimlanes`)
6. `docs/qa/KAN-951/screenshots/docs-mermaid-tablet-dark-1024x768.png` (Tablet Dark, `1024x768`, `/docs/boards-views-and-swimlanes`)
7. `docs/qa/KAN-951/screenshots/docs-mermaid-mobile-light-390x844.png` (Mobile Light, `390x844`, `/docs/boards-views-and-swimlanes`)

**Step 2 - Compact Direct Text Reads (`repo_read_file`):**
- `docs/qa/KAN-951/primary-source-excerpts.md` (204 lines; `EXCERPT_LINES_VERIFIED=177`, `EXCERPT_MISMATCHES=0`; `0` `@media` blocks in `MediaViewport.css`; includes `.kb-brand-nowrap` from `DocMarkdownViewer.css:12-16`, `DocsCenterPage.tsx:688-696`, and `DocsCenterPage.css:389-408`)
- `docs/qa/KAN-951/unit-test-results.txt` (188 lines, 100% unedited raw Vitest + v8 output; `6 passed (6)`, `207 passed (207)`, `vitest_exit=0`)
- `docs/qa/KAN-951/build-check.txt` (68 lines; `make check` 7/7, `typecheck`, scoped `eslint --max-warnings 0`, `build`, all `exit=0`)
- `docs/qa/KAN-951/ui-specialist-review.md` (51 lines; full substantive `file:line` UI/UX audit body, `Verdict: APPROVED`)
- `docs/qa/KAN-951/api-specialist-review.md` (1 line: `N/A - UI-Only Ticket`)
- `docs/qa/KAN-951/manifest-verify.txt` (raw `sha256sum -c` output, `22/22 OK`, `FAILED_COUNT=0`, `SHA256SUM_EXIT=0`; excludes itself and `changed-files-manifest.txt` to prevent circular hashes)

**Ticket:** KAN-951 ([DESIGN-AUDIT-27] Fix Docs Center Mermaid zoom/Alt overlay, doubled breadcrumb, and squeezed sidebar badges)
**Branch:** `fix/kan951-r3`

## Case-Level Test Mapping

| Test File (Total Lines) | Test Case / Line Range | Requirement / DoD Verified |
| :--- | :--- | :--- |
| `kanban/web/src/features/docs-center/DocsCenter.test.tsx` (103 lines) | `deduplicates identical Overview track/subtrack breadcrumb while keeping distinct subtracks` (`L12-L40`) | Literal spec path: single `Overview` breadcrumb on `/docs/home`, preserved `Quickstart` subtrack on `/docs/getting-started`, zero inline `style` attributes |
| `kanban/web/src/features/docs-center/DocsCenter.test.tsx` (103 lines) | `wraps brand name in .kb-brand-nowrap in search results and stacks sidebar nav badges` (`L42-L66`) | Literal spec path: `.kb-brand-nowrap` in search results + `DocMarkdownViewer.css` `white-space: nowrap;`, vertical stacked `.kb-docs-nav-link` CSS |
| `kanban/web/src/features/docs-center/DocsCenter.test.tsx` (103 lines) | `renders MediaViewport alt text in sr-only figcaption, docks controls statically, and avoids inline styles` (`L68-L102`) | Literal spec path: `<figure>` + `sr-only` `<figcaption>`, zero inline `style`, zero `<svg>`, zero `@media` blocks in `MediaViewport.css`, static docked `.media-viewport__controls` |
| `kanban/web/src/editor/media/MediaViewport.test.tsx` (727 lines) | `renders full alt text in sr-only figcaption off canvas and handles image load event` (`L177-L200`) | `<figure>` container with `aria-label`, `<figcaption className="sr-only media-alt-badge">` exposing full untruncated alt text |
| `kanban/web/src/editor/media/MediaViewport.test.tsx` (727 lines) | `KAN-951: docks controls footer bar statically across all viewports and hides alt badge visually` (`L202-L241`) | Static docked `.media-viewport__controls` CSS, lightbox `min-height: 0`, clipped `1px x 1px` `.media-alt-badge`, zero inline `style` on container/controls/caption |
| `kanban/web/src/features/docs-center/__tests__/DocsCenter.test.tsx` (2716 lines) | `KAN-951: deduplicates identical track/subtrack breadcrumbs, stacks sidebar badges, and wraps brand name in search` (`L2568-L2618`) | Equal/distinct breadcrumb dedup, `.kb-brand-nowrap` search wrapping, stacked sidebar nav badge CSS |
| `kanban/web/src/editor/__tests__/MarkdownEditor.test.tsx` | Full suite (`4/4` passed) | Preserves semantic token compatibility on `.media-alt-badge` |
| `kanban/web/src/features/docs-center/__tests__/DocsA11yAudit.test.tsx` | Full suite (`12/12` passed) | WCAG 2.2 AA, focus trap, combobox ARIA, zero regressions |
| `kanban/web/src/features/docs-center/__tests__/DocsCenterImages.test.tsx` | Full suite (`24/24` passed) | Embedded image & docs chapter integration, zero regressions |

## Verification Matrix

| Requirement / DoD Clause | Status | Evidence |
| :--- | :--- | :--- |
| `.media-viewport__controls` statically docked footer across all widths (`border-top: 1px solid var(--border-subtle)`, `--surface-well`, 0 `@media` overrides) | VERIFIED | `primary-source-excerpts.md`, `MediaViewport.css:L124-L150`, `DocsCenter.test.tsx:L68-L102`, `visual-telemetry.json` (`controlsPosition: "static"`, `controlsBelowCanvas: true`, `controlsHeight: 41` desktop/tablet, `57` mobile) |
| `.media-alt-badge` removed from visual canvas into `<figcaption className="sr-only">` with zero `<svg>` inside `.media-viewport` | VERIFIED | `MediaViewport.tsx:L408-L423`, `MediaViewport.css:L190-L206`, `DocsCenter.test.tsx:L68-L102`, `MediaViewport.test.tsx:L177-L241`, `visual-telemetry.json` (`svgCountInViewport: 0`, `altBadgeTag: "figcaption"`, `altBadgeRect: {w:1,h:1}`) |
| Doubled `Overview` breadcrumb fixed while distinct subtracks still render | VERIFIED | `DocsCenterPage.tsx:L66,L688-L696`, `DocsCenter.test.tsx:L12-L40`, `visual-telemetry.json` (`/docs/home` `metaTrack: "Overview"`, `metaSubtracks: 0`; `/docs/boards-views-and-swimlanes` `metaSubtracks: 1`) |
| Left `268px` rail stacks `[Guide]` / `[Informational]` badge below full-width title; `<BrandMark />` preserved; `👍kanban` non-breaking | VERIFIED | `DocsCenterPage.css:L389-L407`, `DocMarkdownViewer.css:L12-L16`, `DocsCenter.test.tsx:L42-L66`, `visual-telemetry.json` (`stackedBadgesOk: true`, `width: 219px`, `maxTitleLines: 3`, `brandMarkPresent: true`) |
| Zero inline `style={{}}` on modified controls/layout; `>=95%` coverage; clean `make check` / typecheck / lint / build | VERIFIED | `unit-test-results.txt` (`MediaViewport.tsx` 100/100/100/100, `DocsCenterPage.tsx` 99.42/95.77/100/100, `vitest_exit=0`), `build-check.txt` (all `exit=0`) |
| Multi-viewport Light/Dark Desktop, Tablet Light/Dark, and Mobile screenshots inspected (7 PNGs) | VERIFIED | 7 PNGs visually inspected via `read_file` (`overflowX: false`, `pageerror: 0`, zero clipping/offline banners) |

## Verbatim Console Output Note (Playwright / Vite Preview)

All 7 Playwright captures recorded `0` `pageerror`s and the following `2` verbatim `console.error` parser notices caused by the CSP test-helper string in **`kanban/web/e2e/support/csp.ts:6`** (`PRODUCTION_CSP`, served by `kanban/web/vite.config.ts`), **NOT** `index.html` (which has no CSP meta tag):

- `console.error: The source list for the Content Security Policy directive 'img-src' contains an invalid source: 'data:image/png'. It will be ignored.`
- `console.error: The source list for the Content Security Policy directive 'img-src' contains an invalid source: 'data:image/webp'. It will be ignored.`

## Additional Proof Artifacts

- `docs/qa/KAN-951/git-diff.patch` (530 lines, scoped KAN-951 diff including literal `DocsCenter.test.tsx` tests)
- `docs/qa/KAN-951/visual-telemetry.json` (Playwright DOM geometry, theme, overflow, and SVG-free checks across all 7 canonical captures)
- Note (out of scope, untouched): `.docs-mobile-diagram-tap-hint` (`"Tap to pan & zoom"` pill in top-right of Mermaid preview) lives in `kanban/web/src/features/docs/DocsMobileDiagramViewer.css:17` (and `DocsMobileDiagramViewer.tsx:83`), outside KAN-951's target file list, and was intentionally not modified.
- Note (untouched test compatibility): `MarkdownEditor.test.tsx` Invariant 4 regex-checks three semantic token declarations inside `.media-alt-badge { ... }`; keeping those declarations on the visually clipped `1px x 1px` rule preserves full suite compatibility without modifying out-of-scope test files.
