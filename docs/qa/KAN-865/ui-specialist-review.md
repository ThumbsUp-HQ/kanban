# UI Specialist Review - KAN-865

- **Ticket:** `KAN-865` (`[KB-REALTIME-CLIENT-OFFLINE-LATCH] Fix Realtime Client Stuck on Offline Banner (Unfiltered storage Listener, 4403 Latch With No SSE Fallback, No Online/Visibility Recovery, No Heartbeat Watchdog)`)
- **Reviewer:** `ux-architect` (Native Read-Only UI/UX Specialist Subagent)
- **Audit Scope:** Client state-machine UX honesty (`realtime.ts`, `context.tsx`), banner/chip rendering & ARIA live-region ergonomics (`RealtimeStatus.tsx`, `RealtimeStatus.css`), WCAG 2.2 AA Light/Dark contrast, `>= 44x44px` coarse-pointer/mobile touch targets, strict `CSP style-src 'self'` zero-inline-style compliance, and visual inspection of all 18 zero-mock Playwright PNGs across `1440x900`, `1024x768`, and `390x844` (Light and Dark).

---

## 1. UX State-Machine, Accessibility & CSS Token Verification

1. **Auth-Scoped `storage` Filtering & Singleton Navigation Continuity (`context.tsx`):**
   - `isAuthStorageKey` (`L38-55`) and `handleStorage` (`L376-397`) ignore non-auth `localStorage` writes (`kb_theme`, `kb_sidebar_collapsed`, `kb.drafts.v1`, etc.) so cross-tab UI preference or draft edits never close `/ws` or flash a false `Offline` chip. For auth-prefixed keys, `verifySessionAfterStorage` (`L297-338`) and `didControlledStorageChangeAuth` (`L57-88`) confirm actual principal/workspace/auth transitions before tearing down or reconnecting.
   - Layout-phase mount reference counting (`acquireProviderMount` in `useLayoutEffect` at `L223-225`, `releaseProviderMount` in `useEffect` at `L227-237`, plus `isNestedSameClient` context pass-through) prevents `ProjectRouteContainer` <-> `RootShellLayout` (`/admin/diagnostics`) route transitions from prematurely closing the shared singleton client.

2. **Automatic Recovery & Honest `Reconnecting...` vs `Offline` Messaging (`realtime.ts`, `RealtimeStatus.tsx`):**
   - `RealtimeClient` (`realtime.ts:141-168`, `L208-221`, `L366-393`) and `RealtimeProviderInner` (`context.tsx:398-425`) recover automatically on `online`, `visibilitychange` (`visible`), and healthy `/api/v1/auth/session` responses with jittered exponential backoff, while preserving `lastValidSessionRef` across transient session fetch errors.
   - `RealtimeStatus.tsx` (`L88-93`, `L154-158`) coerces `rawState === 'closed' && reconnectScheduled` to `'reconnecting'` and renders `Offline - changes will sync when reconnected` strictly when `state === 'closed' && !reconnectScheduled`. Permanent non-reconnecting `closed` (`authRevoked = true`) is reserved for explicit logout or genuine `4401` / `401` / `403` authentication revocation.

3. **`4403` / `1008` / Pre-Open `1006` Transport Fallback & Watchdogs (`realtime.ts`, `RealtimeStatus.tsx`):**
   - Close codes `4403` (origin mismatch), `1008` (policy rejection), and pre-open `1006` (handshake HTTP rejection) are separated from `4401` (`realtime.ts:449-473`), increment `failures` toward `WS_FAILURES_BEFORE_SSE = 3`, transition cleanly to `sse-fallback` (`/sse`), and surface actionable text via `.realtime-status-diagnostic` (`data-testid="realtime-status-diagnostic"`) while keeping the `KAN-600` dismissible chip (`data-testid="dismiss-sse-fallback-btn"`) intact.
   - Watchdogs are complete: 60-second heartbeat timeout (`WS_HEARTBEAT_TIMEOUT_MS = 60000`, `realtime.ts:714-731`), `EventSource.onerror` backoff/auth check (`L589-615`), and `try / catch` around `new WebSocket()` (`L482-498`) preventing stuck `connecting` states on CSP `SecurityError`.

