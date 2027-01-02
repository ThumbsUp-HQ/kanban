# KAN-942 ([DESIGN-AUDIT-18]) - Forensic Verification Packet (r2)

## Summary of Changes
1. **`kanban/web/src/app/AppShell.tsx`**: Split the collapsed `'Diagnostics'` return in `computeCurrentSection()` into distinct route-specific labels (`'Diagnostics'` for `/admin/diagnostics`, `'Link Auditor'` for `/admin/link-auditor`, `'Security Lemmas'` for `/admin/lemmas`), all formatted through `formatDocumentTitle(...)`. Added an issue-detail matcher (`/\/issues\/([A-Z][A-Z0-9]*-\d+)\/?$/`) ahead of the generic `/issues` branch so fullscreen issue routes display the issue key (e.g., `KAN-1`) as the terminal breadcrumb item.
2. **`kanban/web/src/features/docs-center/DocsCenterPage.tsx`**: Added `formatDocsChapterTitle(rawTitle)` to strip embedded `👍kanban` brand substrings (including `"Welcome to 👍kanban "` and `" with 👍kanban"`) before calling `formatDocumentTitle(...)`, so `/docs` renders `"Documentation - 👍kanban"` (single brand) and other chapters render `"Docs - <Title> - 👍kanban"`.
3. **`kanban/web/src/app/routes.tsx`**: Updated `FullScreenIssueRoute` (lines 2201-2211 only) to pass `document.title` through `formatDocumentTitle(...)` (`KAN-999 - Critical Bug Fix - 👍kanban` with summary; `KAN-42 - 👍kanban` without summary).
4. **Tests updated (including r2 rendered `document.title` assertions)**:
   - `kanban/web/src/app/AppShell.test.tsx`: Existing `computeCurrentSection()` assertions plus new rendered `<AppShell>` test asserting 3 distinct `document.title` strings ending in `" - 👍kanban"` for `/admin/diagnostics` (`"Diagnostics - 👍kanban"`), `/admin/link-auditor` (`"Link Auditor - 👍kanban"`), and `/admin/lemmas` (`"Security Lemmas - 👍kanban"`).
   - `kanban/web/src/app/routes.test.tsx`: Updated `FullScreenIssueRoute` assertions for formatted `" - 👍kanban"` suffix, added no-summary test case, and added route-level `createAppRouter(['/projects/KAN/issues/KAN-1'])` test asserting `document.title` contains both `KAN-1` and `" - 👍kanban"`.
   - `kanban/web/src/features/docs-center/__tests__/DocsCenter.test.tsx`: Added rendered `/docs` test asserting `document.title` is `"Documentation - 👍kanban"` and `👍kanban` appears exact count `== 1`.
   - `kanban/web/src/features/docs-center/DocsCenterPage.test.tsx`: Added unit tests for `formatDocsChapterTitle`.
   - `kanban/web/src/app/routesDeepCoverage.test.tsx`: Updated `FullScreenIssueRoute` assertion for formatted `" - 👍kanban"` suffix.
   - `kanban/web/src/app/__tests__/MenuConsolidation_KAN362.test.tsx`, `kanban/web/src/app/__tests__/SEC_WEBAUTH_003.test.tsx`, and `kanban/web/src/features/a11y/landmarksAndHeadings.test.tsx`: Updated 3 existing `/admin/link-auditor` expectations from `'Diagnostics'` to `'Link Auditor'`.

## Turn-1 Primary Source Files
- `kanban/web/src/app/AppShell.tsx` (`L105-L114`, `L174-L185`, `L253-L264`)
- `kanban/web/src/features/docs-center/DocsCenterPage.tsx` (`L41-L52`, `L75`)
- `kanban/web/src/app/routes.tsx` (`L2201-L2211`)
- `kanban/web/src/app/AppShell.test.tsx` (`L203-L210`, `L839-L875`)
- `kanban/web/src/app/routes.test.tsx` (`L820-L904`)
- `kanban/web/src/app/routesDeepCoverage.test.tsx` (`L1060-L1068`)
- `kanban/web/src/features/docs-center/DocsCenterPage.test.tsx` (`L1-L8`, `L48-L70`)
- `kanban/web/src/features/docs-center/__tests__/DocsCenter.test.tsx` (`L2697-L2715`)

## Playwright-Verified Runtime `page.title()` Screenshots
All 5 screenshots were captured from the built `kanban/web/dist/` bundle in headless Chromium (`1440x900`, light scheme) with a clearly labeled bottom `Playwright-verified document.title` readout strip showing the exact live `page.title()` value returned by Chromium (`CONSOLE_ERRORS=0`, `PAGE_ERRORS=0`, `OFFLINE_RECONNECTING_CHIPS=0`, `PLAYWRIGHT_EXIT=0`):
- `/admin/diagnostics` -> `"Diagnostics - 👍kanban"` (`BRAND_COUNT=1`): `docs/qa/KAN-942/screenshots/admin-diagnostics-desktop-1440x900-light.png`
- `/admin/link-auditor` -> `"Link Auditor - 👍kanban"` (`BRAND_COUNT=1`): `docs/qa/KAN-942/screenshots/admin-link-auditor-desktop-1440x900-light.png`
- `/admin/lemmas` -> `"Security Lemmas - 👍kanban"` (`BRAND_COUNT=1`): `docs/qa/KAN-942/screenshots/admin-lemmas-desktop-1440x900-light.png`
- `/docs` -> `"Documentation - 👍kanban"` (`BRAND_COUNT=1`): `docs/qa/KAN-942/screenshots/docs-desktop-1440x900-light.png`
- `/projects/KAN/issues/KAN-1` -> `"KAN-1 - Normalize document titles and issue breadcrumbs - 👍kanban"` (`BRAND_COUNT=1`): `docs/qa/KAN-942/screenshots/issue-fullscreen-desktop-1440x900-light.png`

## Verification Artifacts
- `docs/qa/KAN-942/git-diff.patch`
- `docs/qa/KAN-942/primary-source-excerpts.md`
- `docs/qa/KAN-942/unit-test-results.txt` (8 shell/docs test files with v8 coverage `99.5%` stmts / `97.79%` branch / `100%` funcs / `99.74%` lines, plus `routes.test.tsx` and `routesDeepCoverage.test.tsx` `70/70` passed, literal `EXIT=0`)
- `docs/qa/KAN-942/build-check.txt` (`typecheck`, `lint`, `build`, `uv run python -m scripts.check_no_dashes --all`, each with literal `EXIT=0`, `OVERALL EXIT=0`)
- `docs/qa/KAN-942/playwright-run.log` (`CONSOLE_ERRORS=0`, `PAGE_ERRORS=0`, `PLAYWRIGHT_EXIT=0`)
- `docs/qa/KAN-942/api-specialist-review.md` (`N/A - UI-Only Ticket`)
- `docs/qa/KAN-942/ui-specialist-review.md` (existing review left in place for fresh replacement by Wave UI Designer against merged HEAD)
- `docs/qa/KAN-942/changed-files-manifest.txt` (recomputed last and verified with `sha256sum -c`)
