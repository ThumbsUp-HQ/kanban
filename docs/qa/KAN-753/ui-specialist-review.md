# UI/UX Specialist Gate Review - KAN-753 (`SEC-RLTIME-010` / `CWE-672`)

- **Ticket:** `KAN-753` (`[SEC-RLTIME-010][MEDIUM] Orphaned Key-Based Channel Aliases on Unsubscribe, Mid-Session Revocation, and SSE Channel Cap`, `CWE-672`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX - Native Read-Only Sandboxed Custom Subagent)
- **Merged `main` Commit:** `c82638d88c50ddf657083a9b52c2b56603b21445`
- **Builder Commit:** `84cc3906f06c75bd9f5a41b8e43155e4430b055a`
- **Verdict:** **APPROVED**

---

## 1. Scope & Evidence Inspected Directly From Disk

1. **Realtime Hub & SSE Transport Endpoints:**
   - [hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1-L1797)
   - [sse.py](file:///home/adamoutler/kanban/kanban/api/sse.py#L1-L369)
2. **Security & Non-Regression Test Suite:**
   - [test_sec_rltime_010.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_sec_rltime_010.py#L1-L914)
3. **QA Forensic Artifacts:**
   - [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-753/git-diff.patch#L1-L1243)
   - [contract-sample.json](file:///home/adamoutler/kanban/docs/qa/KAN-753/contract-sample.json#L1-L93)
4. **Frontend `RealtimeClient` Consumer & Unit Tests (Cross-Verified for Compatibility):**
   - [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L1-L741)
   - [realtime.test.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.test.ts#L1-L360)

---

## 2. Frontend `RealtimeClient` UX & Wire Contract Compatibility Audit

### 2.1 Key-Based Channel Subscriptions (`issue:PROJ-1` / `project:PROJ`) Over `/ws` and `/sse`
- **Canonical Storage With Alias Mapping:** `WebSocketConnection` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L129-L130)) and `SSEConnection` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L298-L299)) now separate `subscribed_channels: set[str]` (strictly canonical keys such as `issue:<uuid>`, `project:<uuid>`, `workspace:<uuid>`, `user:<uuid>`, or `workspace:stickies`) from `channel_aliases: dict[str, str]` (mapping requested human-readable aliases such as `issue:PROJ-1`, `project:PROJ`, `workspace:<slug>`, `notifications:self`, or 32-hex UUID forms to their canonical key) via `RealtimeHub.bind_connection_channel()` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1190-L1203)).
- **Frontend Channel Dispatch Alignment:** In `RealtimeClient` ([realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L124), [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L213-L224), [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L506-L519)), `this.subscriptions` indexes component handlers by the exact requested channel name (for example `issue:KAN-1` or `project:KAN`). During server fanout, `RealtimeHub._resolve_candidate_connections()` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1521-L1539)) prioritizes `(issue_key_chan, issue_chan, doc_chan, proj_key_chan, proj_chan)`, and `_match_channel()` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1448-L1469)) resolves `aliases.get(chan)` while verifying `canonical in conn.subscribed_channels`. Consequently, `_build_event_payload()` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L64-L76)) emits `"channel": "issue:KAN-1"` (or `"project:KAN"` / `"notifications:self"`), matching `this.subscriptions.get(event.channel)` on both `/ws` and `/sse` ([test_sec_rltime_010.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_sec_rltime_010.py#L361-L398)).
- **SSE 64-Channel Cap & `Last-Event-ID` Fallback Parity:** When `RealtimeClient` switches to `sse-fallback` after `WS_FAILURES_BEFORE_SSE` (3) failures ([realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L75-L82), [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L337-L358)), it passes `[...this.subscriptions.keys()]` to `GET /sse?channels=...&last_event_id=...`. Previously, `_bind_sse_channels()` inserted both the key alias and canonical UUID into `conn.subscribed_channels`, doubling cardinality to 128 entries for 64 key-based channels. Now `_bind_sse_channels()` ([sse.py](file:///home/adamoutler/kanban/kanban/api/sse.py#L160-L172)) binds via `hub.bind_connection_channel()`, allowing a full 64 distinct key-based channels (`len(conn.subscribed_channels) == 64`) while rejecting `> 64` requested channels fail-closed with HTTP `422 CHANNEL_LIMIT_EXCEEDED` ([sse.py](file:///home/adamoutler/kanban/kanban/api/sse.py#L299-L312), [test_sec_rltime_010.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_sec_rltime_010.py#L635-L704)). `_stream_replay_frames()` ([sse.py](file:///home/adamoutler/kanban/kanban/api/sse.py#L195-L204)) passes deduplicated `[*conn.subscribed_channels, *conn.channel_aliases]` to `OutboxReplayer`, preserving full `Last-Event-ID` event replay across WS-to-SSE handovers.

### 2.2 Unchanged `subscribe_ack` & `unsubscribe_ack` Wire Envelopes
- **`subscribe_ack` Envelope Parity:** `handle_subscribe()` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1251-L1265)) continues to append the caller's exact requested `ch` to `successful_channels` and emit `{"type": "subscribe_ack", "req_id": req_id, "channels": successful_channels}` (consumed cleanly at [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L452-L455)), while deduplicating `already_subscribed` canonical targets so re-subscribing an alias and its UUID neither consumes a second slot against `MAX_CHANNELS_PER_CONNECTION` (64) nor triggers duplicate outbox replay ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1223-L1257), [test_sec_rltime_010.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_sec_rltime_010.py#L344-L360), [test_sec_rltime_010.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_sec_rltime_010.py#L825-L860)).
- **`unsubscribe_ack` Envelope Parity:** `handle_unsubscribe()` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1360-L1403)) continues to echo the caller's exact requested channel names in `{"type": "unsubscribe_ack", "req_id": req_id, "channels": unsubscribed}`, matching [contract-sample.json](file:///home/adamoutler/kanban/docs/qa/KAN-753/contract-sample.json#L38-L49).

