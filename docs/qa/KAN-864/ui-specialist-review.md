# UI Specialist Review: KAN-864

- **Ticket:** `KAN-864` (`[KB-REALTIME-PIPELINE-RELAY-AND-DIAGNOSTICS] Fix Silent Outbox Relay Failure, Make Diagnostics Realtime Panel Truthful (Hardcoded Running/Active Badges, RLS-Zeroed Pending Counts)`)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Audit Scope:** Modified Diagnostics Studio UI, CSS layout/token rules, realtime client subscription/SSE parity, and all 8 zero-mock Playwright visual proof screenshots (`AdminDiagnosticsStudio.tsx`, `AdminDiagnosticsStudio.css`, `kanban/web/src/api/realtime.ts`, `docs/qa/KAN-864/git-diff.patch`, and `docs/qa/KAN-864/screenshots/*.png`).

---

## 1. Architectural, UX & Accessibility Verification

### 1.1 Elimination of Hardcoded Status Badges & Truthful Client-vs-Server Telemetry
- **Top Summary Strip (`summary-card-realtime`):**
  - Removed hardcoded `WS Open` badge and replaced it with `formatTabRealtimeBadge(useRealtimeLiveState())` (`data-testid="summary-realtime-badge"`), mapping the viewing tab's actual transport state to semantic pills: `WS Open` (`admin-diag-badge--ok`), `SSE Fallback` (`admin-diag-badge--warn`), `Reconnecting` / `Connecting` (`admin-diag-badge--warn`), and `Closed` (`admin-diag-badge--danger`).
  - Relabeled `Active Conns` to `<N> Server-wide connections` and surfaced live summary footer telemetry (`Hub: Running|Stopped | Relay: Active|Stopped | Pending Outbox: <N>`).
- **`Realtime Hub` Card (`realtime-hub-card`):**
  - Replaced hardcoded `Running` pill with live `diag?.realtime.hub_running ? 'Running' : 'Stopped'` (`admin-diag-badge--ok` vs `admin-diag-badge--danger`).
  - Added dedicated `Your connection` row (`data-testid="your-connection-state"`) displaying the browser tab's live `useRealtimeLiveState()` alongside `Server-wide connections` (`data-testid="server-wide-connections"`), eliminating operator confusion between local browser socket state and aggregate server connection counts.
- **`Outbox Relay & Broker` Card (`outbox-relay-card`):**
  - Replaced hardcoded `Active` pill with truthful three-state semantics driven by `diag?.realtime.outbox_relay_running` and `diag?.realtime.last_error`: `Active` (`admin-diag-badge--ok`), `Unhealthy` (`admin-diag-badge--danger` when stopped with a recorded exception), or `Stopped` (`admin-diag-badge--danger`).
  - Added `Oldest Pending Age` (`data-testid="outbox-oldest-age"`, formatted to `0.1s` precision or `None` when empty) alongside truthful cross-workspace `Pending Events` (`data-testid="outbox-pending-count"`), `Dead Letter Events`, and conditional `Last Relay Error` (`data-testid="outbox-relay-last-error"`).

### 1.2 Responsive `390px` Mobile Containment, Long-Token Wrapping & `44px` Touch Targets
- **Fluid Grid & Error Stack Wrapping (`AdminDiagnosticsStudio.css`):**
  - Updated `.admin-diag-subsystems-grid` (`L239`) from `minmax(320px, 1fr)` to `repeat(auto-fill, minmax(min(320px, 100%), 1fr))` so narrow viewports never incur grid track overflow.
  - Added `.admin-diag-detail-row--stacked` (`flex-direction: column; align-items: flex-start; gap: 4px;`) and `.admin-diag-detail-val--error` (`color: var(--danger-fg); overflow-wrap: anywhere; word-break: break-word;`) so long unbroken Python/SQLAlchemy stack identifiers wrap cleanly inside the card container.
- **Touch Targets:** `@media (max-width: 767px)` preserves `min-height: var(--tap-min, 44px)` across `.admin-diag-btn`, `.admin-diag-tab`, and `.admin-diag-search-input`.

### 1.3 Realtime Client Parity (`realtime.ts`), WCAG 2.2 AA Contrast, CSP & Zero-Dash Hygiene
- **Realtime Client (`kanban/web/src/api/realtime.ts`):** Added `column.rebalanced` to `SSE_EVENT_NAMES` and `bindQueryInvalidation`, and handled `subscribe_error` control frames with diagnostic reporting and dead-channel eviction on `NOT_FOUND` / `CHANNEL_LIMIT_EXCEEDED` while preserving all `KAN-865` offline-latch recovery behaviors.
- **Theme Contrast, Zero Inline Styles & Typography:** All semantic status tokens meet WCAG 2.2 AA contrast in both Light and Dark themes. `0` inline `style={{}}` attributes exist in `AdminDiagnosticsStudio.tsx` (`CSP style-src 'self'`), and `0` Unicode em-dashes or en-dashes exist anywhere in the diff (`scripts.check_no_dashes --all` exit `0`).

---

## 2. Multi-Viewport Visual Proof Inspection (All 8 Zero-Mock Screenshots)

Every screenshot in `docs/qa/KAN-864/screenshots/` was visually inspected at full resolution across `healthy` and `relay-stopped` runtime states:
- `diag-healthy-{desktop,mobile}-{light,dark}.png`: Live `WS Open`, `1 Server-wide connections`, `Your connection: open`, `Pending Events: 0`, `Oldest Pending Age: None`, and zero `390px` horizontal overflow.
- `diag-relay-stopped-{desktop,mobile}-{light,dark}.png`: `Realtime Hub` remains truthfully `Running` while `Outbox Relay & Broker` flips to red `Unhealthy`, surfaces cross-workspace `Pending Events: 5` and `Oldest Pending Age: 50.3s` / `54.4s`, and wraps `Last Relay Error` cleanly inside `390px` mobile bounds without clipping.

---

Verdict: APPROVED
