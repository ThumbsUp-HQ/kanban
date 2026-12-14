# UI & UX Specialist Gate Review - KAN-764 (`SEC-WEBAUTH-004`)

- **Ticket:** `KAN-764` (`[SEC-WEBAUTH-004][MEDIUM] Fail-Open useSessionGuard on Non-401/Network Errors, Non-Reactive kb:auth-unauthorized, and Stale Workspace Channel`, `CWE-636`)
- **Reviewed Commit (`main`):** `9558975bbb4ce60c03b7128a0e31eb7d4ee9d9d7` (`HEAD` `e2f0660e8027ac87528077d3446d6bb3a4795f50`)
- **Specialist Agent:** `ux-architect` (ArchitectUX - Native Read-Only Custom Subagent)
- **Gate Scope:** UI Specialist Gate (Fail-Closed Session Lifecycle UX, Reactive `kb:auth-unauthorized` / `kb:auth-logout` / `kb:workspace-switched` Transitions, Public/Onboarding/MFA/Story Continuity, Zero Inline `style={{}}` CSP Audit, and Multi-Viewport Light/Dark Ergonomics)
- **Verdict:** **APPROVED**

---

## 1. Artifacts & Visual Proof Audited Directly From Disk

1. `kanban/web/src/features/auth/useSessionGuard.ts` (lines `1-485`)
2. `kanban/web/src/app/AppShell.tsx` (lines `1-681`)
3. `kanban/web/src/app/Sidebar.tsx` (lines `1-2040`)
4. `kanban/web/src/features/auth/__tests__/SEC_WEBAUTH_004.test.tsx` (lines `1-956`)
5. `docs/qa/KAN-764/git-diff.patch`, `docs/qa/KAN-764/unit-test-results.txt`, `docs/qa/KAN-764/build-check.txt`, and `docs/qa/KAN-764/message-to-reality-checker.md`
6. All 6 Playwright PNG screenshots in `docs/qa/KAN-764/screenshots/` inspected visually via `read_file`:
   - `docs/qa/KAN-764/screenshots/01-desktop-light-authenticated-switcher.png` (`1440x900` Light)
   - `docs/qa/KAN-764/screenshots/02-desktop-dark-workspace-switched.png` (`1440x900` Dark)
   - `docs/qa/KAN-764/screenshots/03-desktop-light-fail-closed-login-redirect.png` (`1440x900` Light)
   - `docs/qa/KAN-764/screenshots/04-tablet-authenticated-shell.png` (`1024x768`)
   - `docs/qa/KAN-764/screenshots/05-mobile-authenticated-shell.png` (`390x844`)
   - `docs/qa/KAN-764/screenshots/06-mobile-fail-closed-login-redirect.png` (`390x844`)

---

## 2. Session Guard, Auth Event Reactivity & Workspace Channel UX Audit

### 2.1 Fail-Closed Redirect on Non-2xx `/api/v1/auth/session` & Network Failures
- **Deterministic Fail-Closed State Transition (`kanban/web/src/features/auth/useSessionGuard.ts:287-306, 348-354, 402-411`):**
  - `failClosedToLogin()` wipes `cachedVerifiedSession`, clears in-memory CSRF (`setCsrfToken(null)`), sets `SessionGuardState` to `{ status: 'redirecting', initialized: true, authenticated: false, ... }` (immediately unmounting protected `AppShell` children behind `<div data-testid="app-shell-auth-loading">` at `AppShell.tsx:526-532`), dispatches `kb:auth-logout`, and navigates with `{ replace: true }` to `buildLoginRedirectTarget(pathname, searchRef.current)` (`lines 85-91`, preserving deep-link `?next=...` while scrubbing `user_code` at `line 155` and omitting redundant `?next=` on `/`).
  - Any non-2xx `/api/v1/auth/session` response (`401`, `403`, `500`, `503`, and `404` in production) and any non-aborted network/JSON error (`TypeError('Failed to fetch')`) now deterministically fail closed to `/login?next=...` instead of leaving `AppShell` mounted on stale `cachedVerifiedSession` state.
  - `AbortError` request cancellations (`isSignalAborted` / `isAbortError`, `lines 93-105, 316, 322, 344, 357, 403-408`) are cleanly ignored so rapid route transitions or unmounts never trigger false login redirects.