### 2.3 Clean Silence After Drawer Close / Component Unmount Unsubscribe
- **Elimination of Post-Close Ghost Events & Spurious Query Refetches:** When a React view or issue drawer unmounts, `useRealtime()` ([realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L554-L565)) invokes the cleanup callback from `RealtimeClient.subscribe()` ([realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L224-L237)), removing the local handler and sending `{ op: 'unsubscribe', req_id, channels: ['issue:PROJ-1'] }` (or reopening `/sse` without that channel in `sse-fallback` mode).
- Prior to `KAN-753`, unsubscribing `issue:PROJ-1` left `issue:<uuid>` orphaned in `conn.subscribed_channels`, causing the server to continue streaming `{type: 'event', channel: 'issue:<uuid>', ...}` frames after drawer close. Because `bindQueryInvalidation()` ([realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L185-L190), [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L581-L620)) listens via `client.onEvent(...)` on every accepted inbound event regardless of channel, orphaned server subscriptions previously caused unnecessary background TanStack Query invalidations (`qk.issue`, `['comments']`, `['issues']`, `kb:issue-updated` DOM events) and leaked per-connection channel slots across long sessions.
- With `KAN-753`, `handle_unsubscribe()` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1300-L1403)) resolves aliases directly (and falls back to RLS-scoped DB resolution via `_resolve_unsubscribe_fallbacks()` when subscribed by UUID and unsubscribed by key alias), removes `canonical_ch` from `conn.subscribed_channels`, and purges all aliases via `_purge_aliases_for_canonical()` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1180-L1187)). Subsequent mutations on closed issues produce **0 outbound frames**, **0 spurious frontend query refetches**, **0 leaked channel quota slots**, and **0 server-side SQL statements** ([test_sec_rltime_010.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_sec_rltime_010.py#L428-L525)).

### 2.4 Mid-Session Access Revocation Cleanliness
- When delivery-time RLS (`authorize_event_recipients`) revokes `VIEW` access mid-session, `_dispatch_single_candidate()` ([hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1606-L1616)) now removes `revoked_chan` from `conn.subscribed_channels`, calls `cls._purge_aliases_for_canonical(conn, revoked_chan)` to purge every key/hex alias mapped to that object, and delivers a single `{"type": "channel.revoked", "channel": "issue:<uuid>"}` frame (handled on both WS and SSE by `RealtimeClient` at [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L40) and [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L459-L464)). All subsequent events on the revoked object match 0 candidates and execute 0 DB authorization queries ([test_sec_rltime_010.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_sec_rltime_010.py#L588-L625)).

---

## 3. Zero UI Component / Style Regressions

- Inspection of 100% of [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-753/git-diff.patch#L1-L1243) confirms modifications are strictly isolated to backend realtime modules and tests:
  1. [sse.py](file:///home/adamoutler/kanban/kanban/api/sse.py) (patch lines 1-33)
  2. [hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py) (patch lines 34-300)
  3. [test_notification_realtime_isolation.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_notification_realtime_isolation.py) (patch lines 301-323)
  4. [test_sec_rltime_010.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_sec_rltime_010.py) (patch lines 324-1243)
- Zero frontend `.tsx`, `.ts`, `.css`, theme token, layout, accessibility, or `Content-Security-Policy` files were modified.

---

## 4. Final UI/UX Gate Decision

- **Status:** **APPROVED** for commit `c82638d88c50ddf657083a9b52c2b56603b21445` (builder commit `84cc3906f06c75bd9f5a41b8e43155e4430b055a`).
- **Rationale:** `KAN-753` closes `SEC-RLTIME-010` (`CWE-672`) by decoupling canonical `subscribed_channels` from `channel_aliases` across WebSocket and SSE transports, guaranteeing complete alias eviction and zero residual fanout or SQL overhead after drawer-close unsubscribes and mid-session revocations, restoring the full 64-channel SSE cap for key-based subscriptions, and preserving 100% wire compatibility with `RealtimeClient`.
