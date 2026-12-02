# API Specialist Gate Review: KAN-589

- **Ticket**: `KAN-589` (Client Telemetry Beacons, Dwell Observer, Sparkle/Shortcut Hooks, and Non-Intrusive Achievement Toast Host)
- **Reviewer**: `@spec-qa` (Dual API + UI Specialist Gate)
- **Merged Commit SHA**: `0b57575dee3901cecfb6f5e36be46767a78394e5` (Round-2 remediation merged onto `main`)
- **QA Stack Verified**: Live isolated local PostgreSQL + ASGI server at `http://127.0.0.1:18921` (`v0.2.2514`)
- **Scope**: `kanban/web/src/features/achievements/{telemetryTypes.ts,telemetryClient.ts,useReadCompletionObserver.ts,AchievementToastHost.tsx,AchievementToastHost.css,silentUnreadStore.ts}`, `kanban/web/src/editor/sparkle/{sparkleClient.ts,SparkleCompletionPlugin.ts}`, `kanban/web/src/api/realtime.ts`, `kanban/web/src/theme/ThemeProvider.tsx`, `kanban/web/src/app/{AppShell.tsx,Topbar.tsx}`, `kanban/web/src/shortcuts/shortcuts.ts`

---

### 1. Client-to-API Contract & Security Evaluation

#### A. Batched Telemetry Transport (`telemetryClient.ts`)
- Batches client-observed signals (`full_read`, `sparkle_accepted`, `shortcut_used`, `theme_dark`, `mascot_boop`) up to `20` events per `POST /api/v1/telemetry/metrics` flush (`3000ms` timer or `visibilitychange`), matching `TelemetryBatchRequest(max_length=20)`.
- Sends `credentials: 'same-origin'` (`kanban/web/src/features/achievements/telemetryClient.ts:118`) paired with `X-CSRF-Token` lookup from `__Host-kb_csrf` / `kb_csrf` cookies.
- Performs session-level `(object_id, content_revision)` deduplication before queueing `full_read` events and handles telemetry errors silently so UI workflows never degrade.

#### B. Dwell Observer, Shortcut Allowlist & Nonce Integrity
- `useReadCompletionObserver.ts` pairs a genuine `IntersectionObserver` sentinel with active visibility (`document.visibilityState === 'visible'`) and bounded reading dwell `min(15000, max(2000, words * 120))` ms (`>= 2000` ms matching server `MIN_FULL_READ_DWELL_MS`).
- `shortcuts.ts` emits canonical `shortcut_key` identifiers matching server `VALID_SHORTCUT_KEYS` allowlist.
- `sparkleClient.ts` forwards server-minted `completion_id` from SSE `event: completion` payloads into `SparkleCompletionPlugin.ts` for single-use server nonce verification.

#### C. Real-Time Subscription, Coalescing, Silent Unread Store & Counter Pill (`AchievementToastHost.tsx`)
- Subscribes to `notifications:self` for `notification.achievement_unlocked` (with SSE parity in `kanban/web/src/api/realtime.ts`), validates payloads via `isAchievementUnlockedPayload`, invalidates `['myAchievements']`, and records silent unlocks into `silentUnreadStore` when `silent === true` so `Topbar` and `PersonalSettingsPage` surface unread dots (`topbar-trophy-silent-dot` / `trophy-silent-dot`).
- Renders `metric_value / threshold_value` counter pills (`data-testid="achievement-toast-counter"`) for single unlock toasts, coalesces `>= 2` unlocks within `2.5s`, and sanitizes `icon_asset_path` via `sanitizeIconPath`.

---

### 2. Verification & Test Metrics

- **Vitest on `0b57575d`**: `pnpm --dir kanban/web test --run src/features/achievements/` passed (`AchievementToastHost.test.tsx` 7/7, `useReadCompletionObserver.test.tsx` 8/8; 0 failures).
- **Zero-Mock Playwright Wire Verification (`http://127.0.0.1:18921`)**:
  - `kan589-single-toast-light-1440x900.png`: Real `PATCH /auth/me` + `PUT /auth/me/avatar` unlocked `Rookie on the Couch` with `1 / 1` counter pill.
  - `kan589-coalesced-toast-light-1440x900.png`: Real sticky promotion (`STICKY_PROMOTED_TO_DOC`) unlocked `sparkle_magnet_assist` + `sticky_note_alchemist` and coalesced cleanly.
  - `kan589-single-toast-dark-1440x900.png`: Real Topbar Dark theme toggle fired `theme_dark` and unlocked `Night-Vision Bully` (`1 / 1`).
  - `kan589-coalesced-toast-dark-1440x900.png`: Rapid `LINK_CREATED` + Dash-URL `MODULE_CREATED` burst (`HTTP [201, 201]`) coalesced cleanly in Dark Mode.
  - `kan589-board-mobile-portrait-390x844.png`: 25 allowlisted `shortcut_used` events (`HTTP [202, 202]`) unlocked `Speed-Paw Shortcuts` (`25 / 25`) inside `390px` viewport.

---

### 3. Gate Verdict

Client telemetry batching, `credentials: 'same-origin'` CSRF transport, real-time WebSocket/SSE consumption, silent unread tracking, and counter pill rendering satisfy all API and security invariants.

**VERDICT: APPROVED**
