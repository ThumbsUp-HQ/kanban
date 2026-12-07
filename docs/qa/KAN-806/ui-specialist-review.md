# UI Specialist Review - KAN-806 (SEC-RLTIME-001)

- **Ticket:** `KAN-806` (`[SEC-RLTIME-001][CRITICAL] Unbounded Synchronous WebSocket Fan-Out Allows Single Slow Client to Stall Global Hub and Revocation SLA`)
- **Commit Reviewed:** `46637c74` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate for WebSocket Changes)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-806` is a pure backend realtime hub hardening change scoped to:
- `kanban/realtime/hub.py`
- `kanban/realtime/__init__.py`
- `kanban/tests/realtime/test_sec_rltime_001.py`

Zero frontend files, stylesheets, or WebSocket/SSE message frame schemas were altered. `_build_event_payload`, `ping`, `channel.revoked`, and `server.draining` frames are byte-identical to the pre-hardening wire contract.

---

## 2. Frontend Realtime Client & UX Compatibility Audit

### 2.1 `WS_CLOSE_SLOW_CONSUMER = 4408` & Reconnect / SSE Fallback (`kanban/web/src/api/realtime.ts:L284-L358`)
- `RealtimeClient.attachSocket` (`L284-L296`) treats only `4401` (`WS_CLOSE_UNAUTHENTICATED`), `4403` (`WS_CLOSE_ORIGIN_MISMATCH`), and `1008` as terminal session-close codes (`this.close()`).
- When a stalled client is evicted with `WS_CLOSE_SLOW_CONSUMER` (`4408`, reasons `SEND_QUEUE_FULL`, `WRITE_TIMEOUT`, `SEND_FAILED`, or `PONG_TIMEOUT`), `socket.onclose` routes cleanly into `this.onWsFailure()` (`L294`):
  - Transitions `RealtimeStatus` (`kanban/web/src/api/RealtimeStatus.tsx:L99`) to the non-blocking `'reconnecting'` chip (`role="status"`, `aria-live="polite"`).
  - Reconnects with full-jitter exponential backoff (`500ms` base up to `15s` cap) and re-subscribes with `last_event_id` (`L270-L273`, `L312`) for gapless cursor replay.
  - Automatically falls back to SSE (`'sse-fallback'`, `EventSource`) after `WS_FAILURES_BEFORE_SSE = 3` failures while probing WebSocket recovery every `60s`.
- Security revocations (`security.session_revoked` / `security.principal_deactivated`) continue closing with `4401`, which `realtime.ts:L290-L292` handles as a terminal close without reconnect loops.

### 2.2 Heartbeat Pong Keepalive (`kanban/web/src/api/realtime.ts:L449-L450`)
- Server `_run_heartbeat_tick` enqueues `{"type": "ping"}` every `25.0s` (`DEFAULT_PING_INTERVAL_S`) and evicts connections exceeding `75.0s` (`DEFAULT_PONG_TIMEOUT_S`, 3 full missed intervals) since `conn.last_pong_at`.
- `RealtimeClient.handleFrame` (`L449-L450`) immediately responds to `type: 'ping'` with `{ op: 'pong' }`, keeping healthy browser sessions (including transiently throttled background tabs) well inside the 75s window with zero spurious disconnects.

### 2.3 Diagnostics Snapshot Parity (`kanban/web/src/features/admin/AdminDiagnosticsStudio.tsx`)
- `RealtimeHub.get_diagnostics_snapshot()` adds three strictly additive metrics (`pong_timeout_s`, `slow_consumer_evictions`, `pong_timeout_evictions`) while keeping all existing fields consumed by `AdminDiagnosticsStudio.tsx:L83-L108` unchanged.

---

## 3. Final Verdict

**`APPROVED`** - Bounded per-connection WebSocket send queues, non-blocking fan-out, pong-timeout eviction, and `WS_CLOSE_SLOW_CONSUMER = 4408` in commit `46637c74` (`kanban/realtime/hub.py`, `kanban/realtime/__init__.py`) are 100% compatible with `kanban/web/src/api/realtime.ts`, `RealtimeStatus.tsx`, and `AdminDiagnosticsStudio.tsx`, preserving seamless reconnect, cursor replay, and SSE fallback with zero UX regressions.
