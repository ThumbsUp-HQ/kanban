# KAN-954 Verification Proof Packet for Reality Checker

## Summary
- **Ticket:** KAN-954 ([DESIGN-AUDIT-30] Deduplicate startup switcher API requests and replace missing /favicon.ico in manifests)
- **Branch:** `feat/KAN-954` (rooted at `d1e57051a`)
- **Scope:** UI-only performance and manifest hygiene ticket.
  1. Replaced nonexistent `/favicon.ico` with `/favicon.svg` (`type: "image/svg+xml"`, matching `index.html:19`) in `kanban/web/public/manifest.json` and `kanban/web/public/manifest.webmanifest`.
  2. Shared the single TanStack Query cache entry `qk.projects()` (`['projects']`, `staleTime: 60000`) between `AppShell.tsx` and `Sidebar.tsx` so `GET /api/v1/projects/autocomplete?limit=500` runs once per mount instead of twice, while keeping standalone `Sidebar` tests without `QueryClientProvider` working via fallback imperative fetch.
  3. Passed `projectsHasMore={projectsHasMore}` from `AppShell.tsx` to `Sidebar.tsx` so remote combobox search pagination stays accurate when `AppShell` wins the deduplicated request.

## Verification Evidence
- `docs/qa/KAN-954/unit-test-results.txt`: 4 test files passed, 75 tests passed, `EXIT=0`.
- `docs/qa/KAN-954/build-check.txt`: `tsc -b --noEmit` `EXIT=0`, `eslint . --max-warnings 0` `EXIT=0`, `vite build` `EXIT=0`, `check_no_dashes.py --all` `EXIT=0`.
- `docs/qa/KAN-954/contract-sample.json`: confirms 1x `/api/v1/projects/autocomplete?limit=500` on mount, 1x refetch on `qk.projects()` invalidation, 0x `/favicon.ico` references across both manifests.
- `docs/qa/KAN-954/api-specialist-review.md`: `N/A - UI-Only Ticket`.
- Screenshots (Playwright, `vite preview`, mocked auth + WS/SSE stubbed OPEN, zero offline banners):
  - `docs/qa/KAN-954/screenshots/switcher-desktop-1440x900-light.png` (`autocompleteCalls=1`, `faviconIcoCalls=0`, `hasOffline=false`)
  - `docs/qa/KAN-954/screenshots/switcher-desktop-1440x900-dark.png` (`autocompleteCalls=1`, `faviconIcoCalls=0`, `hasOffline=false`)
  - `docs/qa/KAN-954/screenshots/switcher-tablet-1024x768-light.png` (`autocompleteCalls=1`, `faviconIcoCalls=0`, `hasOffline=false`)

## Turn-1 Primary Source Files
- `kanban/web/public/manifest.json` (line 12: `/favicon.svg`)
- `kanban/web/public/manifest.webmanifest` (line 12: `/favicon.svg`)
- `kanban/web/src/app/AppShell.tsx` (line 587: passes `projectsHasMore`)
- `kanban/web/src/app/Sidebar.tsx` (shared `useQuery` on `qk.projects()`, `updateFetchedProjects`, fallback without `QueryClientProvider`)
- `kanban/web/src/app/AppShell.test.tsx` (KAN-954 mount dedupe, invalidation refresh, and manifest icon tests)
- `kanban/web/src/app/Sidebar.test.tsx` (KAN-954 shared `['projects']` cache, invalidation, and reorder tests)
