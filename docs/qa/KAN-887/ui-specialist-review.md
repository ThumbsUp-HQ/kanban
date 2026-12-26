# UI & UX Specialist Gate Review - KAN-887

- **Ticket:** `KAN-887` (`[KB-PUBLIC-SHARE-GITHUB-BRAND-FOOTER] Link Shared Board Header 👍kanban to GitHub & Add Single-Line Attribution Footer with Host-Your-Own CTA`)
- **Commit Audited:** `811e8ef6f02bb05cc023c8ce86c532082eab440f`
- **Reviewer:** `ux-architect` (Native Read-Only Custom Subagent)
- **Scope:** Post-implementation code, CSS architecture, WCAG 2.2 AA accessibility, security/CSP compliance, and multi-viewport Playwright visual audit

## 1. Code, DOM Semantics & Security Invariants (`PublicShareShellRoute.tsx`)

- **Exported Tagline Constant (`L55-L56`):** `PUBLIC_FOOTER_TAGLINE` is cleanly exported at module top level as `'The Apache-2.0, Zero-Trust Kanban Built for Humans and Coding Agents'` using plain ASCII punctuation and zero Unicode em/en-dashes.
- **Header Brand Link (`L1741-L1752`):** Replaces the static `<span>` with a semantic `<a>` (`data-testid="public-share-brand"`, `className="kb-public-header__brand"`) pointing to `https://github.com/ThumbsUp-HQ/kanban` with `target="_blank"`, `rel="noopener noreferrer"`, `referrerPolicy="no-referrer"`, descriptive `title`, and screen-reader `aria-label="👍kanban on GitHub (opens in new tab)"`.
- **Single-Line Product Attribution Footer (`L1828-L1849`):** Placed immediately after `</main>` and before `{peekIssueKey && (<PublicIssueDrawer ... />)}`. Uses semantic `<footer>` (`data-testid="public-share-footer"`), decorative `aria-hidden="true"` pipe separator (`|`), `<p className="kb-public-footer__tagline">` (`data-testid="public-share-footer-tagline"`), and inline CTA link `Host your own 👍kanban ->` (`data-testid="public-share-footer-cta"`) targeting `https://github.com/ThumbsUp-HQ/kanban#getting-started` with `<span className="kb-visually-hidden"> (opens in new tab)</span>`, `target="_blank"`, `rel="noopener noreferrer"`, and `referrerPolicy="no-referrer"`.
- **Referer Token-Leakage & CSP Protection:** Both external anchors enforce `rel="noopener noreferrer"` and `referrerPolicy="no-referrer"`, preventing `/share/:token` bearer URL leakage in outbound `Referer` headers and blocking reverse-tabnabbing. Zero inline `style` attributes exist anywhere in the rendered tree (`inlineStyle=0`).

## 2. CSS Layout, Contrast & Responsive Ergonomics (`PublicShareShellRoute.css`)

- **`100dvh` Shell Lock & Column Height Budget (`L352`, `L1333-L1350`):** `.kb-public-footer` uses `flex: 0 0 auto; z-index: 10; min-height: 36px;` inside the `height: 100dvh; max-height: 100dvh; overflow: hidden;` flex-column shell, and `.kb-public-board__column` is updated from `calc(100dvh - 196px)` to `max-height: calc(100dvh - 236px)`, preserving inner lane scrolling with zero outer viewport overflow.
- **`z-index` Layering Hierarchy:** `.kb-public-footer` (`z-index: 10`) stacks strictly below `.kb-public-header` (`z-index: 300`), `.kb-public-states-popover` (`z-index: 400`), and `.kb-public-drawer-backdrop` (`z-index: 800` in `PublicIssueDrawer.css`).
- **WCAG 2.2 AA Contrast (`L1385-L1414`):** `.kb-public-footer__link` uses `var(--accent-primary)` in Light mode (`6.70:1` measured against `#ffffff`) and overrides both `[data-theme="dark"]` and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) ... }` to `var(--kb-color-primary-light, #60a5fa)` (`6.98:1` measured against `#151820`). Brand (`17.74:1` light / `16.98:1` dark) and tagline (`7.56:1` light / `6.99:1` dark) all exceed the `4.5:1` AA threshold. Visible `:focus-visible` `2px` rings (`var(--focus-ring)`) are defined on both `.kb-public-header__brand` and `.kb-public-footer__link`.
- **Coarse-Pointer `44x44px` Touch Targets & Safe-Area Inset (`L1435-L1469`):** Under `@media (max-width: 767px), (pointer: coarse)`, both `.kb-public-header__brand` (`73.8x44.0px`) and `.kb-public-footer__link` (`159.3x44.0px`) enforce `min-height: var(--tap-min, 44px); min-width: var(--tap-min, 44px);`. Under `@media (max-width: 767px)`, `env(safe-area-inset-bottom, 0px)` is cleanly migrated from `.kb-public-main` onto `.kb-public-footer`.

## 3. Visual Inspection of Multi-Viewport Playwright Screenshots (`docs/qa/KAN-887/screenshots/`)

1. **`01-board-desktop-1440x900-light.png` & `02-board-desktop-1440x900-dark.png`:** Clean `52px` topbar with calm `👍kanban` brand mark at top-left (no noisy underline at rest) and compact `36.0px` single-line bottom attribution bar. Zero outer scroll (`1440x900 / 1440x900`), balanced whitespace, and high-legibility `#1d4ed8` (light) / `#60a5fa` (dark) right-aligned `Host your own 👍kanban ->` link.
2. **`03-board-tablet-1024x768-light.png` & `04-board-tablet-1024x768-dark.png`:** Full tagline and right CTA render cleanly on a single `36.0px` row without wrapping or colliding (`1024x768 / 1024x768`), while board columns scroll horizontally inside `.kb-public-board`.
3. **`05-board-mobile-390x844-light.png` & `06-board-mobile-390x844-dark.png`:** Single-line footer preserves zero horizontal overflow (`390x844 / 390x844`); `.kb-public-footer__tagline` truncates gracefully with ellipsis (`The Apache-2.0, Z...`) while keeping `👍kanban |` and the full `Host your own 👍kanban ->` `44px`-tall tap target unclipped.
4. **`07-drawer-open-1440x900-light.png` & `08-drawer-open-390x844-dark.png`:** `PublicIssueDrawer` and its backdrop scrim (`z-index: 800`) layer cleanly over `.kb-public-footer` (`z-index: 10`) on both desktop split-drawer and mobile full-screen drawer views with zero bleed-through.

## 4. Automated Test & Build Gate Verification

- **Vitest Unit Suite (`PublicShareShellRoute.test.tsx` + `PublicIssueDrawer.test.tsx`):** `19/19` tests passing; `99.66%` statement / `95.00%` branch / `100%` function / `99.64%` line V8 coverage, including dedicated `KAN-887` assertions for anchor tags, `href`, `target="_blank"`, `rel="noopener noreferrer"`, `referrerPolicy="no-referrer"`, zero inline `[style]`, zero em/en-dashes, and `calc(100dvh - 236px)` CSS lock.
- **Static & Production Build Checks (`build-check.txt`):** `tsc -b --noEmit`, `eslint . --max-warnings 0`, `vite build`, and `scripts.check_no_dashes --all` all exited `0`.

Verdict: APPROVED
