## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/src/app/AppShell.tsx` | `L6-L12, L205-L219` | Primary Source |
| `kanban/web/src/app/Sidebar.tsx` | `L332-L341, L406-L426, L433-L457` | Primary Source |
| `kanban/web/src/app/__tests__/SEC_WEBAUTH_003.test.tsx` | `L363-L369, L383-L389` | Test |
| `kanban/web/src/features/auth/__tests__/SEC_WEBAUTH_004.test.tsx` | `L1-L956` | Test |
| `kanban/web/src/features/auth/useSessionGuard.test.tsx` | `L400-L416` | Test |
| `kanban/web/src/features/auth/useSessionGuard.ts` | `L65-L137, L236-L243, L276-L335, L341-L483` | Primary Source |

---
# Verification Proof Packet: KAN-764 (SEC-WEBAUTH-004)

Ticket: KAN-764 - [SEC-WEBAUTH-004][MEDIUM] Fail-Open useSessionGuard on Non-401/Network Errors, Non-Reactive kb:auth-unauthorized, and Stale Workspace Channel (CWE-636)
Branch: fix/KAN-764-sec

## Hardened Behavior Summary

1. Reactive `kb:auth-unauthorized` and `kb:auth-logout` handling (`kanban/web/src/features/auth/useSessionGuard.ts`):
   - Bound in-hook `window` event listeners for `kb:auth-unauthorized` and `kb:auth-logout` on protected routes.
   - Clears `cachedVerifiedSession`, aborts any in-flight `verifySession` `AbortController`, transitions `SessionGuardState.status` to `'redirecting'` (`authenticated: false`), and navigates via `navFn(buildLoginRedirectTarget(pathname, searchRef.current), { replace: true })` preserving `?next=...` consistently with 401 handling.
   - Prevents self-clobbering during internal `/setup` and `mfa_pending` `kb:auth-logout` dispatches via `dispatchInternalAuthLogout`.

2. Fail-closed verification on non-2xx HTTP errors and non-aborted network exceptions (`kanban/web/src/features/auth/useSessionGuard.ts`):
   - Any non-2xx `/api/v1/auth/session` response (`401`, `403`, `500`, `503`, and `404` in production) clears `cachedVerifiedSession` and transitions fail-closed to `'redirecting'` + `/login` instead of leaving `AppShell` mounted as `'authenticated'`.
   - Non-aborted network exceptions (such as `TypeError('Failed to fetch')`) and malformed JSON errors fail closed to `'redirecting'` + `/login`, while `AbortError` cancellations and unmocked test stubs in `NODE_ENV=test` do not falsely redirect.

3. Reactive `kb:workspace-switched` re-verification and workspace realtime channel refresh (`kanban/web/src/app/Sidebar.tsx`, `kanban/web/src/features/auth/useSessionGuard.ts`, `kanban/web/src/app/AppShell.tsx`):
   - `Sidebar.handleSwitchWorkspace` dispatches `kb:workspace-switched` with `{ detail: { workspaceId, workspaceSlug } }`.
   - `useSessionGuard` listens for `kb:workspace-switched`, invalidates `cachedVerifiedSession`, and re-runs `verifySession()` so `sessionGuard.workspaceId` updates reactively even when `pathname` remains `'/'`.
   - `AppShell` memoizes `subscriptionChannels` on `[isAuthReady, activeProjectKey, projectId, sessionGuard.workspaceId]`, unsubscribing from `workspace:${oldWorkspaceId}` and subscribing to `workspace:${newWorkspaceId}`.

## Test & Static Verification Evidence

- Feature & regression tests (`docs/qa/KAN-764/unit-test-results.txt`): 5 test files, 92/92 tests passing (`SEC_WEBAUTH_004.test.tsx`, `useSessionGuard.test.tsx`, `AppShell.test.tsx`, `Sidebar.test.tsx`, `SEC_WEBAUTH_003.test.tsx`).
- Coverage: `useSessionGuard.ts` 99.41% stmts / 96.75% branch / 100% funcs / 99.40% lines; `AppShell.tsx` 100% stmts / 98.85% branch; `Sidebar.tsx` 98.54% stmts / 94.19% branch; combined 99.04% stmts / 95.75% branch.
- Build & static checks (`docs/qa/KAN-764/build-check.txt`): `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `pnpm --dir kanban/web check:api`, `pnpm --dir kanban/web build`, and `uv run python -m scripts.check_no_dashes --all` all exited 0.
- Playwright Chromium multi-viewport visual proof (`docs/qa/KAN-764/screenshots/`):
  - `01-desktop-light-authenticated-switcher.png` (1440x900 Light)
  - `02-desktop-dark-workspace-switched.png` (1440x900 Dark, verified channel switch to `workspace:ws-beta` while staying on `/`)
  - `03-desktop-light-fail-closed-login-redirect.png` (1440x900 Light, fail-closed redirect to `/login` on `kb:auth-unauthorized`)
  - `04-tablet-authenticated-shell.png` (1024x768)
  - `05-mobile-authenticated-shell.png` (390x844)
  - `06-mobile-fail-closed-login-redirect.png` (390x844, fail-closed redirect to `/login` on `kb:auth-unauthorized`)
