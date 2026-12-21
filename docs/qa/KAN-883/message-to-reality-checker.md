# Verification Proof Packet - KAN-883

**Ticket:** KAN-883 (`[KB-PUBLIC-SHARE-VIEWPORT-AND-SCROLLBARS]`)
**Branch:** `feat/KAN-883`

## Fast-Verify Index (`repo_read_file` Exact Line Ranges)

| File | Modified Line Ranges | Purpose |
| :--- | :--- | :--- |
| `kanban/web/src/features/activity/SafeMarkdownPreview.css` | `L1-L265` | Extracted `.safe-md__*` CSS with bounded code blocks, `max-content` tables, media `max-width: 100%`, and WCAG AA dark-mode `.safe-md__link`. |
| `kanban/web/src/features/activity/SafeMarkdownPreview.tsx` | `L18-L21`, `L860-L895` | Direct `./SafeMarkdownPreview.css` import and preserved `safe-md-preview` root class when custom `className` is passed. |
| `kanban/web/src/features/activity/activity.css` | `L826-L828` | Deduplicated `.safe-md__*` block moved to `SafeMarkdownPreview.css` while preserving `ActivitySection.tsx` mobile/tap rules. |
| `kanban/web/src/features/public-share/PublicShareShellRoute.css` | `L10-L975` | Locked `100dvh` `.kb-public-shell`, scrollable `.kb-public-main` (`flex: 1 1 0%; min-height: 0; overflow-y: auto; scrollbar-gutter: stable`), constrained header/switcher for `1024x768`, `min-width: 640px` table scroll, fluid `minmax(min(..., 100%), 1fr)` grids, scoped `.kb-visually-hidden`/`.kb-select`/`.kb-btn`, and `44px` coarse/mobile targets. |
| `kanban/web/src/features/public-share/PublicShareShellRoute.tsx` | `L1130-L1135` | Keyboard-focusable `<main className="kb-public-main" tabIndex={0}>`. |
| `kanban/web/src/features/public-share/PublicIssueDrawer.css` | `L9-L410` | Locked `.kb-public-drawer`, `flex-shrink: 0` header/close, scrollable `.kb-public-drawer__content`, `899px` single-column `minmax(0, 1fr)` rail collapse, `overflow-wrap: anywhere`, and `env(safe-area-inset-bottom)` mobile padding. |
| `kanban/web/src/features/public-share/PublicIssueDrawer.tsx` | `L320-L345` | Keyboard-focusable `.kb-public-drawer__content` (`tabIndex={0}`) and guaranteed `id="public-issue-drawer-title"` across loading, not-found, fallback, and loaded states. |
| `kanban/web/src/features/public-share/__tests__/PublicIssueDrawer.test.tsx` | `L1-L210` | Unit tests for `aria-labelledby` invariants, `tabIndex={0}`, zero inline styles, `SafeMarkdownPreview` class retention, and CSS layout contracts. |
| `kanban/web/src/features/public-share/__tests__/PublicShareShellRoute.test.tsx` | `L1-L10`, `L1280-L1395` | Tests for `PublicShareShellRoute.css` viewport/scrollbar rules, `main[tabindex="0"]`, zero inline styles, and unscheduled/docs/500 paths. |

## Verification Summary

- **Unit Tests & V8 Coverage (`docs/qa/KAN-883/unit-test-results.txt`):**
  - 5 / 5 test files passed, **71 / 71 tests passed**.
  - Combined V8 coverage across touched files: **99.27% Statements, 96.27% Branches, 100% Functions, 99.23% Lines** (`SafeMarkdownPreview.tsx`: 99.08% Stmts / 96.25% Branch; `PublicIssueDrawer.tsx`: 100% Stmts / 98.40% Branch; `PublicShareShellRoute.tsx`: 99.19% Stmts / 95.13% Branch).
- **Typecheck, Lint, Production Build & Dash Gate (`docs/qa/KAN-883/build-check.txt`):**
  - `pnpm --dir kanban/web typecheck`: exit 0
  - `pnpm --dir kanban/web exec eslint --max-warnings 0 src/features/activity/SafeMarkdownPreview.tsx src/features/public-share/`: exit 0
  - `pnpm --dir kanban/web build`: exit 0
  - `uv run python -m scripts.check_no_dashes --all`: exit 0
- **Zero-Mock Playwright Geometric & Scrollability Proofs (`docs/qa/KAN-883/screenshots/`):**
  - Verified against live `uvicorn kanban.app:create_app` + PostgreSQL 16 (`kanban-pg-test-1`) serving built `kanban/web/dist` across `1440x900`, `1024x768`, `768x1024`, and `390x844` (Light & Dark): zero document overflow (`scrollWidth <= innerWidth`, `scrollHeight <= innerHeight`), zero inline `style={{}}` attributes, zero `/api/v1/auth/*` or `/ws` calls, verified `.kb-public-main` and `.kb-public-drawer__content` vertical scrolling, `.safe-md__code-block` and `.kb-public-table-scroll` horizontal scrolling, and 1-column drawer grid collapse at `768x1024`.
- **Specialist Reviews:**
  - `api-specialist-review.md`: `N/A - Non-API Frontend Layout & CSS Ticket`.
  - `ui-specialist-review.md`: Reviewed via swarm specialist gate (`ux-architect` / `ui-designer`).