### 2.2 Reactive Mid-Session `kb:auth-unauthorized` & `kb:auth-logout` Teardown
- **Live Mounted Shell Invalidation (`useSessionGuard.ts:68-83, 421-455, 467-481`):**
  - `useSessionGuard` binds in-hook `window` listeners for `kb:auth-unauthorized` and `kb:auth-logout` on protected routes.
  - Mid-session `401` API responses (`kb:auth-unauthorized`) or explicit logout events (`kb:auth-logout`) immediately mark `authInvalidatedRef.current = true`, abort any in-flight verification `AbortController` (preventing late `200` responses from resurrecting auth state), clear `cachedVerifiedSession`, tear down protected `AppShell` views and realtime subscriptions, and redirect to `/login?next=...`.
  - `dispatchInternalAuthLogout(reason)` (`lines 71-83`) tags internal `'setup'` and `'mfa'` transitions so `handleAuthInvalidation` (`lines 423-449`) preserves `/setup` first-boot onboarding (`initialized: false`) and MFA step-up challenge redirects (`mfaPending: true`) without self-clobbering.

### 2.3 Reactive `kb:workspace-switched` Realtime Subscription Rotation
- **End-to-End Workspace Switch Alignment (`Sidebar.tsx:335-338, 409-456`, `useSessionGuard.ts:457-463`, `AppShell.tsx:208-216`):**
  - `Sidebar.handleSwitchWorkspace` resolves canonical `{ workspaceId, workspaceSlug }` from the `POST /api/v1/workspaces/${targetId}/switch` response and refreshed workspace list (supporting both UUID and slug identifiers at `line 423`) and dispatches `kb:workspace-switched`.
  - `useSessionGuard` listens for `kb:workspace-switched` (`lines 457-463, 470`), invalidates `cachedVerifiedSession`, and re-runs `startVerification()` so `sessionGuard.workspaceId` updates reactively even when `pathname` stays at `'/'`.
  - `AppShell` memoizes `subscriptionChannels` on `[isAuthReady, activeProjectKey, projectId, sessionGuard.workspaceId]` (`lines 208-216`), cleanly unsubscribing `workspace:<oldId>` and subscribing `workspace:<newId>`.

### 2.4 Public, First-Boot `/setup`, MFA Challenge & `VITE_ENABLE_STORY=1` Continuity
- **Zero Disruption to Public & Dev Harness Flows (`useSessionGuard.ts:49-64, 167-180, 250-261, 283-285`):**
  - `/login`, `/setup`, `/activate`, `/oauth/device`, `/docs`, `/help`, `/share` (`/share/:token` anonymous share viewing), and `VITE_ENABLE_STORY=1` / `DEV` `/__dev/*` routes bypass protected session redirection and do not attach protected auth-invalidation redirects.
  - Unmocked offline component unit tests in `NODE_ENV=test` retain graceful fallback via `isTestStubResponse` and `isUnmockedTestFetchError` (`lines 107-133`) while real simulated HTTP `500`/`503` and `TypeError('Failed to fetch')` failures are still verified fail-closed in `SEC_WEBAUTH_004.test.tsx`.

---

## 3. CSS Architecture, Zero Inline `style={{}}` & Multi-Viewport Visual Audit

