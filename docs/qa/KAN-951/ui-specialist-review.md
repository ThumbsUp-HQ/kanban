# UI Specialist Review - KAN-951

Verdict: APPROVED
- **Ticket:** `KAN-951` (`[DESIGN-AUDIT-27] Fix Docs Center Mermaid zoom/Alt overlay, doubled breadcrumb, and squeezed sidebar badges`)
- **Reviewer:** `ux-architect` (Native Custom Subagent - UI Specialist Gate)
- **Commit Audited:** `a99479ce56fbf96e1f8af1a7b6da5bdd03292cd6` (`feat/KAN-951`)

## 1. Scope & File Audit

1. **`kanban/web/src/editor/media/MediaViewport.tsx` (541 lines, `L343-L353`, `L408-L423`, `L537-L541`):**
   - Upgrades the `.media-viewport` container to a semantic `<figure aria-label={alt.trim() || undefined}>` and converts `.media-alt-badge` from a visual floating `24`-char truncated overlay `<div>` into an off-canvas `<figcaption className="sr-only media-alt-badge" data-testid="${testId}-alt-badge">Alt: {alt}</figcaption>` exposing the complete untruncated alt description to assistive technologies.
   - Preserves the S5.4 security invariant of zero `<svg>` elements inside `.media-viewport` DOM (`<img src={resolved.url}>` + text/emoji button glyphs only) and zero inline `style={{}}` JSX attributes (only `imgRef.current.style.transform` is set via CSSOM in `useEffect` for CSP `style-src 'self'` compliance).

2. **`kanban/web/src/editor/media/MediaViewport.css` (312 lines, `L10-L16`, `L36-L54`, `L122-L152`, `L189-L206`):**
   - Resets default figure margin (`margin: 0` on `.media-viewport`), sets `flex: 1 1 auto` on `.media-viewport__canvas`, and adds `.media-viewport--lightbox .media-viewport__canvas { min-height: 0; }` so `100vh` lightbox portals never push the docked footer off-screen.
   - Converts `.media-viewport__controls` from an absolute bottom-center floating pill (`position: absolute; bottom: 12px; left: 50%; transform: translateX(-50%)`) into a full-width statically docked footer bar (`position: static; transform: none; width: 100%; flex-shrink: 0; padding: 6px 10px; background-color: var(--surface-well, var(--bg-surface-raised)); border-top: 1px solid var(--border-subtle); border-radius: 0; box-shadow: none;`) across all viewport widths, removing the legacy `@media (max-width: 640px)` special case.
   - Visually clips `.media-alt-badge` (`width: 1px; height: 1px; overflow: hidden; clip: rect(0, 0, 0, 0); clip-path: inset(50%); pointer-events: none;`) while preserving semantic token declarations validated by `MarkdownEditor.test.tsx`.

3. **`kanban/web/src/features/docs-center/DocsCenterPage.tsx` (774 lines, `L49-L55`, `L394-L398`, `L483-L506`, `L673-L682`):**
   - Deduplicates identical `track` / `subtrack` metadata breadcrumbs by clearing `fallbackChapter.subtrack = ''` and guarding `.kb-docs-meta-subtrack` with `chapter.subtrack && chapter.subtrack.trim().toLowerCase() !== chapter.track.trim().toLowerCase()`, eliminating the doubled `Overview` breadcrumb on `/docs/home` while keeping distinct subtracks (such as `Quickstart` under `Getting Started & Switching` and `Boards, Sprints & Docs` subtracks) intact.
   - Preserves `<BrandMark size="md" testId="docs-brand-mark" />` in `.kb-docs-logo` and extends `renderWithBrandNoWrap` across search dropdown `matchedSection.title` and `snippet` nodes so the `👍kanban` brand string never fractures mid-token across line wraps.
   - Zero inline `style={{}}` attributes in rendered JSX (`container.querySelectorAll('[style]').length === 0`).

4. **`kanban/web/src/features/docs-center/DocsCenterPage.css` (843 lines, `L388-L409`):**
   - Updates `.kb-docs-nav-link` from horizontal `flex-wrap: wrap; align-items: center; justify-content: space-between;` to vertical `flex-direction: column; align-items: flex-start; padding: 0.5rem 0.625rem; gap: 0.25rem;` with `.kb-docs-nav-link-text { width: 100%; min-width: 0; }`.
   - Applies uniformly to both the `268px` desktop `.kb-docs-sidebar` and `.kb-docs-mobile-drawer`, giving chapter titles full rail width (`219px` inner text box) and stacking `[Guide]`, `[Informational]`, and `[Architectural]` pills cleanly below each title.

