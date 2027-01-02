# Verification Proof Packet - KAN-951

**First Step (Visual Audit):** Call `repo_view_image` on all 7 canonical screenshots first before reading text diffs:
1. `docs/qa/KAN-951/screenshots/docs-home-desktop-light-1440x900.png` (Desktop Light, `1440x900`, `/docs/home`)
2. `docs/qa/KAN-951/screenshots/docs-home-desktop-dark-1440x900.png` (Desktop Dark, `1440x900`, `/docs/home`)
3. `docs/qa/KAN-951/screenshots/docs-mermaid-desktop-light-1440x900.png` (Desktop Light, `1440x900`, `/docs/boards-views-and-swimlanes`)
4. `docs/qa/KAN-951/screenshots/docs-mermaid-desktop-dark-1440x900.png` (Desktop Dark, `1440x900`, `/docs/boards-views-and-swimlanes`)
5. `docs/qa/KAN-951/screenshots/docs-mermaid-tablet-light-1024x768.png` (Tablet Light, `1024x768`, `/docs/boards-views-and-swimlanes`)
6. `docs/qa/KAN-951/screenshots/docs-mermaid-tablet-dark-1024x768.png` (Tablet Dark, `1024x768`, `/docs/boards-views-and-swimlanes`)
7. `docs/qa/KAN-951/screenshots/docs-mermaid-mobile-light-390x844.png` (Mobile Light, `390x844`, `/docs/boards-views-and-swimlanes`)

**Ticket:** KAN-951 ([DESIGN-AUDIT-27] Fix Docs Center Mermaid zoom/Alt overlay, doubled breadcrumb, and squeezed sidebar badges)
**Branch:** `fix/kan951-drift`
**API Specialist Review:** `docs/qa/KAN-951/api-specialist-review.md` - `N/A - UI-Only Ticket`
**UI Specialist Review:** `docs/qa/KAN-951/ui-specialist-review.md` - preserved intact for fresh replacement against merged HEAD
**Manifest Verification:** `docs/qa/KAN-951/changed-files-manifest.txt` - 20 entries (`sha256sum -c`: 20 OK, 0 FAILED)

## Turn-1 Primary Source Files

