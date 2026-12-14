# UI/UX Specialist Gate Review - KAN-765 (SEC-WEBAUTH-005)

- **Reviewer:** `ux-architect` (ArchitectUX - Native Read-Only Subagent)
- **Ticket:** `KAN-765` (`[SEC-WEBAUTH-005][MEDIUM] Router-Blind RealtimeProvider Breaks /share/:token Isolation, Fails Open on Null Session, and Exposes window.__kanbanRealtimeClient`, `CWE-200`)
- **Merged Commit Audited:** `dca036db3cf330e5f11f185ec07b21f84752373a` (`main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`)
- **Gate Verdict:** **APPROVED**

---

## 1. Files & Visual Artifacts Audited Directly from Disk

### Source & Test Modules
1. `kanban/web/src/App.tsx` (lines `1-102`)
2. `kanban/web/src/app/routes.tsx` (lines `1-2971`, specifically `lines 58-68`, `2136-2153`, `2274-2304`, `2489-2496`, `2667-2947`)
3. `kanban/web/src/realtime/context.tsx` (lines `1-303`)
4. `kanban/web/src/api/realtime.ts` (lines `1-761`, specifically `lines 136-186`)
5. `kanban/web/src/realtime/__tests__/SEC_WEBAUTH_005.test.tsx` (lines `1-734`)

### QA Verification Proof Artifacts
6. `docs/qa/KAN-765/git-diff.patch`
7. `docs/qa/KAN-765/unit-test-results.txt` (lines `1-540`)
8. `docs/qa/KAN-765/build-check.txt` (lines `1-40`)
9. `docs/qa/KAN-765/message-to-reality-checker.md` (lines `1-39`)
10. Playwright Annotated Responsive & Theme Screenshots (`docs/qa/KAN-765/screenshots/`):
    - `01-desktop-light-authenticated-board.png` (`1440x900` Light)
    - `02-desktop-light-isolated-share.png` (`1440x900` Light)
    - `01-desktop-dark-authenticated-board.png` (`1440x900` Dark)
    - `02-desktop-dark-isolated-share.png` (`1440x900` Dark)
    - `01-tablet-authenticated-board.png` (`1024x768` Light)
    - `02-tablet-isolated-share.png` (`1024x768` Light)
    - `01-mobile-authenticated-board.png` (`390x844` Light)
    - `02-mobile-isolated-share.png` (`390x844` Light)

---

## 2. Architecture, Security & UX Boundary Verification

### 2.1 Router-Scoped `RealtimeProvider` Placement & In-SPA `/share/:token` Teardown
- **Global Wrapper Removal (`kanban/web/src/App.tsx:56-68, 84-93`):** `<RealtimeProvider>` has been completely removed from both the `/__dev/drawer` shortcut branch (`lines 60-66`) and the root `<RouterProvider router={router} />` tree (`lines 85-91`).
- **Authenticated Shell Scoping (`kanban/web/src/app/routes.tsx:2277-2301, 2489-2495, 2667-2947`):** `<RealtimeProvider>` now mounts strictly inside `ProjectRouteContainer` (`routes.tsx:2277-2301` wrapping `<AppShell>` for `/projects/:projectKey/*` and `/w/:workspaceSlug/p/:projectKey/*`) and `RootShellLayout` (`routes.tsx:2489-2495` wrapping `<AppShell>` for `/`, `/drafts`, `/your-work`, `/stickies`, `/wiki`, `/settings/*`, and `/admin/*`).
- **Sibling Anonymous/Public Route Isolation (`routes.tsx:2667-2947`):** `/share/:token/*`, `/login`, `/setup`, `/activate`, `/oauth/device`, `/docs/*`, `/help/*`, and `/__dev/*` execute outside any `<RealtimeProvider>` boundary, preventing background `/ws` or `/sse` opens and preventing `/api/v1/auth/session` probes on anonymous share, docs, help, and dev story views.
- **Deterministic Unmount & Route-Reactive Defense-in-Depth (`kanban/web/src/realtime/context.tsx:39-65, 174-181, 204-245`):**
  - When a user navigates in-SPA from an authenticated workspace/project shell to `/share/:token`, `ProjectRouteContainer` / `RootShellLayout` unmounts `<RealtimeProvider>`, triggering the unmount cleanup effect (`context.tsx:174-181`) which calls `client.setSession(null, { autoConnect: false })` and `client.close()` if not already closed.
  - As defense-in-depth for standalone `<RealtimeProvider>` consumers, `RealtimeProvider` uses `useInRouterContext()` (`context.tsx:239-245`) to subscribe either to React Router's `useLocation().pathname` (`RealtimeProviderRouted`, `lines 204-207`) or `window` `popstate` events (`RealtimeProviderStatic`, `lines 209-230`), evaluating `isPublicAuthRoute(pathname)` (`lines 50-65`) across `/login`, `/setup`, `/activate`, `/oauth/device`, `/share`, `/docs`, `/help`, and `/__dev` (stripping `?query` and `#hash` while keeping `/projects/:projectKey/docs` enabled).

### 2.2 Fail-Closed `RealtimeClient.isSessionAllowed()` on `null` Session
- **Fail-Closed Contract (`kanban/web/src/api/realtime.ts:178-184`):** `isSessionAllowed()` now returns `this.session !== null && this.session.authenticated === true && this.session.mfa_pending !== true`, eliminating the previous `if (this.session === null) return true` fail-open bypass on `new RealtimeClient().connect()`, `reconnect()`, and `setSession(null)`.
- **Explicit `autoConnect` Control (`kanban/web/src/api/realtime.ts:139-165`):** `setSession(session, options: { autoConnect?: boolean } = {})` defaults `autoConnect` to `true` for direct programmatic callers (preserving workspace-switch reconnect semantics when active) while allowing `RealtimeProviderInner` (`context.tsx:164`) to pass `{ autoConnect: false }` so provider-level `autoConnect={false}` never triggers unintended socket opens.