4. **ARIA Live-Region Hygiene, WCAG 2.2 AA Contrast, `44x44px` Touch Targets & CSP:**
   - **Zero Screen-Reader Countdown Spam:** `ReconnectingChip` (`RealtimeStatus.tsx:66-77`) renders `<span>Reconnecting...</span>` alongside `{seconds > 0 && <span aria-hidden="true">{` ${String(seconds)}s`}</span>}`, preventing NVDA/VoiceOver from re-announcing every 1-second tick while keeping `role="status" aria-live="polite"` non-modal and non-focus-stealing.
   - **Light/Dark Contrast & Responsive Wrapping (`RealtimeStatus.css`):** `.realtime-status-chip` (`L1-21`) uses `background-color: var(--bg-surface-raised)`, `color: var(--fg-primary, var(--fg-secondary))`, `border: 1px solid var(--border-overlay, var(--border-subtle))`, `flex-wrap: wrap`, and `max-width: calc(100vw - 48px)` (`calc(100vw - 24px)` at `<= 767px`), ensuring crisp surface separation in Light Mode and `>= 4.5:1` text contrast in both Light and Dark themes for primary text and `.realtime-status-diagnostic` (`var(--fg-secondary)`).
   - **44x44px Coarse/Mobile Target:** `@media (max-width: 767px), (pointer: coarse)` (`RealtimeStatus.css:75-82`) expands `.realtime-status-dismiss` to `width: 44px; height: 44px; min-width: 44px; min-height: 44px;` with visible `:focus-visible` ring (`2px solid var(--focus-ring)`).
   - **Zero Inline Styles & Zero Em/En-Dashes:** Confirmed zero `style={{}}` attributes across all modified files and zero Unicode em-dashes or en-dashes (`check_no_dashes --all` exit `0`).

---

## 2. Multi-Viewport Visual Inspection (`docs/qa/KAN-865/screenshots/`)

All 18 zero-mock Playwright captures (`1440x900` desktop, `1024x768` tablet, `390x844` mobile across Light and Dark themes) were visually inspected:

- `01-offline-banner-{desktop,tablet,mobile}-{light,dark}.png`:
  - Bottom-left chip `Offline - changes will sync when reconnected` renders cleanly offset right of the expanded 256px sidebar on `1440x900` desktop (`left: var(--sidebar-w, 256px)`), anchored cleanly with `24px` margin on `1024x768` tablet and `12px` margin on `390x844` mobile, with sharp border definition in Light Mode and high-contrast legibility in Dark Mode, without blocking board interaction.
- `02-recovered-online-{desktop,tablet,mobile}-{light,dark}.png`:
  - Following simulated `online` recovery (and cross-tab non-auth `localStorage` writes), the status chip unmounts completely (`0` status chips visible) and the live Kanban board remains clean and unobstructed without any page reload across all 6 viewport/theme combinations.
- `03-sse-fallback-4403-{desktop,tablet,mobile}-{light,dark}.png`:
  - Displays `Live updates via fallback channel - WebSocket handshake rejected (1006): check Origin allowlist / reverse-proxy upgrade; falling back to SSE.` with clear visual hierarchy between primary status copy (`--fg-primary`) and secondary diagnostic text (`--fg-secondary`).
  - On `1440x900` and `1024x768`, the chip and `x` dismiss button align inline on a single clean row; on `390x844` mobile (`03-sse-fallback-4403-mobile-light.png` and `03-sse-fallback-4403-mobile-dark.png`), `flex-wrap: wrap` wraps the diagnostic text and `44x44px` dismiss button cleanly inside `calc(100vw - 24px)` with zero horizontal overflow or text clipping.

---

Verdict: APPROVED
