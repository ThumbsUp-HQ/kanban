# Verification Proof Packet - KAN-865

**Ticket:** KAN-865 (`[KB-REALTIME-CLIENT-OFFLINE-LATCH] Fix Realtime Client Stuck on Offline Banner (Unfiltered storage Listener, 4403 Latch With No SSE Fallback, No Online/Visibility Recovery, No Heartbeat Watchdog)`)
**Branch:** `feat/KAN-865`

## 1. Summary of Implemented Fixes

1. **Filtered `storage` Event Listener ([context.tsx](file:///kanban/web/src/realtime/context.tsx)):**
   - Added `isAuthStorageKey(key)` so `storage` events for unrelated `localStorage` keys (`kb_theme`, `kb_sidebar_collapsed`, `kb.drafts.v1`, `kb_favorite_issues`, `kb_passkey_preferred`, etc.) are ignored without invalidating queries or closing the socket.
   - Auth-related storage keys (`kb_auth*`, `kb.auth*`, `kb:auth*`, `kb_logout*`, `kb_session*`, or `event.key === null`) verify against `/api/v1/auth/session` (or controlled `propSession` diff) that authentication/principal/workspace state actually changed before closing or reconnecting the client.

2. **Recoverable `closed` State & Transient Session Resilience ([realtime.ts](file:///kanban/web/src/api/realtime.ts), [context.tsx](file:///kanban/web/src/realtime/context.tsx)):**
   - Added automatic recovery on `window` `online`, `document` `visibilitychange` (`visibilityState === 'visible'`), and healthy `/api/v1/auth/session` query results using capped exponential backoff and full jitter (`backoffDelay`).
   - Reserved permanent non-reconnecting `closed` (`authRevoked = true`) strictly for explicit logout (`setSession(null)` / disallowed session) or genuine `4401` / `401`/`403` authentication revocation.
   - Preserved valid active sessions across transient HTTP `5xx` or network errors on `/api/v1/auth/session` while continuing to fail closed if no prior valid session existed.

3. **`4403` / `1008` & Pre-Open `1006` Transport Failure Handling ([realtime.ts](file:///kanban/web/src/api/realtime.ts), [RealtimeStatus.tsx](file:///kanban/web/src/api/RealtimeStatus.tsx)):**
   - Separated WebSocket close codes `4403` (origin mismatch) and `1008` (policy rejection) from `4401`: both now log actionable `console.warn` diagnostics, increment `failures` toward `WS_FAILURES_BEFORE_SSE = 3`, transition through `reconnecting` with backoff, and fall back cleanly to `/sse` (`sse-fallback`) with `lastDiagnostic` surfaced in `RealtimeStatus`.
   - Also surfaced actionable diagnostics when a WebSocket handshake closes with `1006` prior to `onopen` (matching Chromium's RFC 6455 behavior when the server rejects `/ws` pre-accept with HTTP 403).

4. **Heartbeat Watchdog, SSE `onerror` & CSP `SecurityError` Guards ([realtime.ts](file:///kanban/web/src/api/realtime.ts)):**
   - Added a 60-second client-side heartbeat watchdog (`WS_HEARTBEAT_TIMEOUT_MS = 60000`) on `open` WebSockets, reset on every received frame (`socket.onmessage`), triggering socket teardown and reconnect on 60s of silence.
   - Attached `source.onerror` in `startSseFallback()` so a failing `/sse` stream closes the broken `EventSource` and transitions to `reconnecting` (with backoff + jitter), or permanent `closed` on auth failure (`401`/`403` or `readyState === 2` confirmed unauthenticated).
   - Wrapped `new WebSocket(...)` in `openWebSocket()` and `probeWebSocket()` in `try / catch` so synchronous CSP `SecurityError` exceptions transition cleanly through backoff to `/sse` fallback instead of stalling in `connecting`.

5. **Reference-Counted Singleton Across `RealtimeProvider` Swaps ([context.tsx](file:///kanban/web/src/realtime/context.tsx)):**
   - Added synchronous layout-phase reference counting (`acquireProviderMount` in `useLayoutEffect`, `releaseProviderMount` in `useEffect` cleanup) and nested context pass-through over the shared `RealtimeClient` singleton so navigating between `ProjectRouteContainer` and `RootShellLayout` (`/admin/diagnostics`, `/settings/*`) never calls `setSession(null)` + `close()` mid-navigation, while navigating to `/share/:token` or `/login` immediately tears down when the count reaches zero.

6. **Honest Status Banner & Mobile/Light Contrast ([RealtimeStatus.tsx](file:///kanban/web/src/api/RealtimeStatus.tsx), [RealtimeStatus.css](file:///kanban/web/src/api/RealtimeStatus.css)):**
   - Preserved the dismissible `Live updates via fallback channel` chip from `KAN-600` and surfaced `diagnostic` details when present.
   - Enforced showing `Offline - changes will sync when reconnected` only when `state === 'closed'` with `!reconnectScheduled`, showing `Reconnecting...` whenever backoff/recovery is scheduled, wrapping the 1s counter in `<span aria-hidden="true">`, adding crisp Light Mode chip border contrast, and ensuring `>= 44x44px` coarse/mobile dismiss targets.

## 2. Automated Verification, Coverage & Build Results

- **Unit Tests & Coverage (`docs/qa/KAN-865/unit-test-results.txt`):**
  - 9 / 9 test files passed, **161 / 161 tests passed**:
    - `src/api/__tests__/realtime.test.ts` (8/8)
    - `src/api/realtime.test.ts` (49/49)
    - `src/api/__tests__/RealtimeStatus.test.tsx` (3/3)
    - `src/api/RealtimeStatus.test.tsx` (10/10)
    - `src/realtime/__tests__/context.test.tsx` (5/5)
    - `src/realtime/index.test.tsx` (21/21)
    - `src/realtime/__tests__/SEC_WEBAUTH_005.test.tsx` (9/9)
    - `src/app/routes.test.tsx` (42/42)
    - `src/features/notifications/NotificationsBell.test.tsx` (14/14)
  - V8 Coverage across owned source files: **99.00% Statements, 95.02% Branches, 100% Functions, 98.99% Lines** (`RealtimeStatus.tsx`: 100% Stmts / 95.34% Branch / 100% Funcs / 100% Lines; `realtime.ts`: 98.68% Stmts / 95.09% Branch / 100% Funcs / 98.68% Lines; `context.tsx`: 99.57% Stmts / 94.81% Branch / 100% Funcs / 99.55% Lines).
- **Typecheck, Lint, Production Build & Dash Gate (`docs/qa/KAN-865/build-check.txt`):**
  - `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`): exit 0
  - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`): exit 0
  - `pnpm --dir kanban/web build` (`vite build`): exit 0
  - `uv run python -m scripts.check_no_dashes --all`: exit 0
  - `uv run python scripts/ci/secret_scan_gate.py --staged`: exit 0

## 3. Zero-Mock Multi-Viewport Playwright Proofs (`docs/qa/KAN-865/screenshots/`)

Captured against a live local FastAPI + PostgreSQL 16 server serving the built `kanban/web/dist` bundle (zero `page.route()` mocks, zero CSP violations, zero page errors, zero horizontal overflow across all 6 viewport/theme combinations):
- `01-offline-banner-{desktop,tablet,mobile}-{light,dark}.png`: Live board (`1440x900`, `1024x768`, `390x844`, Light & Dark) after verifying cross-tab `localStorage` writes (`kb_theme`, `kb_sidebar_collapsed`, `kb.drafts.v1`) leave `/ws` open (`chipAfterStorage: 0`), then toggling offline to show `Offline - changes will sync when reconnected`.
- `02-recovered-online-{desktop,tablet,mobile}-{light,dark}.png`: Automatic recovery to `open` (zero status chips) after toggling online without any page reload.
- `03-sse-fallback-4403-{desktop,tablet,mobile}-{light,dark}.png`: Real server origin rejection on `127.0.0.2` falling back cleanly to live `/sse` (`Live updates via fallback channel` + handshake diagnostic + `>= 44x44px` mobile dismiss button).
- `api-specialist-review.md`: `N/A - Non-API Frontend Client UX Ticket`.
- `ui-specialist-review.md`: Attached and `APPROVED` (`ux-architect`).