- **Zero Inline `style={{}}` Attributes:** Audited `useSessionGuard.ts` (`485` lines), `AppShell.tsx` (`681` lines), and `Sidebar.tsx` (`2040` lines) and confirmed **zero** inline `style=` JSX attributes across all three modules, preserving strict `style-src 'self'` CSP compliance.
- **Multi-Viewport & Light/Dark Theme Visual Proof (`docs/qa/KAN-764/screenshots/`):**
  1. **Desktop Light Authenticated Switcher (`1440x900` - `01-desktop-light-authenticated-switcher.png`):**
     - `AppShell` renders `Alpha Engineering / Workspace Home` with crisp 256px `Sidebar` rail, flush 52px `Topbar`, open in-place workspace switcher combobox (`Alpha Engineering` `alpha` active checkmark, `Beta Security Ops` `beta`, `Workspace Settings`, `+ Create New Workspace`, `Shortcut: Shift+W`), and pinned `Alpha Engineering Settings` footer with balanced whitespace and zero clipping.
  2. **Desktop Dark Post-Switch State (`1440x900` - `02-desktop-dark-workspace-switched.png`):**
     - Verifies switching workspaces while remaining on `/`: `Sidebar` header, `Topbar` breadcrumb (`Beta Security Ops / Workspace Home`), and pinned footer (`Beta Security Ops Settings`) all update cohesively in dark theme (`[data-theme="dark"]` tokens, high-contrast text and active `Home` nav state) alongside the rotated `workspace:ws-beta` realtime channel.
  3. **Desktop Light Fail-Closed Login Redirect (`1440x900` - `03-desktop-light-fail-closed-login-redirect.png`):**
     - Verifies immediate teardown of `AppShell` on `kb:auth-unauthorized` into the clean centered `Kanban Workspace Sign-in` card (`Sign in with Passkey` primary action and collapsible `Sign in with Local Admin + Passkey / TOTP` card) with zero lingering protected shell elements.
  4. **Tablet Authenticated Shell (`1024x768` - `04-tablet-authenticated-shell.png`):**
     - Navigation sidebar collapses cleanly behind the `Topbar` hamburger button, maintaining uncluttered breadcrumb, circular `+` quick-create button, `System Search Ctrl+K`, and `+ Create Project` layout without horizontal overflow.
  5. **Mobile Authenticated Shell & Fail-Closed Login Redirect (`390x844` - `05-mobile-authenticated-shell.png` & `06-mobile-fail-closed-login-redirect.png`):**
     - On `390x844`, `Workspace Home` stacks `+ Create Project` cleanly under the lead copy with touch-friendly topbar controls (`+`, search, notifications, `AO` avatar) and zero horizontal scrollbar; upon `kb:auth-unauthorized`, `06-mobile-fail-closed-login-redirect.png` renders the responsive `Kanban Workspace Sign-in` card with comfortable viewport padding and legible multi-line wrapping.

---

## 4. Test Coverage & Static Build Gate Verification

- **Unit & Non-Regression Tests (`docs/qa/KAN-764/unit-test-results.txt`):**
  - `5` test suites (`SEC_WEBAUTH_004.test.tsx`, `useSessionGuard.test.tsx`, `SEC_WEBAUTH_003.test.tsx`, `AppShell.test.tsx`, `Sidebar.test.tsx`), `92 passed (92)` in `13.56s`.
  - V8 coverage across touched modules: **`99.04%` Statements / `95.75%` Branches / `97.14%` Functions / `99.44%` Lines** (`useSessionGuard.ts`: `99.41%` Stmts / `96.75%` Branch; `AppShell.tsx`: `100%` Stmts / `98.85%` Branch; `Sidebar.tsx`: `98.54%` Stmts / `94.19%` Branch), exceeding the `>=95%` threshold.
- **Static & Build Gates (`docs/qa/KAN-764/build-check.txt`):**
  - `tsc -b --noEmit`, `eslint . --max-warnings 0`, `check:api`, `vite build`, and `scripts.check_no_dashes --all` all passed with `0` errors and `0` warnings.

---

## 5. Gate Decision

**Verdict: `APPROVED`**

Commit `9558975bbb4ce60c03b7128a0e31eb7d4ee9d9d7` (`HEAD` `e2f0660e8027ac87528077d3446d6bb3a4795f50`) closes `SEC-WEBAUTH-004` (`CWE-636`) fail-closed across `useSessionGuard.ts`, `AppShell.tsx`, and `Sidebar.tsx` while preserving `/setup`, MFA step-up, `/share/:token`, and `VITE_ENABLE_STORY=1` flows, maintaining zero inline `style={{}}` attributes, demonstrating clean Light/Dark responsive ergonomics across `1440x900`, `1024x768`, and `390x844`, and achieving `99.04%` statement / `95.75%` branch coverage.
