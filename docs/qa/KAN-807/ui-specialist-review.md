# UI Specialist Review - KAN-807 (SEC-RLTIME-002)

- **Ticket:** `KAN-807` (`[SEC-RLTIME-002][CRITICAL] Unthrottled WebSocket Subscribe Frame and N+1 authorize_event_recipients Queries Enable DB Pool Exhaustion`)
- **Commit Reviewed:** `60d136cc` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate for WebSocket Changes)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-807` is a pure backend WebSocket rate-limiting and batched RLS query optimization change scoped to:
- `kanban/api/ws.py`
- `kanban/realtime/hub.py`
- `kanban/realtime/rls_filter.py`
- `kanban/realtime/replay.py`
- `kanban/tests/realtime/test_sec_rltime_002.py`

Zero frontend files, stylesheets, or WebSocket/SSE message frame schemas (`subscribe_ack`, `subscribe_error`, `event`, `channel.revoked`, `error`) were altered.

---

## 2. Frontend Realtime Client (`kanban/web/src/api/realtime.ts`) Compatibility Audit

- **Subscribe & Frame Rate Limits (`kanban/api/ws.py:L36-L40, L289-L347`):**
  - Per-connection `_SlidingWindowRateLimiter` enforces `MAX_WS_FRAMES_PER_WINDOW = 120`, `MAX_WS_SUBSCRIBE_PER_WINDOW = 10`, and `MAX_WS_REPLAY_PER_WINDOW = 5` per `10.0s` window.
  - On `open` (`kanban/web/src/api/realtime.ts:L312`), `RealtimeClient` sends a single batched `{ op: 'subscribe', channels: [...this.subscriptions.keys()] }` frame (1 subscribe frame per connect/reconnect). Incremental `subscribe()` calls (`L213-L222`) send only newly added channels, and heartbeat `pong` replies occur once per `25s` (`L449-L450`). Normal browser navigation and live board usage stay well under all rate thresholds.
- **Close Code `4429` (`WS_CLOSE_CONNECTION_LIMIT`) & Error Frame Handling (`realtime.ts:L284-L335`):**
  - Before reaching `MAX_WS_RATE_LIMIT_STRIKES = 5`, throttled subscribe frames return a canonical `{ type: "error", code: "RATE_LIMIT_EXCEEDED", message, req_id }` frame without dropping the socket.
  - When abusive bursts trigger close code `4429` (`RATE_LIMIT_EXCEEDED`), `RealtimeClient.attachSocket` (`L290-L294`) treats `4429` as a recoverable close (unlike terminal auth codes `4401`/`4403`/`1008`) and enters `this.onWsFailure()`: full-jitter exponential backoff reconnect (`500ms` -> `15s`) followed by automatic SSE fallback after `WS_FAILURES_BEFORE_SSE = 3` failures, keeping `RealtimeStatus.tsx` non-blocking and accessible.
- **Newly-Subscribed-Only Replay & Batched RLS (`hub.py`, `rls_filter.py`, `replay.py`):**
  - Replaying only `newly_subscribed_channels` eliminates duplicate event delivery when adding new subscriptions, and `O(1)` batched SQL resolution/authorization improves live board responsiveness and protects shared DB pool availability for all UI clients.

---

## 3. Final Verdict

**`APPROVED`** - Per-connection WebSocket rate limiting (`4429 RATE_LIMIT_EXCEEDED`), newly-subscribed-only replay, and batched RLS authorization in commit `60d136cc` (`kanban/api/ws.py`, `kanban/realtime/hub.py`, `kanban/realtime/rls_filter.py`, `kanban/realtime/replay.py`) are 100% compatible with `kanban/web/src/api/realtime.ts` and `RealtimeStatus.tsx` with zero UX regressions.
