# KAN-942 ([DESIGN-AUDIT-18]) - Forensic Verification Packet

## Summary of Changes
1. **`kanban/web/src/app/AppShell.tsx`**: Split the collapsed `'Diagnostics'` return in `computeCurrentSection()` into distinct route-specific labels (`'Diagnostics'` for `/admin/diagnostics`, `'Link Auditor'` for `/admin/link-auditor`, `'Security Lemmas'` for `/admin/lemmas`), all formatted through `formatDocumentTitle(...)`. Added an issue-detail matcher (`/\/issues\/([A-Z][A-Z0-9]*-\d+)\/?$/`) ahead of the generic `/issues` branch so fullscreen issue routes display the issue key (e.g., `KAN-1`) as the terminal breadcrumb item.
2. **`kanban/web/src/features/docs-center/DocsCenterPage.tsx`**: Added `formatDocsChapterTitle(rawTitle)` to strip embedded `👍kanban` brand substrings (including `"Welcome to 👍kanban "` and `" with 👍kanban"`) before calling `formatDocumentTitle(...)`, so `/docs` renders `"Documentation - 👍kanban"` (single brand) and other chapters render `"Docs - <Title> - 👍kanban"`.
3. **`kanban/web/src/app/routes.tsx`**: Updated `FullScreenIssueRoute` (lines 2201-2211 only) to pass `document.title` through `formatDocumentTitle(...)` (`KAN-999 - Critical Bug Fix - 👍kanban` with summary; `KAN-42 - 👍kanban` without summary).
4. **Tests updated**:
   - `kanban/web/src/app/AppShell.test.tsx`: Added assertions for `/admin/diagnostics`, `/admin/link-auditor`, `/admin/lemmas`, `/projects/KAN/issues/KAN-1`, and `/w/acme/p/KAN/issues/KAN-42/`.
   - `kanban/web/src/features/docs-center/DocsCenterPage.test.tsx`: Added unit tests for `formatDocsChapterTitle`.
   - `kanban/web/src/app/routes.test.tsx` & `kanban/web/src/app/routesDeepCoverage.test.tsx`: Updated `FullScreenIssueRoute` assertions for formatted ` - 👍kanban` suffix and added a no-summary test case.
   - `kanban/web/src/app/__tests__/MenuConsolidation_KAN362.test.tsx`, `kanban/web/src/app/__tests__/SEC_WEBAUTH_003.test.tsx`, and `kanban/web/src/features/a11y/landmarksAndHeadings.test.tsx`: Updated 3 existing `/admin/link-auditor` expectations from `'Diagnostics'` to `'Link Auditor'`.

## Turn-1 Primary Source Files
- `kanban/web/src/app/AppShell.tsx` (`L105-L114`, `L174-L185`, `L253-L264`)
- `kanban/web/src/features/docs-center/DocsCenterPage.tsx` (`L41-L52`, `L75`)
- `kanban/web/src/app/routes.tsx` (`L2201-L2211`)
- `kanban/web/src/app/AppShell.test.tsx` (`L203-L210`)
- `kanban/web/src/features/docs-center/DocsCenterPage.test.tsx` (`L1-L8`, `L48-L70`)
- `kanban/web/src/app/routes.test.tsx` (`L820-L879`)
- `kanban/web/src/app/routesDeepCoverage.test.tsx` (`L1060-L1068`)

## Verification Artifacts
- `docs/qa/KAN-942/git-diff.patch`
- `docs/qa/KAN-942/primary-source-excerpts.md`
- `docs/qa/KAN-942/unit-test-results.txt`
- `docs/qa/KAN-942/build-check.txt`
- `docs/qa/KAN-942/api-specialist-review.md` (`N/A - UI-Only Ticket`)
- `docs/qa/KAN-942/screenshots/admin-lemmas-desktop-1440x900-light.png`
- `docs/qa/KAN-942/screenshots/docs-desktop-1440x900-light.png`
- `docs/qa/KAN-942/screenshots/issue-fullscreen-desktop-1440x900-light.png`
