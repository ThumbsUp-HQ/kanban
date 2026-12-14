## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/src/App.tsx` | `L8-L13, L60-L68, L85-L93` | Primary Source |
| `kanban/web/src/api/realtime.test.ts` | `L92-L101, L555-L561, L607-L613` | Test |
| `kanban/web/src/api/realtime.ts` | `L136-L146, L153-L168, L176-L186` | Primary Source |
| `kanban/web/src/app/routes.tsx` | `L58-L64, L2274-L2304, L2487-L2497` | Primary Source |
| `kanban/web/src/realtime/__tests__/SEC_WEBAUTH_005.test.tsx` | `L1-L734` | Test |
| `kanban/web/src/realtime/context.tsx` | `L8-L25, L36-L89, L105-L131, L141-L184, L204-L252` | Primary Source |

---
# Verification Proof Packet: KAN-765 (SEC-WEBAUTH-005)

Ticket: KAN-765 - [SEC-WEBAUTH-005][MEDIUM] Router-Blind RealtimeProvider Breaks /share/:token Isolation, Fails Open on Null Session, and Exposes window.__kanbanRealtimeClient (CWE-200)
Branch: fix/KAN-765-sec

## Hardened Behavior Summary

1. Router-Scoped `RealtimeProvider` (`kanban/web/src/App.tsx`, `kanban/web/src/app/routes.tsx`, `kanban/web/src/realtime/context.tsx`):
   - Removed global `<RealtimeProvider>` wrappers from `kanban/web/src/App.tsx` (both `/__dev/drawer` and the top-level `<RouterProvider>` shell).
   - Scoped `<RealtimeProvider>` strictly inside authenticated shell route containers (`ProjectRouteContainer` and `RootShellLayout` in `kanban/web/src/app/routes.tsx`) so all authenticated workspace and project routes retain live WebSocket/SSE connectivity, while public/anonymous routes (`/share/:token`, `/login`, `/setup`, `/oauth/device`, `/activate`, `/docs`, `/help`, `/__dev/*`) never mount or keep `RealtimeProvider` alive across direct loads or in-SPA navigation.
   - Hardened `isPublicAuthRoute()` (`kanban/web/src/realtime/context.tsx:40-65`) to cover `/login`, `/setup`, `/activate`, `/oauth/device`, `/share`, `/docs`, `/help`, and `/__dev` (stripping query/hash fragments), added reactive router (`useLocation().pathname` via `RealtimeProviderRouted`) and standalone (`popstate` via `RealtimeProviderStatic`) route tracking, and added unmount cleanup (`client.setSession(null, { autoConnect: false })` + `client.close()`).

2. Dev/Story Gating of `window.__kanbanRealtimeClient` (`kanban/web/src/realtime/context.tsx:80-83,143-161`):
   - Gated `window.__kanbanRealtimeClient` behind `isStoryEnabled(import.meta.env.DEV, import.meta.env.VITE_ENABLE_STORY)` AND `!isPublicRoute`, ensuring production builds (`DEV=false`, `VITE_ENABLE_STORY` unset) never expose `window.__kanbanRealtimeClient`, actively delete matching stale references, and clean up on unmount while preserving Playwright E2E/story compatibility (`VITE_ENABLE_STORY=1`).

3. Fail-Closed `RealtimeClient.isSessionAllowed()` (`kanban/web/src/api/realtime.ts:139-184`):
   - Changed `RealtimeClient.isSessionAllowed()` so `this.session === null` returns `false` (`this.session !== null && this.session.authenticated === true && this.session.mfa_pending !== true`).
   - Added `{ autoConnect?: boolean }` option to `setSession()` (default `true` for direct callers, `false` from `RealtimeProvider` where `autoConnect` is managed explicitly) so `connect()` and `reconnect()` fail closed when `session === null` or `mfa_pending === true`.
   - Updated legacy low-level WebSocket framing tests in `kanban/web/src/api/realtime.test.ts` to pass explicit authenticated sessions when testing socket framing.

## Test & Static Verification Evidence

- Targeted Vitest + V8 Coverage (`docs/qa/KAN-765/unit-test-results.txt`): 8 test files, 155/155 tests passing (`SEC_WEBAUTH_005.test.tsx`, `realtime/index.test.tsx`, `api/realtime.test.ts`, `App.test.tsx`, `SEC_WEBAUTH_003.test.tsx`, `SEC_WEBAUTH_004.test.tsx`, `PublicShareShellRoute.test.tsx`, `routes.test.tsx`).
- Coverage across target files:
  - `src/App.tsx`: 100% stmts / 100% branch / 100% funcs / 100% lines
  - `src/api/realtime.ts`: 99.41% stmts / 96.34% branch / 100% funcs / 99.41% lines
  - `src/realtime/context.tsx`: 100% stmts / 98.61% branch / 100% funcs / 100% lines
  - Combined: 99.58% stmts / 97.06% branch / 100% funcs / 99.57% lines
- Full `kanban/web` Vitest regression suite: 331/331 test files, 5,105/5,105 tests passing (`pnpm --dir kanban/web test:unit --run`).
- Build & static gates (`docs/qa/KAN-765/build-check.txt`): `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint` (`--max-warnings 0`), `pnpm --dir kanban/web check:api`, `pnpm --dir kanban/web build`, and `uv run python -m scripts.check_no_dashes --all` all exited 0.
- Playwright Chromium multi-viewport visual & runtime isolation proof (`docs/qa/KAN-765/screenshots/`, production build with `VITE_ENABLE_STORY` unset):
  - `01-desktop-light-authenticated-board.png` (`1440x900` Light: authenticated board `/ws` active, `window.__kanbanRealtimeClient === undefined`)
  - `02-desktop-light-isolated-share.png` (`1440x900` Light: in-SPA transition to `/share/tok-public-765` with 0 new `/ws` and 0 `/api/v1/auth/session` calls)
  - `01-desktop-dark-authenticated-board.png` (`1440x900` Dark: authenticated board `/ws` active, `window.__kanbanRealtimeClient === undefined`)
  - `02-desktop-dark-isolated-share.png` (`1440x900` Dark: in-SPA transition to `/share/tok-public-765` with 0 new `/ws` and 0 `/api/v1/auth/session` calls)
  - `01-tablet-authenticated-board.png` (`1024x768` Light: authenticated board)
  - `02-tablet-isolated-share.png` (`1024x768` Light: isolated `/share/tok-public-765`)
  - `01-mobile-authenticated-board.png` (`390x844` Light: authenticated board)
  - `02-mobile-isolated-share.png` (`390x844` Light: isolated `/share/tok-public-765`)
