# Verification Proof Packet - KAN-887

**Ticket:** KAN-887 (`[KB-PUBLIC-SHARE-GITHUB-BRAND-FOOTER] Link Shared Board Header 👍kanban to GitHub & Add Single-Line Attribution Footer with Host-Your-Own CTA`)
**Branch:** `swarm-b-887-f1ff3f5a`

## Fast-Verify Index (`repo_read_file` Exact Line Ranges)

| File | Modified Line Ranges | Purpose |
| :--- | :--- | :--- |
| `kanban/web/src/features/public-share/PublicShareShellRoute.tsx` | `L55-L56`, `L1741-L1755`, `L1828-L1850` | Export `PUBLIC_FOOTER_TAGLINE`, replace header brand `<span>` with external GitHub `<a>` (`target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer"`), and render single-line `<footer className="kb-public-footer">` with tagline and `Host your own 👍kanban ->` CTA immediately after `</main>` and before `<PublicIssueDrawer>`. |
| `kanban/web/src/features/public-share/PublicShareShellRoute.css` | `L64-L86`, `L352`, `L1332-L1470` | Style `.kb-public-header__brand` interactive hover/focus-visible states, lock `.kb-public-board__column` to `max-height: calc(100dvh - 236px)`, style `.kb-public-footer` (`z-index: 10`, desktop `36px` height, single-line ellipsis tagline, WCAG AA dark-mode `#60a5fa` CTA link), enforce `44x44px` coarse/mobile tap targets, and move `env(safe-area-inset-bottom, 0px)` onto `.kb-public-footer` at `<=767px`. |
| `kanban/web/src/features/public-share/__tests__/PublicShareShellRoute.test.tsx` | `L1830-L1905` | Assert header brand `<a>` and footer CTA `<a>` attributes (`href`, `target="_blank"`, `rel` contains `noopener` and `noreferrer`, `referrerPolicy="no-referrer"`), exact `PUBLIC_FOOTER_TAGLINE` copy, zero inline `[style]` attributes, zero Unicode em/en-dashes, and `236px` board height lock CSS contract. |

## Verification Summary

- **Unit Tests & V8 Coverage (`docs/qa/KAN-887/unit-test-results.txt`):**
  - `PublicShareShellRoute.test.tsx`: 15 / 15 passed; `PublicIssueDrawer.test.tsx`: 4 / 4 passed (total 19 / 19 passed across 2 test files).
  - Combined V8 coverage (`PublicShareShellRoute.tsx`, `PublicIssueDrawer.tsx`): **99.66% Statements, 95% Branches, 100% Functions, 99.64% Lines**.
- **Typecheck, Lint, Build & Zero-Dash Gate (`docs/qa/KAN-887/build-check.txt`):**
  - `pnpm --dir kanban/web typecheck`: exit 0
  - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`): exit 0
  - `pnpm --dir kanban/web build`: exit 0
  - `uv run python -m scripts.check_no_dashes --all`: exit 0
- **Playwright Visual, Geometric & WCAG AA Contrast Proofs (`docs/qa/KAN-887/screenshots/`):**
  - Captured 8 screenshots across `1440x900`, `1024x768`, and `390x844` (Light & Dark, plus open `PublicIssueDrawer` at `1440x900` Light and `390x844` Dark) against built `kanban/web/dist` served via local `vite preview` with zero calls to `/api/v1/auth/*` or `/api/v1/workspaces`.
  - Desktop/tablet footer height: `36.0px` (within `34-44px` single-line target).
  - Mobile (`390x844`) tap targets: header brand `73.8x44.0px`, footer CTA `159.3x44.0px` (both `>=44x44px`).
  - Overflow & inline style invariants: `scrollWidth <= clientWidth` and `scrollHeight <= clientHeight` across all 8 captures; `0` inline `[style]` attributes; `PublicIssueDrawer` backdrop `z-index: 800 > footer z-index: 10`.
  - Measured WCAG contrast ratios: Light (`brand=17.74`, `tagline=7.56`, `cta=6.70`), Dark (`brand=16.98`, `tagline=6.99`, `cta=6.98`), all `>=4.5:1`.
- **Specialist Reviews:**
  - `docs/qa/KAN-887/api-specialist-review.md`: `N/A - Non-API Frontend Ticket`
  - `docs/qa/KAN-887/ui-specialist-review.md`: Approved in `ui-specialist-review.md` (UX-Architect / UI-Designer post-code gate).