## 2. Verification Packet & Test/Build Gate Audit

- **Line-Range Citation Check (`docs/qa/KAN-951/message-to-reality-checker.md`):** Every cited `file:Lstart-Lend` range is strictly within actual file line counts (`MediaViewport.tsx` 541, `MediaViewport.css` 312, `DocsCenterPage.tsx` 774, `DocsCenterPage.css` 843, `MediaViewport.test.tsx` 727, `DocsCenter.test.tsx` 2620, `unit-test-results.txt` 184, `build-check.txt` 33).
- **Automated Tests & Coverage (`docs/qa/KAN-951/unit-test-results.txt`):** `5/5` test suites (`130/130` tests) passed (`vitest_exit=0`), achieving `100%` Statements / `100%` Branches / `100%` Functions / `100%` Lines on `MediaViewport.tsx` and `99.4%` Statements / `95%` Branches / `100%` Functions / `100%` Lines on `DocsCenterPage.tsx` (exceeding the `>= 95%` threshold).
- **Static & Build Checks (`docs/qa/KAN-951/build-check.txt`):** `pnpm typecheck`, `eslint --max-warnings 0`, `pnpm build`, and `python -m scripts.check_no_dashes --all` all exited `0`.

## 3. Multi-Viewport Visual Inspection (Light & Dark Themes)

All 6 Playwright PNG captures in `docs/qa/KAN-951/screenshots/` were visually inspected at high resolution alongside `docs/qa/KAN-951/visual-telemetry.json`:

1. **`docs-home-desktop-light-1440x900.png` & `docs-home-desktop-dark-1440x900.png` (`/docs/home`, `1440x900`):**
   - Header renders `<BrandMark />` + `Docs` + `Offline Center` cleanly with crisp surface hierarchy in both Light and Dark themes.
   - Chapter metadata bar displays `[Informational] * Overview * All Roles & Stakeholders * Chapter 1 of 32` with a single `Overview` segment (`metaSubtracks: 0`).
   - Left `268px` chapter rail renders full-width chapter titles (`219px`, 1 to 3 lines max, `👍kanban` unbroken) with `[Informational]` and `[Guide]` badges stacked neatly beneath each title (`stackedBadgesOk: true`).
   - Zero horizontal overflow (`scrollWidth: 1440`, `innerWidth: 1440`) and zero console/page errors.

2. **`docs-mermaid-desktop-light-1440x900.png` & `docs-mermaid-desktop-dark-1440x900.png` (`/docs/boards-views-and-swimlanes`, `1440x900`):**
   - Inside `5 Built-In Project Views`, the `MERMAID` diagram canvas renders the full 5-node architecture flowchart without any bottom control pill collision or top-left `Alt:` badge obstruction.
   - `.media-viewport__controls` (backdrop cycle, `-`, `100%`, `+`, `Copy`, download, expand) is docked cleanly in its dedicated footer band (`41px` height, `1px` top border, `rgb(241, 245, 249)` in Light / `rgb(15, 18, 24)` in Dark) directly below `.media-viewport__canvas`.
   - Distinct chapter track/subtrack metadata remains intact (`metaTrack: "Boards, Sprints & Docs"`, `metaSubtracks: 1`).

3. **`docs-mermaid-tablet-light-1024x768.png` & `docs-mermaid-tablet-dark-1024x768.png` (`/docs/boards-views-and-swimlanes`, `1024x768`):**
   - Right TOC rail collapses cleanly at `<= 1024px`, left `268px` sidebar preserves stacked `[Informational]` / `[Guide]` pills below full-width titles, and the Mermaid diagram + statically docked footer toolbar maintain full legibility and zero horizontal overflow (`scrollWidth: 1024`, `innerWidth: 1024`) in both Light and Dark themes.

## 4. Final Determination

All UX architecture, accessibility (`<figure>` + `sr-only` `<figcaption>`), S5.4 security (`0` `<svg>` nodes inside `.media-viewport`, `0` inline `style={{}}` props), coverage (`>= 95%`), and multi-viewport Light/Dark visual quality invariants are satisfied.
Verdict: APPROVED