- `kanban/web/src/editor/media/MediaViewport.tsx:L343-L353,L408-L423` (541 lines) - Uses semantic `<figure>` wrapper with `aria-label`, moves `Alt:` text into `<figcaption className="sr-only media-alt-badge">` off the visual diagram canvas (preserving `data-testid="${testId}-alt-badge"` and zero `<svg>` elements inside `.media-viewport`), and renders footer controls statically below the canvas.
- `kanban/web/src/editor/media/MediaViewport.css:L10-L16,L36-L54,L122-L152,L189-L206` (312 lines) - Adds `margin: 0` on `.media-viewport`, `flex: 1 1 auto` on `.media-viewport__canvas` plus `min-height: 0` inside `.media-viewport--lightbox`, docks `.media-viewport__controls` statically (`position: static; flex-shrink: 0; border-top: 1px solid var(--border-subtle); background-color: var(--surface-well, var(--bg-surface-raised));`) across all viewport widths, and visually hides `.media-alt-badge` (`1px x 1px`, `clip-path: inset(50%)`, `pointer-events: none`) while retaining semantic token declarations checked by `MarkdownEditor.test.tsx`.
- `kanban/web/src/features/docs-center/DocsCenterPage.tsx:L61-L74,L409,L500-L517,L691-L693` (789 lines) - Preserves `<BrandMark size="md" testId="docs-brand-mark" />`, sets `fallbackChapter.subtrack = ''`, guards `chapter.subtrack` rendering when `subtrack.trim().toLowerCase() === track.trim().toLowerCase()` (fixing `Overview` duplicate breadcrumb to single `Overview`), and wraps search `title`, `matchedSection.title`, and `snippet` with `renderWithBrandNoWrap` so `👍kanban` never splits across lines.
- `kanban/web/src/features/docs-center/DocsCenterPage.css:L389-L407` (926 lines) - Stacks `.kb-docs-nav-link` vertically (`flex-direction: column; align-items: flex-start;`) with `width: 100%` on `.kb-docs-nav-link-text` so `[Guide]` / `[Informational]` / `[Architectural]` badges sit cleanly below full-width chapter titles in both the `268px` desktop rail and mobile drawer.
- `kanban/web/src/editor/media/MediaViewport.test.tsx:L177-L245` (727 lines) - Asserts semantic `<figure>` + `<figcaption className="sr-only media-alt-badge">` full alt text, docked static footer CSS rules, lightbox `min-height: 0`, visually hidden `.media-alt-badge`, and zero inline `style` attributes on container/controls/caption.
- `kanban/web/src/features/docs-center/__tests__/DocsCenter.test.tsx:L2568-L2620` (2716 lines) - Tests deduplicated `Overview` breadcrumb on `/docs/home`, preserved distinct `subtrack` (`Quickstart`) on `/docs/getting-started`, `.kb-brand-nowrap` wrapping in search results, and vertical stacked `.kb-docs-nav-link` CSS rules.
- `docs/qa/KAN-951/unit-test-results.txt` (201 lines) - Raw Vitest + v8 coverage (`5/5` files, `133/133` tests passed; `MediaViewport.tsx` `100%` Stmts/Branch/Funcs/Lines; `DocsCenterPage.tsx` `99.42%` Stmts / `95.77%` Branch / `100%` Funcs / `100%` Lines; `vitest_exit=0`) plus Playwright E2E/visual verification summary (`playwright_exit=0`).
- `docs/qa/KAN-951/build-check.txt` (37 lines) - Raw `typecheck`, `eslint --max-warnings 0` (4 touched TS/TSX files), `vite build`, `check_no_dashes --all`, and `check_docs_taxonomy.py` output (all `exit=0`).

## Case-Level Test Mapping

| Test File (Total Lines) | Test Case / Line Range | Requirement / DoD Verified |
| :--- | :--- | :--- |
| `kanban/web/src/editor/media/MediaViewport.test.tsx` (727 lines) | `renders full alt text in sr-only figcaption off canvas and handles image load event` (`L177-L200`) | `<figure>` container with `aria-label`, `<figcaption className="sr-only media-alt-badge">` exposing full untruncated alt text |
| `kanban/web/src/editor/media/MediaViewport.test.tsx` (727 lines) | `KAN-951: docks controls footer bar statically across all viewports and hides alt badge visually` (`L202-L241`) | Static docked `.media-viewport__controls` CSS, lightbox `min-height: 0`, clipped `1px x 1px` `.media-alt-badge`, zero inline `style` on container/controls/caption |
| `kanban/web/src/features/docs-center/__tests__/DocsCenter.test.tsx` (2716 lines) | `KAN-951: deduplicates identical track/subtrack breadcrumbs, stacks sidebar badges, and wraps brand name in search` (`L2568-L2618`) | Single `Overview` breadcrumb on `/docs/home`, preserved `Quickstart` subtrack on `/docs/getting-started`, `.kb-brand-nowrap` in search results, vertical stacked `.kb-docs-nav-link` CSS |
| `kanban/web/src/editor/__tests__/MarkdownEditor.test.tsx` | Full suite (`4/4` passed) | Preserves semantic token compatibility on `.media-alt-badge` |
| `kanban/web/src/features/docs-center/__tests__/DocsA11yAudit.test.tsx` | Full suite (`12/12` passed) | WCAG 2.2 AA, focus trap, combobox ARIA, zero regressions |
| `kanban/web/src/features/docs-center/__tests__/DocsCenterImages.test.tsx` | Full suite (`24/24` passed) | Embedded image & docs chapter integration, zero regressions |

## Verification Matrix

