# UI & Accessibility Specialist Review - KAN-908

- **Ticket:** `KAN-908` (`[KB-AUDIT-A11Y-01]`)
- **Status:** Pending Round 2 native `accessibility-auditor` and `ui-designer` review before Wave B merge.
- **Round 1 -> Round 2 Remediation Summary:**
  1. `DocsMobileDiagramViewer.tsx` / `.css` / `MermaidBlockView.css`: removed dead wrapper click/keydown handlers; made pan/zoom expand `<button>` visible and keyboard-focusable at all viewports positioned `top: 12px; right: 12px; bottom: auto;` so it never overlaps bottom zoom controls; added `:focus-visible` rings.
  2. `DocMarkdownViewer.tsx` / `.css`: removed per-cell `tabIndex={0}` bloat from `.kb-doc-status-token` (retained `role="img"` + `aria-label` + `title`); added single-tab-stop collapsible `<details className="kb-doc-status-legend">` above comparison tables; removed clipped `::after` pseudo-tooltip rules inside overflow table containers.
  3. `DocMarkdownViewer.css` / `.tsx`: flex H2/H3 layout (`display: flex; align-items: flex-start; justify-content: space-between; gap: 0.5rem;`) with `flex-shrink: 0` `#` anchor (`>= 44x44px` on `pointer: coarse`) preventing orphaned `#` wrapping on mobile.
  4. `DocMarkdownViewer.tsx`: recursive `renderInlineMarkdown` (`depth <= 4`) inside bold, italic, and links eliminating raw backticks (`Port 8080 free on loopback`, `kanban/security/headers.py`).
  5. `DocMarkdownViewer.tsx` / `DocsCenterPage.tsx` / `.css`: `renderWithBrandNoWrap` wrapping `👍kanban` in `.kb-brand-nowrap` (`white-space: nowrap`); `overflow-wrap: anywhere` on `.kb-docs-toc-link`; wrapping `.kb-docs-nav-link` layout eliminating `Documentati...` truncation beside `[Informational]`.
  6. `DocMarkdownViewer.css`: added `box-decoration-break: clone` / `-webkit-box-decoration-break: clone` on wrapping `.kb-doc-inline-code` (including `.kb-callout .kb-doc-inline-code`).
  7. `DocMarkdownViewer.css` / `DocsCenterPage.tsx`: sticky Column 1 (`position: sticky; left: 0;`), widened higher-contrast dark-mode right-edge table scroll fade, mobile-only horizontal scroll cue above wide tables, and `ResizeObserver` measuring `.kb-docs-header` into `--docs-header-h` (with `12.5rem` mobile fallback).
  8. `auth.css` / `audit-remediation.spec.ts`: uniform hover surface on `.auth-disclosure-header:has(.auth-disclosure-trigger:hover)` with `border-radius: var(--radius-md)`; `page.mouse.move(0, 0)` before idle screenshots and adjusted annotation offsets.
- **Visual Proofs:** 18 multi-viewport screenshots refreshed across `desktop` (`1440x900`), `tablet-portrait` (`768x1024`), and `mobile` (`390x844`) for Light and Dark themes on `/login`, `/docs/getting-started`, and `/docs/feature-comparison` in `docs/qa/KAN-908/screenshots/`.
