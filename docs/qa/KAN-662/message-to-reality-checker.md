# Reality-Checker Forensic Orientation - KAN-662 (`SEC-WEBAUTH-003`)

**Ticket:** `KAN-662` (`[SEC-WEBAUTH-003][HIGH] Unauthenticated Production Access to /__dev/* Stories and Full AppShell via Unconditional Route & PUBLIC_PATH_PREFIXES`)
**Branch:** `fix/KAN-662-session-guard-route-hardening` (stacked cleanly on `fix/KAN-661-device-activate-phishing` at `444959c1`)

## Summary of Additive Hardening Changes

1. **Story-Mode Gate Leaf & Route Registration (`kanban/web/src/config/storyMode.ts`, `App.tsx`, `routes.tsx`):**
   - Extracted pure helper `isStoryEnabled(devMode, storyEnv)` into `kanban/web/src/config/storyMode.ts` and re-exported from `kanban/web/src/App.tsx` (eliminating circular imports while preserving existing exports).
   - Replaced unconditional `'__dev/*'` registration inside `RootShellLayout` with `buildAppRoutes(storyEnabled)` in `kanban/web/src/app/routes.tsx`, registering `'__dev/*'` top-level only when `storyEnabled === true` (and passing `isEnabled` from `App.tsx` to `createAppRouter`).
   - Hardened `DevStoryRoute` to fail closed to `<NotFoundView />` whenever `isStoryEnabled(import.meta.env.DEV, import.meta.env.VITE_ENABLE_STORY)` is `false`.

2. **Dynamic Removal of `/__dev` from Public Path Lists (`useSessionGuard.ts`, `AuthContext.tsx`):**
   - Removed `'/__dev'` from unconditional `PUBLIC_PATH_PREFIXES` in both `kanban/web/src/features/auth/useSessionGuard.ts` and `kanban/web/src/features/auth/AuthContext.tsx`.
   - Updated `isPublicPath` and `isPublicAuthPath` to match `'/__dev'` and `'/__dev/*'` strictly when `isStoryEnabled(import.meta.env.DEV, import.meta.env.VITE_ENABLE_STORY)` is `true` (exact segment matching so lookalikes like `'/__dev-evil'` never match).

3. **Strict Explicit Authentication Check in AppShell (`kanban/web/src/app/AppShell.tsx`, `useSessionGuard.ts`):**
   - Hardened `AppShell.tsx` `isAuthReady` check from `sessionGuard.authenticated !== false` to `sessionGuard.authenticated === true`, ensuring unverified `authenticated: null` states never render authenticated shell chrome or trigger workspace queries/subscriptions.
   - Kept `useSessionGuard` public/disabled states returning `authenticated: null` (never granting `AppShell` access) while protected routes in browser mode start as `{ status: 'checking', authenticated: null }` until `/api/v1/auth/session` verifies `authenticated: true` (preserving offline `NODE_ENV === 'test'` fallback for unmocked protected unit tests).

## Forensic Evidence Map

| Requirement | Code Location | Test / Visual Proof |
| :--- | :--- | :--- |
| Gate `__dev/*` behind `isStoryEnabled` | `storyMode.ts`, `App.tsx`, `routes.tsx` (`buildAppRoutes`, `DevStoryRoute`) | `SEC_WEBAUTH_003.test.tsx` (Tests 1, 2b, 2c, 2d, 2f, 3), `02-authenticated-notfound-fallback-*.png` |
| Remove `/__dev` from `PUBLIC_PATH_PREFIXES` in prod | `useSessionGuard.ts` (`isPublicPath`), `AuthContext.tsx` (`isPublicAuthPath`) | `SEC_WEBAUTH_003.test.tsx` (Tests 2a, 4), `useSessionGuard.test.tsx`, `AuthContext.test.tsx` |
| Enforce `sessionGuard.authenticated === true` in `AppShell` | `AppShell.tsx` (`isAuthReady`), `useSessionGuard.ts` | `SEC_WEBAUTH_003.test.tsx` (Tests 1, 2e), `AppShell.test.tsx`, `01-prod-dev-route-blocked-*.png` |
| Preserved dev / `VITE_ENABLE_STORY=1` stories & public routes | `routes.tsx`, `useSessionGuard.ts`, `App.tsx` | `SEC_WEBAUTH_003.test.tsx` (Test 3), `App.test.tsx`, `routesEdgeCoverage.test.tsx` |
| Build, lint, types, API schema, ASCII hyphens | `docs/qa/KAN-662/build-check.txt` | `tsc`, `eslint --max-warnings 0`, `check:api`, `vite build`, `check_no_dashes --all` exit `0` |

## Proof Artifacts

- `docs/qa/KAN-662/unit-test-results.txt` - Unedited Vitest + full package coverage run proving `>=95%` coverage across all touched modules (`storyMode.ts`, `App.tsx`, `useSessionGuard.ts`, `AuthContext.tsx`, `AppShell.tsx`, `routes.tsx`).
- `docs/qa/KAN-662/coverage-report.txt` - Extracted Vitest coverage table across touched files.
- `docs/qa/KAN-662/static-gates.txt` & `docs/qa/KAN-662/build-check.txt` - Full static gate and Vite build verification (`0` warnings/errors).
- `docs/qa/KAN-662/git-diff.patch` - Unified diff against `fix/KAN-661-device-activate-phishing` (`444959c1`).
- `docs/qa/KAN-662/changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
