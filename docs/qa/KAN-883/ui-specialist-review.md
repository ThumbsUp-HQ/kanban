# UI Specialist Review: KAN-883

- **Ticket:** `KAN-883` (`[KB-PUBLIC-SHARE-VIEWPORT-AND-SCROLLBARS] Fix Public Share 100dvh Viewport Containment, Drawer Scrollbars, SafeMarkdownPreview CSS Extraction & Responsive Collapse`)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Audit Scope:** Modified source, extracted/updated CSS files, unit tests, and all 9 zero-mock Playwright visual proof screenshots (`SafeMarkdownPreview.tsx`, `SafeMarkdownPreview.css`, `activity.css`, `PublicIssueDrawer.tsx`, `PublicIssueDrawer.css`, `PublicShareShellRoute.tsx`, `PublicShareShellRoute.css`, `docs/qa/KAN-883/git-diff.patch`, and `docs/qa/KAN-883/screenshots/01..09`).

---

## 1. Architectural, WAI-ARIA & CSS Foundation Verification

### 1.1 `SafeMarkdownPreview.css` Extraction, Dark Link Contrast & Bounded Scroll Containers
- **Direct Stylesheet Ownership:** `SafeMarkdownPreview.tsx` (`L20`) imports `./SafeMarkdownPreview.css` directly, and `SafeMarkdownPreview` (`L872-874`) preserves the `safe-md-preview` root class even when a caller supplies a custom `className` (such as `kb-public-drawer__markdown` or `kb-public-sticky-card__body`). `activity.css` (`L826`) cleanly removes the duplicate `.safe-md__*` rules without regressing authenticated `ActivitySection` styles.
- **Bounded Code, Table & Media Containment:**
  - `.safe-md__code-block` enforces `max-width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; box-sizing: border-box;` with `white-space: pre` on inner `<code>`, containing long unbroken single-line tokens inside their own horizontal scroll region instead of blowing out the drawer or document width.
  - `.safe-md__table-wrap` enforces `width: 100%; max-width: 100%; overflow-x: auto;` around `.safe-md__table` (`width: max-content; min-width: 100%;`) using CSP-safe `data-align="left|center|right"` selectors.
  - `.safe-md-preview img, .safe-md-preview svg` and `.media-viewport, .mermaid-block` enforce `max-width: 100%; height: auto; box-sizing: border-box;`.
- **WCAG 2.2 AA Dark-Mode Link Contrast:** `[data-theme="dark"] .safe-md__link` and `@media (prefers-color-scheme: dark) :root:not([data-theme="light"]) .safe-md__link` resolve to `var(--kb-color-primary-light, #60a5fa)` with `text-decoration: underline` and `overflow-wrap: anywhere`, exceeding the 4.5:1 AA contrast floor against dark card and well surfaces.

### 1.2 `100dvh` Shell & Drawer Containment, `899px` Single-Column Collapse & Keyboard Scrollability
- **Public Share Shell (`PublicShareShellRoute.css` & `.tsx`):**
  - `.kb-public-shell` locks viewport height (`height: 100dvh; max-height: 100dvh; overflow: hidden; display: flex; flex-direction: column;`).
  - `.kb-public-header` stays pinned (`flex-shrink: 0`) with constrained `.kb-public-header__project-name` (`max-width: min(240px, 42vw); text-overflow: ellipsis`) and horizontally scrollable `.kb-public-switcher__desktop` at `1024x768`, switching cleanly to `<select class="kb-public-switcher__select">` below `1024px`.
  - `<main id="main" className="kb-public-main" tabIndex={0}>` (`flex: 1 1 0%; min-height: 0; overflow-y: auto; overflow-x: hidden; scrollbar-gutter: stable;`) provides dedicated keyboard-scrollable (`ArrowUp`/`ArrowDown`/`PageDown`/`Space`) vertical scrolling with a visible `:focus-visible` ring.
  - `.kb-public-table-scroll` (`overflow-x: auto`) wraps `.kb-public-table` (`min-width: 640px`), and card grids use `minmax(min(280px, 100%), 1fr)` / `minmax(min(260px, 100%), 1fr)` / `minmax(min(320px, 100%), 1fr)` so narrow `390px` viewports never overflow horizontally.
- **Public Issue Peek Drawer (`PublicIssueDrawer.css` & `.tsx`):**
  - `.kb-public-drawer` locks height (`width: min(920px, 100%); height: 100dvh; max-height: 100dvh; overflow: hidden; display: flex; flex-direction: column;`) with pinned `.kb-public-drawer__header` (`flex-shrink: 0`) and keyboard-focusable `.kb-public-drawer__content` (`tabIndex={0}`, `flex: 1 1 0%; min-height: 0; overflow-y: auto; scrollbar-gutter: stable;`).
  - `.kb-public-drawer__grid` uses `grid-template-columns: minmax(0, 1fr) 280px` on wide viewports and collapses cleanly at `@media (max-width: 899px)` to `grid-template-columns: minmax(0, 1fr)`, preventing two-column cramping on `768x1024` portrait tablets and `390x844` phones.
  - `@media (max-width: 767px)` applies `padding-bottom: calc(var(--space-4, 16px) + env(safe-area-inset-bottom, 0px))`.

### 1.3 Dialog `aria-labelledby` Invariant, `44px` Touch Targets, CSP & Zero-Dash Hygiene
- **Guaranteed `aria-labelledby="public-issue-drawer-title"` Target:** `<aside role="dialog" aria-modal="true" aria-labelledby="public-issue-drawer-title">` resolves to a live `<h2 id="public-issue-drawer-title">` across all 4 render states (`loading`, `issueNotFound`, empty fallback, and loaded `issue.summary`).
- **WCAG 2.5.8 / 44px Coarse-Pointer Targets:** `.kb-public-drawer__close` enforces `min-width: var(--tap-min, 44px); min-height: var(--tap-min, 44px)` across all viewports, and `@media (max-width: 767px), (pointer: coarse)` enforces `min-height: var(--tap-min, 44px)` across `.kb-public-theme-btn`, `.kb-public-switcher__select`, `.kb-public-filter-input`, `.kb-select`, `.kb-public-docs__item`, and `.kb-public-calendar__controls .kb-btn`.
- **Zero Inline Styles & Zero Em/En-Dashes:** `0` inline `style={{}}` props exist in any touched `.tsx` component (`CSP style-src 'self'`), and `0` Unicode em-dashes or en-dashes exist anywhere in the diff (`scripts.check_no_dashes --all` exit `0`).

---

## 2. Multi-Viewport Visual Proof Inspection (All 9 Zero-Mock Screenshots)

Every screenshot in `docs/qa/KAN-883/screenshots/` (`01` through `09`) was visually inspected at full resolution across `1440x900` Light/Dark, `1024x768`, `768x1024`, and `390x844`:
- `01`..`04` (Shell Board, Compact Header & Mobile Table): `100dvh`-contained shell with zero outer window overflow, clean `1024x768` switcher alignment, and `390x844` `<select>` switcher + bounded horizontal table scroll card.
- `05`..`08` (`PublicIssueDrawer` Desktop Light/Dark, Tablet `768x1024`, Mobile `390x844` Dark): Pinned header with `44x44px` close button, wrapped long URLs, bounded horizontal code-fence & GFM table scroll containers, scaled SVG diagram, WCAG AA `#60a5fa` dark links, and single-column `minmax(0, 1fr)` stack at `<= 899px`.
- `09` (`768x1024` Tablet Dark Docs): Single-column responsive docs layout with clean Dark surface and navigation tokens.

---

Verdict: APPROVED
