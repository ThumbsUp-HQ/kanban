# UI Specialist Review: KAN-607 (`[KB-HELP-LINKS-HEADER-ANCHORS-CI-GATE]`)

- **Verdict:** `APPROVED`
- **Reviewer:** `ui-designer` (UI Specialist Gate)
- **Commit Reviewed:** `5e062021`
- **Artifacts Inspected:**
  - `docs/qa/KAN-607/taxonomy-gate-proof.txt`
  - `docs/qa/KAN-607/changed-files-manifest.txt`
  - `docs/qa/KAN-607/message-to-reality-checker.md`
  - `kanban/web/src/features/docs-center/docsService.ts`
  - `kanban/web/src/features/docs-center/DocMarkdownViewer.css`
  - `kanban/web/src/components/help/FieldHelpHint.tsx`
  - All 5 zero-mock Playwright screenshots in `docs/qa/KAN-607/screenshots/`:
    - `00-field-help-popover-more-info-light-1440x900.png`
    - `01-help-drawer-backtick-anchor-light-1440x900.png`
    - `02-help-drawer-backtick-anchor-dark-1440x900.png`
    - `03-help-drawer-backtick-anchor-light-390x844.png`
    - `04-help-drawer-backtick-anchor-dark-390x844.png`

---

## 1. Anchor Slugger Parity, Deduplication & Visual Target Highlight

- **Inline-Code Unwrapping & Deduplication (`docsService.ts`):**
  - `slugifyAnchor()` unwraps inline backticks (`.replace(/`([^`]*)`/g, '$1')`) rather than dropping backticked tokens, producing deterministic slugs for inline-code headings such as `3. Table View (\`?layout=table\`)` -> `#table-view-layouttable`.
  - `allocateHeadingSlug()` deterministically deduplicates repeated heading slugs across H1..H6 in exact parity with `scripts/sync_wiki_bundle.py` and `scripts/check_docs_taxonomy.py`.
- **Target Heading Highlight & Scroll Offset (`DocMarkdownViewer.css`):**
  - All heading levels (`.kb-doc-h1` through `.kb-doc-h6`) define `scroll-margin-top: 5rem` so anchored headings never hide beneath sticky drawer/page headers.
  - `.kb-doc-heading--highlighted, .kb-doc-viewer [data-anchor-active="true"]` applies a clean left accent bar (`3px solid var(--accent-primary)`) and subtle tinted background (`var(--bg-accent-subtle)`) with smooth color transitions and full light/dark token parity.

## 2. Compile-Time `DocSectionHref` & CI Taxonomy Gate Enforcement

- **Strict Type Safety (`FieldHelpHint.tsx`, `docsService.ts`):**
  - `DocSectionHref = \`/docs/\${string}#\${string}\`` is enforced at compile time as a required prop on `FieldHelpHintProps.docHref` (legacy bare `'/docs/custom-fields'` fallback removed), as well as `StudioDocLink`, `ErrorHelpEntry`, `RoleLabelPicker`, and `ColorPresetPicker`.
- **Zero-Violation Static Audit (`taxonomy-gate-proof.txt`):**
  - `scripts/check_docs_taxonomy.py` passes with `0 violations` (`EXIT_CODE=0`) in both live repo sync mode and hermetic CI mode (without external wiki checkout), confirming every help link across all feature files and error catalogs resolves to a verified `#header-anchor` heading.
  - Full web Vitest suite passes (`319/319` files, `5,011/5,011` tests) with `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` all exiting 0.

## 3. Visual Inspection of All 5 Zero-Mock Playwright Screenshots

1. **`docs/qa/KAN-607/screenshots/00-field-help-popover-more-info-light-1440x900.png` (`1440x900`, Light):**
   - Cleanly renders Table View (`KANBA-1`, `KANBA-2`), the `Configure Columns` popover (`Columns Guide ->`), and the `Pinned Columns` `?` `FieldHelpHint` popover with crisp elevation, scannable `DEFAULT` / `VALID VALUES` blocks, and the `More info ->` link.
2. **`docs/qa/KAN-607/screenshots/01-help-drawer-backtick-anchor-light-1440x900.png` (`1440x900`, Light):**
   - Confirms `HelpDrawer` opens scrolled mid-chapter (`scrollTop=6678 / 13292`) directly to `3. Table View ( ?layout=table ) #` with an immediately scannable blue left-border + soft blue tinted highlight bar, crisp monospace code pill, readable list typography, and intact Mermaid diagram + footer (`Offline Documentation • Chapter 10 of 34`, `Full Page View`).
3. **`docs/qa/KAN-607/screenshots/02-help-drawer-backtick-anchor-dark-1440x900.png` (`1440x900`, Dark):**
   - Clean dark theme parity with strong WCAG AA+ contrast on the highlighted `3. Table View ( ?layout=table ) #` heading, dark-accent tinted highlight bar, legible inline code chip, and dark drawer chrome.
4. **`docs/qa/KAN-607/screenshots/03-help-drawer-backtick-anchor-light-390x844.png` (`390x844`, Mobile Light):**
   - Unclipped mobile drawer layout (`scrollTop=6360 / 12347`) with zero horizontal overflow; highlighted `3. Table View ( ?layout=table ) #` sits cleanly below the sticky header with `Open in /docs ->`, readable body text, `Tap to pan & zoom` Mermaid affordance, and `Full Page View` button.
5. **`docs/qa/KAN-607/screenshots/04-help-drawer-backtick-anchor-dark-390x844.png` (`390x844`, Mobile Dark):**
   - Mirrors mobile light layout cleanly in dark theme with sharp contrast on the active heading highlight, inline code pill, bullets, and footer controls.

---

## Final Gate Decision

**`APPROVED`** - Commit `5e062021` delivers deterministic inline-backtick heading slugging, compile-time and CI-enforced `#header-anchor` help links, and crisp, accessible mid-chapter anchor scrolling with visual target-heading highlighting verified across all 5 light/dark desktop and mobile Playwright screenshots.
