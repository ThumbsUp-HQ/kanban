# UI Specialist Review - KAN-644 (`SEC-RLTIME-006`)

- **Ticket:** KAN-644 (`[SEC-RLTIME-006][HIGH] Unvalidated Issue Sequence Digits, Unbounded Replay Cursor, and JSON Lone-Surrogate Bypass in WS and SSE`)
- **Commit Reviewed:** `c5a77884` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/api/sse.py`, `kanban/api/ws.py`, `kanban/realtime/hub.py`, `kanban/realtime/replay.py`, plus tests.
- Zero visual, component, or WCAG AA accessibility regressions.

## Realtime Frontend Client (`kanban/web/src/api/realtime.ts` & `RealtimeStatus.tsx`) Compatibility Verification
1. **Strict ASCII 32-Bit Issue Sequence ID Validation (`hub.py`):**
   - `_parse_issue_sequence_id` enforces ASCII digits (`seq_str.isascii() and seq_str.isdigit()`) within `1 <= seq_id <= 2147483647` (`MAX_PG_INT32`).
   - All UI channel subscriptions (e.g., `project:${projectKey}`, `issue:KAN-644`, UUID-based channels) use standard ASCII identifiers and remain 100% compatible.
2. **Bounded 64-Bit Replay Cursor Validation (`replay.py`):**
   - `OutboxReplayer` validates `last_event_id` as ASCII digits within `0 <= last_seq <= 9223372036854775807` (`MAX_PG_BIGINT`) and returns `ReplayResult(resync_required=True, latest_event_id="0", events=[])` on malformed or out-of-range cursors.
   - `kanban/web/src/api/realtime.ts` tracks `lastEventId` strictly from server-emitted event IDs and already handles `resync_required` frames by triggering a clean TanStack Query cache invalidation/refresh without disrupting `RealtimeStatus.tsx` status chips or `aria-live` announcements.
3. **UTF-16 Lone-Surrogate Rejection & SSE Slot Leak Cleanup (`ws.py`, `sse.py`):**
   - `ws.py` rejects lone surrogates in `mcp_session`, raw text frames, and post-`json.loads` payloads by sending a structured `{"type": "error", "code": "INVALID_UTF8_SURROGATE", ...}` frame (echoing sanitized `req_id` when present) without crashing the WebSocket loop.
   - `sse.py` rejects lone surrogates in `channels` / `last_event_id` with RFC 7807 `422 INVALID_UTF8_SURROGATE` (`application/problem+json`) and wraps channel binding in `_bind_sse_channels` to unregister the connection slot on setup error.
   - Normal browser UTF-8 JSON payloads sent by `realtime.ts` never contain lone surrogates and experience zero behavioral regression; if an edge-case error frame is emitted, `realtime.ts` stays resilient and does not drop the live session.

## Verdict
**APPROVED** - Commit `c5a77884` introduces zero frontend regressions and preserves full WebSocket and SSE live-sync compatibility with `kanban/web/src/api/realtime.ts` and `RealtimeStatus.tsx`.
