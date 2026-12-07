# Message to Reality-Checker: KAN-632

## Scope Classification
- **Ticket Type:** Frontend Routing, Cache Architecture, and Session Guard Performance Fix (`KAN-632`: `[KB-VIEW-SWITCH-NO-BLANK]` Eliminate 2s View-Switch Blank and Phase-1 Cache Wipe Across Layout Switches and Route Transitions).
- **UI Screenshots:** 10 zero-mock live-backend Playwright screenshots captured in `docs/qa/KAN-632/screenshots/` across `1440x900` Light Mode, `1440x900` Dark Mode, and `390x844` Mobile viewports against real FastAPI + PostgreSQL 16 (`kanban_template`) + built Vite bundle (`kanban/web/dist`) seeded with 135 real work items across 2 cursor pages (Page 1 = 100, Page 2 = 35). Zero `page.route`, `context.route`, or `mockApi` calls.
- **Zero New Dependencies:** Implemented solely using existing React 19 (`useTransition`), React Router v7, and TanStack Query v5 (`keepPreviousData`, `initialData`).
- **Zero JSX `style={{}}` Violations:** Verified by `src/styles/__tests__/cssTokensAudit.test.ts` (included in `unit-test-results.txt`).

## Definition of Done to Forensic Proof Mapping

1. **Eliminate Layout-Change Remounts (`routes.tsx`, `viewRegistry.tsx`, `LayoutSwitcher.tsx`)**
   - `kanban/web/src/app/routes.tsx` (`ProjectIssuesRoute`): Changed `IssuesWorkspaceRoute` key from ``key={`${resolvedProjectKey}-${normalizedLayout}`}`` to `key={resolvedProjectKey}` and wired `onLayoutChange` so switching `list <-> board <-> table <-> calendar <-> timeline` never unmounts `IssuesWorkspaceRoute`.
   - `kanban/web/src/features/views/viewRegistry.tsx`: Replaced frozen `useState(() => ...)` layout initialization with reactive derivation (`initialLayout ?? standaloneLayoutOverride ?? urlLayout ?? 'list'`), added `RouterPeekSync` layout syncing and `popstate` layout syncing, and implemented `setLayout` to update URL `?layout=` cleanly in both routed and standalone modes.
   - `kanban/web/src/app/LayoutSwitcher.tsx`: Wrapped layout transitions in `React.useTransition` (`startTransition`) inside `handleSelect` so view switches remain non-blocking.

2. **Non-Destructive Stale-While-Revalidate `refreshLive()` and `projectStates` Cache (`viewRegistry.tsx`)**
   - `isInitialLoading` initializes to `isLiveMode && !hasCachedIssues` where `hasCachedIssues = (queryClient.getQueryData<IssueItem[]>(qk.issues(projectKey, {}))?.length ?? 0) > 0`.
   - Inside `refreshLive()`, `setIsInitialLoading(true)` is never called when `hasCachedIssues` is true.
   - Inside `onPhase1` of `fetchStagedProjectIssues`, cold loads (`!hasCachedIssues`) preserve fast Phase-1 TTFD (`setIssues(phase1Items)` + `setIsStagedLoading(hasMore)`), while warm-cache refreshes (`hasCachedIssues`) do not overwrite the full cached array with Page 1 (100 items) or flash staged loading indicators, atomically swapping in `issuesRes.items` once Phase 2 finishes in `.then()`.
   - Persisted `statesRes` to `queryClient.setQueryData<StateSummary[]>(['states', projectKey], statesRes)` alongside `setProjectStates(statesRes)` so returning from Docs, Cycles, or Modules hydrates `projectStates` synchronously on Frame 0 with zero lane flicker.

