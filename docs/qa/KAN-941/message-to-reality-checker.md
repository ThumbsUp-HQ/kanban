# KAN-941 Reality-Checker Verification Packet ([DESIGN-AUDIT-17])

## Summary
- Search placeholder shortened to `"Search key or summary..."` with desktop `min-width: 240px` (`@media (min-width: 768px)`) and `.filter-search-form` desktop `min-width: min(100%, 420px)` to prevent overlap with sibling filter controls.
- Below `768px`, secondary filter controls collapse behind a `Filters (N)` toggle button in both `FilterDisplayBar` (`.filter-mobile-toggle`) and `IssueNavigatorBar` (`.navigator-filters-toggle`), keeping row 1 compact.
- Centralized `@media (pointer: coarse)` `44x44px` (`--tap-min: 44px`) hit rules added to `kanban/web/src/styles/base.css` for `.emoji-hint`, `.kb-notif-bell-btn`, `.kb-home-primary-btn`, `.kb-home-secondary-btn`, `.auth-checkbox-label`, and `.auth-agent-footer-copy-btn` (plus `.auth-checkbox-input` `min-width`/`min-height: 20px`).
- Added `useId()`-backed `id` and semantic `name` attributes to form inputs in `FilterDisplayBar.tsx`, `IssueNavigatorBar.tsx`, and `DocsCenterPage.tsx` (preserving existing `id="group-by-select"` and `id="subgroup-by-select"` test invariants while adding `name="group_by"` / `name="subgroup_by"`).

## Turn-1 Primary Source Files
- `kanban/web/src/features/views/FilterDisplayBar.tsx` (`L1-L1`, `L104-L106`, `L436-L463`, `L536-L548`, `L605-L672`, `L865-L875`)
- `kanban/web/src/features/views/IssueNavigatorBar.tsx` (`L7-L7`, `L338-L347`, `L466-L494`, `L726-L726`, `L748-L840`, `L916-L925`)
- `kanban/web/src/features/docs-center/DocsCenterPage.tsx` (`L4-L10`, `L117-L117`, `L422-L428`)
- `kanban/web/src/styles/base.css` (`L51-L72`)
- `kanban/web/src/features/views/filterBulk.css` (`L1074-L1142`)
- `kanban/web/src/features/views/IssueNavigatorBar.css` (`L226-L233`)
- `kanban/web/src/features/views/FilterDisplayBar.test.tsx` (`L889-L931`)
- `kanban/web/src/features/views/IssueNavigatorBar.test.tsx` (`L882-L919`)
- `kanban/web/src/styles/__tests__/cssTokensAudit.test.ts` (`L596-L624`)

## Verification Evidence
- `docs/qa/KAN-941/unit-test-results.txt`: 5 test files, 83/83 tests passed (`FilterDisplayBar.tsx` 100% Stmts / 96.13% Branch / 100% Funcs / 100% Lines; `IssueNavigatorBar.tsx` 100% Stmts / 95.6% Branch / 100% Funcs / 100% Lines; literal `EXIT=0`).
- `docs/qa/KAN-941/build-check.txt`: explicit command lines and literal `EXIT=0` for `(cd kanban/web && npm run typecheck)`, `(cd kanban/web && npm run lint)`, `(cd kanban/web && npm run build)`, and `uv run python -m scripts.check_no_dashes --all`.
- `docs/qa/KAN-941/playwright-run.log`: coarse-pointer (`pointer_coarse=true`) Playwright bounding-box verification across `/login` and `/` (Home) at `1440x900` and `390x844` with mocked backend routes, zero offline/reconnecting banners, `console_errors=0`, `page_errors=0`, and literal `PLAYWRIGHT_EXIT=0`.
- `docs/qa/KAN-941/git-diff.patch`: Full diff against `b6e3197ce`.
- `docs/qa/KAN-941/primary-source-excerpts.md`: Concise line-referenced excerpts (<85 lines).
- `docs/qa/KAN-941/api-specialist-review.md`: `N/A - UI-Only Ticket`.
- `docs/qa/KAN-941/ui-specialist-review.md`: Placeholder/prior review retained for fresh replacement by Wave UI Designer against merged HEAD.
- Screenshots (mocked auth session, WebSocket/EventSource stubbed to `OPEN`, zero offline/reconnecting banners):
  - Board:
    - `docs/qa/KAN-941/screenshots/desktop-1440x900-filter-board.png` (`1440x900`, `inputWidth: 911` >= `240px` min-width, `placeholder: "Search key or summary..."`, `name: "issue_search"`, `.filter-search-form.navigator-search-form` with `min-width: max-content` eliminates overlap with `States: Actionable (3)`)
    - `docs/qa/KAN-941/screenshots/mobile-390x844-filter-board-collapsed.png` (`390x844`, `Filters (0)` toggle visible, `.filter-controls-group` collapsed to `display: none`)
    - `docs/qa/KAN-941/screenshots/mobile-390x844-filter-board-expanded.png` (`390x844`, `Filters (0)` expanded showing state/facet/group/sub-group controls)
  - Login (`/login?no_auto_passkey=1`, `pointer_coarse=true`, `console_errors=0`, `page_errors=0`):
    - `docs/qa/KAN-941/screenshots/desktop-1440x900-login.png` (`1440x900`, `.auth-checkbox-label` `242x44px`, `.auth-checkbox-input` `20x20px`, `.emoji-hint` `44x44px` x2, `.auth-agent-footer-copy-btn` `110x44px`, `scrollWidth=1440`)
    - `docs/qa/KAN-941/screenshots/mobile-390x844-login.png` (`390x844`, `.auth-checkbox-label` `242x44px`, `.auth-checkbox-input` `20x20px`, `.emoji-hint` `44x44px` x2, `.auth-agent-footer-copy-btn` `110x44px`, `scrollWidth=390`)
  - Home (`/`, `pointer_coarse=true`, `console_errors=0`, `page_errors=0`):
    - `docs/qa/KAN-941/screenshots/desktop-1440x900-home.png` (`1440x900`, `.kb-home-secondary-btn` `134x44px`, `.kb-home-primary-btn` `136x44px`, `.kb-notif-bell-btn` `44x44px`, `scrollWidth=1440`)
    - `docs/qa/KAN-941/screenshots/mobile-390x844-home.png` (`390x844`, `.kb-home-secondary-btn` `134x44px`, `.kb-home-primary-btn` `136x44px`, `.kb-notif-bell-btn` `44x44px`, `scrollWidth=390`)