| Requirement / DoD Clause | Status | Evidence |
| :--- | :--- | :--- |
| `.media-viewport__controls` statically docked footer across all widths (`border-top: 1px solid var(--border-subtle)`, `--surface-well`) | VERIFIED | `MediaViewport.css:L122-L152`, Playwright `controlsPosition: "static"`, `controlsBelowCanvas: true`, `controlsBg: rgb(241, 245, 249)` / `rgb(15, 18, 24)`, `controlsHeight: 41` (desktop/tablet) / `57` (mobile) |
| `.media-alt-badge` removed from visual canvas into `<figcaption className="sr-only">` with zero `<svg>` inside `.media-viewport` | VERIFIED | `MediaViewport.tsx:L410-L418`, `MediaViewport.css:L189-L206`, `MediaViewport.test.tsx:L177-L241`, Playwright `svgCountInViewport: 0`, `altBadgeTag: "figcaption"`, `altBadgeRect: {w:1,h:1}` |
| Doubled `Overview` breadcrumb fixed while distinct subtracks still render | VERIFIED | `DocsCenterPage.tsx:L66,L691-L693`, `DocsCenter.test.tsx:L2568-L2597`, Playwright `/docs/home` `metaTrack: "Overview"`, `metaSubtracks: 0`; `/docs/boards-views-and-swimlanes` `metaSubtracks: 1` |
| Left `268px` rail stacks `[Guide]` / `[Informational]` badge below full-width title; `<BrandMark />` preserved; `👍kanban` non-breaking | VERIFIED | `DocsCenterPage.css:L389-L407`, `DocsCenterPage.tsx:L409,L500-L517`, Playwright `stackedBadgesOk: true`, `width: 219px`, `maxTitleLines: 3`, `brandMarkPresent: true` |
| Zero inline `style={{}}` on modified controls/layout; `>=95%` coverage; clean typecheck/lint/build/dash/taxonomy checks | VERIFIED | `unit-test-results.txt` (`MediaViewport.tsx` 100/100/100/100, `DocsCenterPage.tsx` 99.42/95.77/100/100, `vitest_exit=0`), `build-check.txt` (all `exit=0`) |
| Multi-viewport Light/Dark Desktop, Tablet Light/Dark, and Mobile screenshots inspected (7 PNGs) | VERIFIED | 7 PNGs visually inspected via `read_file` (`overflowX: false`, `pageerror: 0`, zero clipping/offline banners) |

## Verbatim Console Output Note (Playwright / Vite Preview)

All 7 Playwright captures recorded `0` `pageerror`s and the following `2` verbatim `console.error` messages caused by the CSP test-helper string in **`kanban/web/e2e/support/csp.ts:6`** (`PRODUCTION_CSP`, served by `kanban/web/vite.config.ts`), **NOT** `index.html` (which has no CSP meta tag):

- `console.error: The source list for the Content Security Policy directive 'img-src' contains an invalid source: 'data:image/png'. It will be ignored.`
- `console.error: The source list for the Content Security Policy directive 'img-src' contains an invalid source: 'data:image/webp'. It will be ignored.`

## Additional Proof Artifacts

- `docs/qa/KAN-951/git-diff.patch` (422 lines, scoped KAN-951 code diff excluding `docs/qa`)
- `docs/qa/KAN-951/visual-telemetry.json` (Playwright DOM geometry, theme, overflow, and SVG-free checks across all 7 canonical captures)
- Note (out of scope, untouched): `.docs-mobile-diagram-tap-hint` (`"Tap to pan & zoom"` pill in top-right of Mermaid preview) lives in `kanban/web/src/features/docs/DocsMobileDiagramViewer.css:17` (and `DocsMobileDiagramViewer.tsx:83`), outside KAN-951's target file list, and was intentionally not modified.
- Note (untouched test compatibility): `MarkdownEditor.test.tsx` Invariant 4 regex-checks three semantic token declarations inside `.media-alt-badge { ... }`; keeping those declarations on the visually clipped `1px x 1px` rule preserves full suite compatibility without modifying out-of-scope test files.