3. **Eliminate Workspace <-> Project Session-Guard and Route-Guard Blanking (`useSessionGuard.ts`, `client.ts`, `AuthContext.tsx`, `routes.tsx`)**
   - `kanban/web/src/features/auth/useSessionGuard.ts`: Added module-level `cachedVerifiedSession` cache with exported `resetSessionGuardCache()` helper so remounting `AppShell` across Workspace <-> Project transitions starts authenticated on Frame 0 with zero `app-shell-auth-loading` flash. Cache is cleared deterministically on `kb:auth-logout`, `kb:auth-unauthorized` (401 from `api/client.ts`), HTTP 401 from `/api/v1/auth/session`, `initialized === false`, `authenticated === false`, `mfa_pending === true`, `AuthContext.logout()`, and auth route transitions (`/login`, `/setup`, `/activate`).
   - Moved `loc.search` into a ref updated via `useEffect` so the main verification effect depends only on `[enabled, pathname, navFn]` and never re-runs `/api/v1/setup/status` or `/api/v1/auth/session` on `?layout=` or `?peek=` query-only changes while preserving `?next=` deep links.
   - `kanban/web/src/app/routes.tsx` (`ProjectRouteContainer`): Added `initialData` seeding from `qk.projects()` (`initialDataUpdatedAt: 0`) and `placeholderData: keepPreviousData` on `projectQuery`, guarding `resolvedKey` and `projectName` against mismatched placeholder project identifiers and deriving `projectLoaded` so switching projects or returning does not flash blank `<div className="kb-loading-state" />`.

4. **Screenshots Inventory (`docs/qa/KAN-632/screenshots/`)**
   - `01-desktop-light-list-135-issues.png` (1440x900 light: List view with 125 actionable / 135 total real issues after Workspace -> Project navigation with 0 auth-loading flashes)
   - `02-desktop-light-board-after-switch.png` (1440x900 light: Board view after 130.8ms List -> Board switch with all 135 issues across Backlog 40, Todo 40, In Progress 45, Done 10, 0 refetches, 0 remounts)
   - `03-desktop-light-table-after-switch.png` (1440x900 light: Table view after 126.2ms Board -> Table switch with 125 actionable rows intact)
   - `04-desktop-light-list-return.png` (1440x900 light: List view after 147.5ms Table -> List return with 0 skeleton flashes)
   - `05-desktop-dark-list-135-issues.png` (1440x900 dark: List view with 135 real seeded issues)
   - `06-desktop-dark-board-after-switch.png` (1440x900 dark: Board view after 113.9ms List -> Board switch preserving all 135 issues)
   - `07-desktop-dark-table-after-switch.png` (1440x900 dark: Table view after 126.6ms Board -> Table switch)
   - `08-mobile-light-list-390x844.png` (390x844 mobile light: List view with mobile layout switcher)
   - `09-mobile-light-board-390x844.png` (390x844 mobile light: Board view after mobile menu switch)
   - `10-mobile-dark-board-390x844.png` (390x844 mobile dark: Board view after mobile menu switch)

5. **Tests, Coverage, and Build Verification**
   - `docs/qa/KAN-632/unit-test-results.txt`: 15/15 Vitest test files, 308/308 tests passed, including new `kanban/web/src/features/views/__tests__/ViewSwitchNoBlanking.test.tsx` (7 tests covering multi-page >120-issue switching, cold vs warm `onPhase1`, `['states', projectKey]` cache hydration, `useSessionGuard` warm-session persistence and invalidation, `ProjectRouteContainer` `initialData` + `keepPreviousData`, and standalone/router layout sync). Coverage on touched modules: `LayoutSwitcher.tsx` 100% lines / 100% stmts / 95.23% branches, `useSessionGuard.ts` 100% lines / 100% stmts / 96.2% branches, `viewRegistry.tsx` 98.45% lines / 97.64% stmts / 94.99% branches. Plus zero-mock live Playwright metrics confirming sub-200ms switches (113.9ms to 147.5ms), 0 remounts, 0 blanking frames, and 0 refetches across 135 real work items.
   - `docs/qa/KAN-632/build-check.txt`: `pnpm --dir kanban/web typecheck && lint && build` and `make check` (`ruff`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`) exited 0.
   - `docs/qa/KAN-632/git-diff.patch` and `docs/qa/KAN-632/changed-files-manifest.txt`: Full patch and SHA-256 checksum manifest verified with `sha256sum -c`.
