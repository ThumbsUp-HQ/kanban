# UI Specialist Review - KAN-951

Reviewer: `ui-rev-951` (clean-room read-only UI Specialist)
Source: Swarm board #137 (ASCII dashes normalized for `check_no_dashes` gate)

Reviewed `docs/qa/KAN-951/git-diff.patch`, `MediaViewport.{tsx,css}`, `DocsCenterPage.{tsx,css}`, `visual-telemetry.json`, and all 6 screenshots in `docs/qa/KAN-951/screenshots/` (desktop 1440x900 light/dark on `/docs/home` and `/docs/boards-views-and-swimlanes`, tablet 1024x768 light/dark on `/docs/boards-views-and-swimlanes`).

## Criteria Evaluation

1. **Docked footer zoom toolbar (`MediaViewport.css`) - PASS:**
   - `.media-viewport__controls` is `position: static; transform: none; flex-shrink: 0; border-top: 1px solid var(--border-subtle); background-color: var(--surface-well, var(--bg-surface-raised));` with the `@media (max-width: 640px)` override removed and `.media-viewport--lightbox .media-viewport__canvas { min-height: 0; }` added.
   - Visually verified across all 4 Mermaid captures (`1440x900` and `1024x768`, light `rgb(241, 245, 249)` and dark `rgb(15, 18, 24)`): toolbar sits cleanly below the diagram canvas with crisp top border and **zero overlap** with any diagram node or connector.

2. **Sr-only `<figcaption>` alt badge & zero `<svg>` inside `.media-viewport` - PASS:**
   - Floating top-left `Alt:` badge is replaced with `<figcaption className="sr-only media-alt-badge">` containing full untruncated `Alt: {alt}` (`1x1` rect in telemetry, `clip-path: inset(50%); pointer-events: none;`), wrapped in semantic `<figure aria-label={alt.trim() || undefined}>`.
   - Zero floating `Alt:` badge appears on any screenshot. Zero `<svg>` elements exist inside `MediaViewport.tsx` (diagram renders as `<img>`, controls use `EmojiHint` Unicode glyph and text/symbol buttons).

3. **Breadcrumb deduplication - PASS:**
   - Visually verified on `/docs/home` (light & dark): `[Informational] • Overview • All Roles & Stakeholders • Chapter 1 of 32` - single `Overview` breadcrumb.
   - `DocsCenterPage.tsx` clears default fallback `subtrack: ''` and guards subtrack rendering with `subtrack.trim().toLowerCase() !== track.trim().toLowerCase()`.
   - Distinct subtrack on `/docs/boards-views-and-swimlanes` confirmed via `visual-telemetry.json` (`metaTrack: "Boards, Sprints & Docs"`, `metaSubtracks: 1`) and unit test (Mermaid screenshots are scrolled to `5 Built-In Project Views`, so the meta bar is above the fold there).

4. **268px rail full-width titles with stacked badges - PASS:**
   - `.kb-docs-sidebar` is `268px`; `.kb-docs-nav-link` uses `flex-direction: column; align-items: flex-start;` and `.kb-docs-nav-link-text` uses `width: 100%;`.
   - Verified across all 6 screenshots (light/dark, desktop/tablet): titles use full `219px` inner width (1-3 lines, clean wrapping) with `[Guide]` / `[Informational]` badges stacked neatly below (`stackedBadgesOk: true`).

5. **Preserved `<BrandMark />` & unbroken `👍kanban` spans - PASS:**
   - `<BrandMark />` renders crisp and intact in the top bar across all 6 captures.
   - `renderWithBrandNoWrap` wraps `👍kanban` in headings, left rail, main table, right TOC (e.g. `Why Teams Switch to` / `👍kanban` stays intact on desktop), and now search result title, `matchedSection`, and snippet.

6. **Zero inline `style={{}}` & zero horizontal overflow - PASS:**
   - `grep` confirms zero JSX `style=` attributes in `MediaViewport.tsx` and `DocsCenterPage.tsx`; telemetry shows `controlsInlineStyle: false` and `overflowX: false` (`scrollWidth === innerWidth`) across all 6 captures (`1440/1440`, `1024/1024`).

## Non-Blocking Polish Notes
- `.media-alt-badge` in `MediaViewport.css` retains harmless dead declarations (`background-color`, `border`, `color`) despite being visually clipped to `1x1` (kept intentionally for untouched `MarkdownEditor.test.tsx` Invariant 4).
- `.media-viewport` has `min-height: 180px` while `.media-viewport__canvas` has `min-height: 200px` (minor mismatch, safely handled by flex + lightbox `min-height: 0`).
- In the Linux headless font, the `⬇` download glyph renders slightly smaller/thinner than adjacent `-`/`+`/`⤢` footer controls (still clear and accessible).

Verdict: APPROVED
