Status: APPROVED

### Accessibility Auditor Refresh Addendum (KAN-908, commit `46e3e827` / code SHA `80b68930`)

- **Auditor**: `accessibility-auditor` (native read-only subagent)
- **Worktree**: `swarm-b-kan908-18f34561`
- **Verdict**: `APPROVED` (WCAG 2.2 Level AA code, contrast, target-size, focus-order, and CLS verification; live screen reader session not run in this read-only sandbox)

#### Verified Checks
1. **Legend `<summary>` chevron affordance & `44px` coarse target** (`kanban/web/src/features/docs-center/DocMarkdownViewer.css:256-298,569-584`): `list-style: none` with `::-webkit-details-marker { display: none; }`, CSS border-triangle `::before` rotating `90deg` on `[open]`, `min-height: 44px; padding: 0.5rem 0.25rem;` under `@media (pointer: coarse)`, `:focus-visible` outline, and `scroll-margin-top: var(--docs-header-h, 5rem)` (`12.5rem` mobile fallback at `L579`) applied to `.kb-doc-status-legend`, `.kb-doc-status-legend__summary`, and `.kb-doc-table-container`.
2. **Dark `.kb-doc-link:hover` contrast** (`kanban/web/src/features/docs-center/DocMarkdownViewer.css:490-498`, `kanban/web/src/styles/theme.css:161,172`): Uses `color: var(--accent-text)` (`#60a5fa`) with `text-decoration-thickness: 2px` instead of `--focus-ring`. Contrast against `--bg-hover` (`#262b35`) is `5.58:1` (PASS >= `4.5:1` AA).
3. **Combobox `tabIndex={-1}`, TOC `100dvh`, and truthful regression tests**:
   - `kanban/web/src/features/docs-center/DocsCenterPage.tsx:464-475`: `<Link role="option" aria-selected={isActiveOption} tabIndex={-1}>` preserves WAI-ARIA 1.2 roving `aria-activedescendant` focus on the combobox input.
   - `kanban/web/src/features/docs-center/DocsCenterPage.css:497-508`: `.kb-docs-toc-rail` declares `100dvh` for both `height` and `max-height` alongside `100vh` fallback.
   - `kanban/web/src/features/auth/__tests__/AuthA11yAudit.test.tsx:248-287`: Asserts both `24px` fine and `var(--tap-min, 44px)` coarse targets across all 5 button classes (`.auth-toggle-visibility-btn`, `.auth-copy-btn`, `.kb-layout-switcher-mobile-btn`, `.kb-breadcrumb-back-btn`, `.kb-sidebar-add-project-btn`) plus `.auth-container` / `.auth-panel` CLS guardrails (`kanban/web/src/features/auth/auth.css:13,21`).
   - `kanban/web/src/features/docs-center/__tests__/DocsA11yAudit.test.tsx:252-292,509-560`: Asserts `tabindex=null` and `data-tooltip=null` on `.kb-doc-status-token`, single `<details className="kb-doc-status-legend">` stop, `.kb-docs-toc-rail` `100dvh`, chevron `::before` rules, and `.kb-doc-link:hover` `var(--accent-text)`.
4. **CLS & Unit Test Evidence**:
   - `docs/qa/KAN-908/cls-lighthouse-report.txt`: `24/24` PASS (`<= 0.05` threshold); `/login` CLS `0.000000` (light/dark across desktop, mobile, tablet-portrait; fixed from `0.077166` / `0.178826` / `0.260755`); max CLS `0.010744` (`/docs/markdown-editor-diagrams-and-ai-autocomplete` mobile). Note: `lighthouse` CLI was unavailable offline, so equivalent Chromium `PerformanceObserver(layout-shift)` + DOM/ARIA/contrast/focus/overflow gates were executed (`27` Playwright tests, `0` failed/flaky).
   - `docs/qa/KAN-908/unit-test-results.txt`: `15/15` Vitest files, `302/302` tests passed (`EXIT=0`); aggregate coverage `99.21%` Stmts, `95.32%` Branch, `100%` Funcs, `99.86%` Lines. Minor non-blocking note: `DocsCenterPage.tsx` individual branch coverage is `94.96%` (0.04% below `95%`; aggregate is `95.32%`).

#### Non-Blocking Follow-Ups
- Run a live VoiceOver/NVDA session and `axe-core` CLI scan during release QA, and consider raising `DocsCenterPage.tsx` individual branch coverage from `94.96%` to `>=95%`.
- Retain ongoing items from earlier reviews (`IMAGE_DIMENSIONS` generation in `scripts/sync_wiki_bundle.py`, replacing `<div>` with `<span>` in `AuthCardButton.tsx:56,60,75`, and 0-results search `role="status"` live region).