### 2.3 Dev/Story-Only `window.__kanbanRealtimeClient` Bridge Gating
- **Strict Production Suppression (`kanban/web/src/realtime/context.tsx:83-86, 143-161`):** `devBridgeEnabled` is computed via `isStoryEnabled(import.meta.env.DEV, import.meta.env.VITE_ENABLE_STORY)`. Whenever `!devBridgeEnabled || isPublicRoute` holds (including all production builds where `DEV === false` and `VITE_ENABLE_STORY` is unset/`0`, as well as all public routes in dev/story builds), `window.__kanbanRealtimeClient` is never assigned and any matching reference is actively deleted (`lines 149-153`) as well as cleaned up on unmount (`lines 156-160`).

### 2.4 Styling & Inline-Style Hygiene
- **Zero Inline `style={{}}` Regressions:** Verified zero inline `style={{}}` JSX attributes across `kanban/web/src/App.tsx`, `kanban/web/src/realtime/context.tsx`, `kanban/web/src/api/realtime.ts`, and all modified regions of `kanban/web/src/app/routes.tsx` (`lines 58-68, 2274-2304, 2489-2496`).

---

## 3. Visual & Responsive Ergonomics Audit (Playwright Screenshots)

All 8 Playwright screenshots in `docs/qa/KAN-765/screenshots/` were inspected directly:

1. **Desktop Light (`1440x900`) - `01-desktop-light-authenticated-board.png` & `02-desktop-light-isolated-share.png`:**
   - Authenticated board shell renders full workspace navigation (`Primary Workspace / Platform Core`), top command bar (`+ New Issue`, `System Search Ctrl+K`), board columns (`Backlog`, `Todo`, `In Progress` with WIP highlight), fallback channel toast, and runtime verification overlay (`KAN-765 AUTH SHELL (1440x900 light) | /ws=3 | __kanbanRealtimeClient=undefined`).
   - Post-in-SPA navigation to `/share/:token` (`02-desktop-light-isolated-share.png`) cleanly unmounts all authenticated sidebar/header chrome, rendering the isolated read-only share header (`Public Read-Only View` badge, `Issues | Board` toggle, `Light | Dark | System` theme switcher), 3 read-only columns (`Todo`, `In Progress`, `Done`), generous breathable whitespace, and overlay proof (`new /ws=0 | new /auth/session=0 | isolated`).
2. **Desktop Dark (`1440x900`) - `01-desktop-dark-authenticated-board.png` & `02-desktop-dark-isolated-share.png`:**
   - Dark theme tokens maintain WCAG AA text/badge contrast across both the authenticated board shell (warm amber WIP tint, elevated dark cards, `Reconnecting...` toast, `/ws=2 | __kanbanRealtimeClient=undefined`) and the isolated public share board (`new /ws=0 | new /auth/session=0 | isolated`).
3. **Tablet (`1024x768`) - `01-tablet-authenticated-board.png` & `02-tablet-isolated-share.png`:**
   - Authenticated shell collapses the left sidebar cleanly behind the top-left drawer toggle button while preserving breadcrumb selectors, `Layout: Board` menu, `+ New Issue` CTA, and 3 visible board columns without horizontal collision.
   - Public share tablet layout keeps the brand header, `Public Read-Only View` pill, `Issues | Board` segmented control, and theme toggle aligned cleanly on one header row (`new /ws=0 | new /auth/session=0 | isolated`).
4. **Mobile (`390x844`) - `01-mobile-authenticated-board.png` & `02-mobile-isolated-share.png`:**
   - Authenticated mobile shell adapts cleanly to compact top-bar icons (`Board` selector, `+` action button, search, notifications, user avatar) and vertical filter stacking with accessible touch targets and zero text overlap.
   - Public share mobile shell wraps the project title, `Public Read-Only View` pill, `Board` view selector, and icon-only theme toggle cleanly across two compact header rows with zero viewport overflow (`new /ws=0 | new /auth/session=0 | isolated`).

---

## 4. Test Suite, Coverage & Build Verification

- **Vitest Execution (`docs/qa/KAN-765/unit-test-results.txt`):** `8` test files, `155 passed (155)` (`SEC_WEBAUTH_005.test.tsx`: `9/9` passed covering happy-path `/ws` events and workspace switch, in-SPA `/share/:token` teardown, 9 public routes, standalone router/static `popstate` transitions, `null` session fail-closed invariant, production `window.__kanbanRealtimeClient` suppression, `<App />` `/share` and `/__dev/drawer` isolation, `VITE_ENABLE_STORY=1` parity, and rapid route-oscillation socket leak bounds).
- **V8 Coverage (`>=95%` Mandate Met):**
  - `kanban/web/src/App.tsx`: `100%` Stmts / `100%` Branch / `100%` Funcs / `100%` Lines
  - `kanban/web/src/realtime/context.tsx`: `100%` Stmts / `98.61%` Branch / `100%` Funcs / `100%` Lines
  - `kanban/web/src/api/realtime.ts`: `99.41%` Stmts / `96.34%` Branch / `100%` Funcs / `99.41%` Lines
  - Combined across instrumented files: `99.58%` Stmts / `97.06%` Branch / `100%` Funcs / `99.58%` Lines
- **Static Checks & Production Bundle (`docs/qa/KAN-765/build-check.txt`):** `npm run typecheck`, `npm run lint` (`--max-warnings 0`), `npm run check:api`, `npm run build`, and `python3 -m scripts.check_no_dashes --all` all passed with exit code `0`.

---

## Final UI Specialist Gate Verdict

**VERDICT: APPROVED**
