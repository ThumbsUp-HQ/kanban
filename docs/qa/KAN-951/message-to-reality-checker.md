# Verification Proof Packet - KAN-951

**Ticket:** KAN-951 ([DESIGN-AUDIT-27] Fix Docs Center Mermaid zoom/Alt overlay, doubled breadcrumb, and squeezed sidebar badges)
**Branch:** `feat/KAN-951`
**API Specialist Review:** `docs/qa/KAN-951/api-specialist-review.md` - `N/A - UI-Only Ticket`
**UI Specialist Review:** `docs/qa/KAN-951/ui-specialist-review.md` - `Verdict: APPROVED` (clean-room review by `ui-rev-951`, board #137)

## Turn-1 Primary Source Files

- `kanban/web/src/editor/media/MediaViewport.tsx:L343-L353,L408-L423,L537-L541` (file length: 541 lines) - Uses semantic `<figure>` wrapper with `aria-label`, moves `Alt:` text into `<figcaption className="sr-only media-alt-badge">` off the visual diagram canvas (preserving `data-testid="${testId}-alt-badge"` and zero `<svg>` elements inside `.media-viewport`), and marks footer controls as docked.
- `kanban/web/src/editor/media/MediaViewport.css:L10-L16,L36-L54,L122-L152,L189-L206` (file length: 312 lines) - Adds `margin: 0` on `.media-viewport`, `flex: 1 1 auto` on `.media-viewport__canvas` plus `min-height: 0` inside `.media-viewport--lightbox`, docks `.media-viewport__controls` statically (`position: static; flex-shrink: 0; border-top: 1px solid var(--border-subtle); background-color: var(--surface-well, var(--bg-surface-raised));`) across all viewport widths (removing the `@media (max-width: 640px)` override), and visually hides `.media-alt-badge` (`1px x 1px`, `clip-path: inset(50%)`, `pointer-events: none`) while retaining the three semantic token declarations checked by untouched `MarkdownEditor.test.tsx` Invariant 4.
- `kanban/web/src/features/docs-center/DocsCenterPage.tsx:L49-L55,L483-L506,L673-L682` (file length: 774 lines) - Preserves KAN-930 `<BrandMark />`, sets `fallbackChapter.subtrack = ''`, guards `chapter.subtrack` rendering when `subtrack.trim().toLowerCase() === track.trim().toLowerCase()` (fixing `Overview • Overview` to single `Overview`), and wraps search `matchedSection.title` and `snippet` with `renderWithBrandNoWrap` so `👍kanban` never splits across lines.
- `kanban/web/src/features/docs-center/DocsCenterPage.css:L388-L409` (file length: 843 lines) - Stacks `.kb-docs-nav-link` vertically (`flex-direction: column; align-items: flex-start;`) with `width: 100%` on `.kb-docs-nav-link-text` so `[Guide]` / `[Informational]` / `[Architectural]` badges sit cleanly below full-width chapter titles in both the `268px` desktop rail and mobile drawer.
- `kanban/web/src/editor/media/MediaViewport.test.tsx:L176-L245` (file length: 727 lines) - Asserts semantic `<figure>` + `<figcaption className="sr-only media-alt-badge">` full alt text, docked static footer CSS rules, lightbox `min-height: 0`, visually hidden `.media-alt-badge`, and zero inline `style` attributes on container/controls/caption.
- `kanban/web/src/features/docs-center/__tests__/DocsCenter.test.tsx:L2566-L2619` (file length: 2620 lines) - Tests deduplicated `Overview` breadcrumb on `/docs/home`, preserved distinct `subtrack` (`Quickstart`) on `/docs/getting-started`, `.kb-brand-nowrap` wrapping in search results, and vertical stacked `.kb-docs-nav-link` CSS rules.
- `docs/qa/KAN-951/unit-test-results.txt:L150-L184` (file length: 184 lines) - Raw Vitest + v8 coverage tail (`5/5` files, `130/130` tests passed; `MediaViewport.tsx` `100%` Stmts/Branch/Funcs/Lines; `DocsCenterPage.tsx` `99.4%` Stmts / `95%` Branch / `100%` Funcs / `100%` Lines; `vitest_exit=0`).
- `docs/qa/KAN-951/build-check.txt:L1-L33` (file length: 33 lines) - Raw `typecheck`, `eslint --max-warnings 0` (4 touched TS/TSX files), `vite build`, and `check_no_dashes --all` output (all `exit=0`).

## Verification Matrix

| Requirement / DoD Clause | Status | Evidence |
| :--- | :--- | :--- |
| `.media-viewport__controls` statically docked footer across all widths (`border-top: 1px solid var(--border-subtle)`, `--surface-well`) | VERIFIED | `MediaViewport.css:L122-L152`, Playwright `controlsPosition: "static"`, `controlsBelowCanvas: true`, `controlsBg: rgb(241,245,249)` / `rgb(15,18,24)` |
| `.media-alt-badge` removed from visual canvas into `<figcaption className="sr-only">` with zero `<svg>` inside `.media-viewport` | VERIFIED | `MediaViewport.tsx:L410-L418`, `MediaViewport.css:L189-L206`, `MediaViewport.test.tsx:L22-L42,L176-L245`, `MarkdownEditor.test.tsx` 4/4 passed, Playwright `altBadgeRect: {w:1,h:1}` |
| Doubled `Overview • Overview` breadcrumb fixed while distinct subtracks still render | VERIFIED | `DocsCenterPage.tsx:L52,L676-L680`, `DocsCenter.test.tsx:L2566-L2596`, Playwright `/docs/home` `metaTrack: "Overview"`, `metaSubtracks: 0`; `/docs/boards-views-and-swimlanes` `metaSubtracks: 1` |
| Left `268px` rail stacks `[Guide]` / `[Informational]` badge below full-width title; `<BrandMark />` preserved; `👍kanban` non-breaking | VERIFIED | `DocsCenterPage.css:L388-L409`, `DocsCenterPage.tsx:L395,L483-L506`, Playwright `stackedBadgesOk: true`, `width: 219px`, `maxTitleLines: 3`, `brandMarkPresent: true` |
| Zero inline `style={{}}` on modified controls/layout; `>=95%` coverage; clean typecheck/lint/build/dash check | VERIFIED | `unit-test-results.txt` (`MediaViewport.tsx` 100/100/100/100, `DocsCenterPage.tsx` 99.4/95/100/100), `build-check.txt` (all `exit=0`) |
| Multi-viewport Light & Dark screenshots inspected (`>= 4` PNGs) | VERIFIED | 6 PNGs visually inspected under `## Turn-2 Visual Proof Screenshots` (`errorsCount: 0`, `overflowX: false`) |

## Turn-2 Visual Proof Screenshots

- `docs/qa/KAN-951/screenshots/docs-home-desktop-light-1440x900.png`
- `docs/qa/KAN-951/screenshots/docs-home-desktop-dark-1440x900.png`
- `docs/qa/KAN-951/screenshots/docs-mermaid-desktop-light-1440x900.png`
- `docs/qa/KAN-951/screenshots/docs-mermaid-desktop-dark-1440x900.png`
- `docs/qa/KAN-951/screenshots/docs-mermaid-tablet-light-1024x768.png`
- `docs/qa/KAN-951/screenshots/docs-mermaid-tablet-dark-1024x768.png`

## Additional Proof Artifacts

- `docs/qa/KAN-951/git-diff.patch` (commit-scoped `git diff main..HEAD -- . ':!docs/qa'`)
- `docs/qa/KAN-951/visual-telemetry.json` (Playwright DOM geometry and contrast/layout checks)
- Note (out of scope, untouched): `.docs-mobile-diagram-tap-hint` (`"Tap to pan & zoom"` pill in top-right of Mermaid preview) lives in `MermaidBlockView.css` outside KAN-951's target file list and was intentionally not modified.
- Note (untouched test compatibility): `MarkdownEditor.test.tsx` Invariant 4 regex-checks three semantic token declarations inside `.media-alt-badge { ... }`; keeping those declarations on the visually clipped `1px x 1px` rule preserves full suite compatibility without modifying out-of-scope test files.
