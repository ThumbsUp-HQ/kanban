# Forensic Verification Summary: KAN-662 (`SEC-WEBAUTH-003`)

## 1. Implementation Scope (`SEC-WEBAUTH-003` Hardening + Revision Cycle 2 Fixes)
- `kanban/web/src/config/storyMode.ts`: Shared `isStoryEnabled(devMode, storyEnv)` helper enabling `/__dev/*` stories only when `DEV === true` or `VITE_ENABLE_STORY === '1'`.
- `kanban/web/src/app/routes.tsx`: Conditional registration of `__dev/*` in `buildAppRoutes` / `createAppRouter`, defense-in-depth `NotFoundView` fallback inside `DevStoryRoute`, and optional `monitorFactory` forwarding on `WorkspaceHomeView` for deterministic drag-monitor unit coverage.
- `kanban/web/src/features/auth/useSessionGuard.ts` & `kanban/web/src/features/auth/AuthContext.tsx`: Removed `/__dev` from static `PUBLIC_PATH_PREFIXES`, allowing `/__dev` or `/__dev/*` as public paths strictly when `isStoryEnabled` is true (rejecting lookalike prefixes such as `/__dev-evil`).
- `kanban/web/src/app/AppShell.tsx`: Enforced `sessionGuard.authenticated === true` before mounting workspace chrome (`data-testid="app-shell-auth-loading"` rendered synchronously during session check, preventing `authenticated: null` bypass and tick-0 shell flash).
- `kanban/web/src/api/RealtimeStatus.css`: Offset `.realtime-status-chip` via `left: var(--sidebar-w, 256px)` on desktop (`min-width: 1280px`, matching `AppShell.css` and `Sidebar.css` persistent sidebar breakpoint) whenever the 256px left `.kb-sidebar` is expanded, and on tablet (`769px..1279px`) strictly when `.kb-sidebar.kb-sidebar-overlay` is open, keeping the desktop Sidebar `Settings` footer (`[data-testid="sidebar-footer"]`) unobstructed while preserving `left: 0` (`box.x = 24px`) on closed-drawer tablet views and standalone `/__dev/realtime` story pages.
- `kanban/web/src/app/__tests__/SEC_WEBAUTH_003.test.tsx`: Feature and regression unit tests including `NODE_ENV === 'production'` tick-0 zero-flash `AppShell` verification (`app-shell-auth-loading` prior to 401 `/login` redirect).

## 2. Proof Artifacts in `docs/qa/KAN-662/`
- `unit-test-results.txt` & `coverage-report.txt`: Raw Vitest v8 coverage across all 6 touched production modules (`src/app/routes.tsx` 98.61% stmts / 95.31% branch, `src/app/AppShell.tsx` 100% / 98.85%, `src/App.tsx` 100%, `src/config/storyMode.ts` 100%, `src/features/auth/AuthContext.tsx` 100%, `src/features/auth/useSessionGuard.ts` 100% / 99.00%; 449/449 tests passing, `EXIT_CODE: 0`).
- `build-check.txt` & `static-gates.txt`: Raw outputs of `typecheck`, `lint`, `check:api`, production `vite build` (`VITE_ENABLE_STORY` unset), `check_no_dashes`, and `check_docs_taxonomy` (`EXIT_CODE: 0`).
- `screenshots/*.png`: 12 annotated Playwright screenshots across Desktop Light (`1440x900`), Desktop Dark (`1440x900`), Tablet (`1024x768`), and Mobile (`390x844`) with out-of-band legend strips covering:
  - `01-prod-dev-route-blocked-*`: Unauthenticated `/__dev/realtime` -> `/login` fail-closed redirect (`.auth-panel` framed).
  - `02-authenticated-notfound-fallback-*`: Authenticated `/__dev/realtime` -> `404 - Page Not Found` (`.kb-not-found-card` and unobstructed `[data-testid="sidebar-footer"]` framed).
  - `03-preserved-normal-workflow-*`: Preserved normal authenticated Project `KAN` Kanban Board (`/projects/KAN/issues?layout=board` with populated columns and work items `KAN-101`..`KAN-104`).
- `ui-specialist-review.md`: Verbatim `ui-designer` audit (`Verdict: APPROVED`).
- `api-specialist-review.md`: `N/A - Pure Frontend Ticket (zero REST/WS/MCP route or schema modifications)`.
- `git-diff.patch` & `changed-files-manifest.txt`: Cumulative `KAN-662` unified diff and file manifest.
