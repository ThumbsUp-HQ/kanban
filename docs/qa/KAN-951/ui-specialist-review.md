# UI/UX Specialist Review - KAN-951

Verdict: APPROVED
- **Ticket:** `KAN-951` (`[DESIGN-AUDIT-27] Fix Docs Center Mermaid zoom/Alt overlay, doubled breadcrumb, and squeezed sidebar badges`)
Reviewed Code Commit: b81763362 (Note: the immediately following chore(qa) commit modifies ONLY docs/qa/* proof files and zero production/test files; verified via git diff --stat b81763362..HEAD -- ':!docs/qa/' being empty.)

## 1. Primary Source & CSS Audit

1. **`kanban/web/src/editor/media/MediaViewport.tsx` (541 lines, `L343-L353`, `L408-L423`):**
   - Renders `.media-viewport` as a semantic `<figure aria-label={alt.trim() || undefined}>` instead of a generic `<div>`.
   - Moves the alt description out of the visual diagram canvas into `<figcaption className="sr-only media-alt-badge" data-testid="${testId}-alt-badge">Alt: {alt}</figcaption>`, exposing the full untruncated alt string to assistive technologies while keeping the canvas visually unobstructed.
   - Maintains the S5.4 invariant of zero `<svg>` elements inside `.media-viewport` (`svgCountInViewport: 0` across all Mermaid Playwright captures) and zero inline `style={{}}` JSX attributes (CSSOM `imgRef.current.style.transform` only, CSP `style-src 'self'` compliant).

2. **`kanban/web/src/editor/media/MediaViewport.css` (312 lines, `L1-L99`, `L124-L150`, `L190-L206`):**
   - Resets figure margin (`margin: 0`), keeps `.media-viewport__canvas` at `flex: 1 1 auto`, and sets `.media-viewport--lightbox .media-viewport__canvas { min-height: 0; }` so `100vh` lightbox portals never push the footer controls off-screen.
   - Docks `.media-viewport__controls` statically (`position: static; transform: none; width: 100%; flex-shrink: 0; padding: 6px 10px; background-color: var(--surface-well, var(--bg-surface-raised)); border-top: 1px solid var(--border-subtle); border-radius: 0; box-shadow: none;`) across all viewport widths.
   - Contains **0** `@media` blocks (verified programmatically in `docs/qa/KAN-951/primary-source-excerpts.md`), confirming no breakpoint overrides `position: static`.
   - Visually clips `.media-alt-badge` (`width: 1px; height: 1px; overflow: hidden; clip: rect(0, 0, 0, 0); clip-path: inset(50%); white-space: nowrap; pointer-events: none;`) while retaining the three semantic token declarations checked by `MarkdownEditor.test.tsx`.

3. **`kanban/web/src/features/docs-center/DocsCenterPage.tsx` (789 lines, `L61-L74`, `L409`, `L500-L517`, `L691-L693`):**
   - Clears `fallbackChapter.subtrack = ''` and guards `.kb-docs-meta-subtrack` rendering with `chapter.subtrack && chapter.subtrack.trim().toLowerCase() !== chapter.track.trim().toLowerCase()`, eliminating the doubled `Overview` breadcrumb on `/docs/home` while keeping distinct subtracks (such as `Quickstart` under `Getting Started & Switching` and `Boards, Sprints & Docs`) visible.
   - Preserves `<BrandMark size="md" testId="docs-brand-mark" />` and wraps search `title`, `matchedSection.title`, and `snippet` with `renderWithBrandNoWrap` so `👍kanban` stays unbroken inside `.kb-brand-nowrap` (`kanban/web/src/features/docs-center/DocMarkdownViewer.css:12-15`, `white-space: nowrap; display: inline;`).

4. **`kanban/web/src/features/docs-center/DocsCenterPage.css` (926 lines, `L389-L407`):**
   - Stacks `.kb-docs-nav-link` vertically (`flex-direction: column; align-items: flex-start; padding: 0.5rem 0.625rem; gap: 0.25rem;`) with `.kb-docs-nav-link-text { width: 100%; min-width: 0; overflow-wrap: break-word; white-space: normal; }`.
   - Applies uniformly to both the `268px` desktop sidebar and mobile chapters drawer, giving titles full rail width (`219px` inner text box) and placing `[Informational]`, `[Guide]`, and `[Architectural]` badges cleanly below each title.

5. **Out-of-Scope Note:**
   - `.docs-mobile-diagram-tap-hint` (`"Tap to pan & zoom"` pill in top-right of Mermaid preview) lives in `kanban/web/src/features/docs/DocsMobileDiagramViewer.css:17` and `DocsMobileDiagramViewer.tsx:83`, outside KAN-951's target file list, and was intentionally not modified.

## 2. Automated Verification

- **Literal Spec Test Path:** `kanban/web/src/features/docs-center/DocsCenter.test.tsx` now contains direct `KAN-951` verification cases (equal/distinct breadcrumb dedup, `.kb-brand-nowrap` search wrapping + CSS check, stacked sidebar nav badge CSS check, `MediaViewport` `<figure>` + `sr-only` `<figcaption>` + zero inline styles + zero `@media` blocks) in addition to re-exporting `./__tests__/DocsCenter.test`.
- **Unit & Coverage (`docs/qa/KAN-951/unit-test-results.txt`):** `MediaViewport.tsx` (`100%` Stmts / `100%` Branch / `100%` Funcs / `100%` Lines) and `DocsCenterPage.tsx` (`99.42%` Stmts / `95.77%` Branch / `100%` Funcs / `100%` Lines), exceeding the `>=95%` threshold with `vitest_exit=0`.
- **Static & Build Gates (`docs/qa/KAN-951/build-check.txt`):** `make check` (`7/7`), `pnpm typecheck`, scoped `eslint --max-warnings 0`, and `pnpm build` all exited `0`.

## 3. Multi-Viewport Visual Inspection (7 Canonical PNGs)

All 7 PNGs in `docs/qa/KAN-951/screenshots/` were visually inspected via `read_file` alongside `docs/qa/KAN-951/visual-telemetry.json`:

1. `docs-home-desktop-light-1440x900.png` & `docs-home-desktop-dark-1440x900.png` (`/docs/home`, `1440x900` Light/Dark): single `Overview` breadcrumb (`metaSubtracks: 0`), full-width `219px` nav titles with stacked badges (`stackedBadgesOk: true`), unbroken `👍kanban` brand mark, `overflowX: false`, zero offline/reconnecting banners.
2. `docs-mermaid-desktop-light-1440x900.png` & `docs-mermaid-desktop-dark-1440x900.png` (`/docs/boards-views-and-swimlanes`, `1440x900` Light/Dark): clean Mermaid canvas with zero `Alt:` badge overlay, statically docked `41px` footer toolbar (`border-top: 1px`, `controlsPosition: "static"`, `controlsBg: rgb(241, 245, 249)` / `rgb(15, 18, 24)`), `svgCountInViewport: 0`, distinct `metaSubtracks: 1`, `overflowX: false`.
3. `docs-mermaid-tablet-light-1024x768.png` & `docs-mermaid-tablet-dark-1024x768.png` (`/docs/boards-views-and-swimlanes`, `1024x768` Light/Dark): right TOC collapses cleanly, left `268px` rail keeps stacked badges below full-width titles, Mermaid canvas and `41px` docked footer toolbar remain legible with zero overflow (`scrollWidth: 1024`).
4. `docs-mermaid-mobile-light-390x844.png` (`/docs/boards-views-and-swimlanes`, `390x844` Mobile Light): zero horizontal overflow (`scrollWidth: 390`), `57px` statically docked footer toolbar cleanly below canvas, `svgCountInViewport: 0`, readable contrast.

Console note: all 7 Playwright captures had `0` `pageerror`s and `2` verbatim CSP `console.error` parser notices caused by the test-helper string in `kanban/web/e2e/support/csp.ts:6` (`PRODUCTION_CSP`, served by `vite.config.ts`), not `index.html`.

## 4. Final Determination

All accessibility, S5.4 security, coverage (`>=95%`), and multi-viewport Light/Dark visual invariants are verified.
Verdict: APPROVED
