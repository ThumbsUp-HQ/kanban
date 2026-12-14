# UI/UX Specialist Gate Review (Round 2) - KAN-801 (`SEC-RLTIME-011`)

- **Ticket:** `KAN-801` (`[SEC-RLTIME-011]` Cross-Project Outbox Sequence Leak and Forced Resync DoS via Workspace-Wide `get_outbox_missed_count` and `latest_event_id`, `CWE-200`)
- **Reviewed Merge Commit (`main`):** `1f3f653fc7ecb422e3d254bd8a0bc723c58560bc` (Repository `HEAD`: `39b14e00d9e79e95b01b618d845d64b9629b740e`)
- **Reviewer:** `ux-architect` (ArchitectUX - Read-Only Sandboxed Custom Subagent)
- **Verdict:** **`APPROVED`**

---

## 1. Scope & Artifacts Audited Directly From Disk

1. **Backend Realtime Outbox Replay & Regression Suite:**
   - [replay.py](file:///home/adamoutler/kanban/kanban/realtime/replay.py#L92-L203) and [replay.py](file:///home/adamoutler/kanban/kanban/realtime/replay.py#L405-L611) (`_ReplayScanState`, `_ScanOptions`, `_ScanOutcome`, `_check_retention`, `_scan_authorized_events`, `_evaluate_caller_replay`, `replay_events`)
   - [test_sec_rltime_011.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_sec_rltime_011.py#L1-L1178)
2. **Frontend Realtime Reconnect, Cursor Progression & Query Invalidation Consumers:**
   - [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L270-L283), [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L346-L367), [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L439-L488), and [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L601-L610)
   - [realtime.test.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.test.ts#L828-L879)
3. **Forensic QA Evidence:**
   - [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-801/git-diff.patch#L1-L1844)
   - [contract-sample.json](file:///home/adamoutler/kanban/docs/qa/KAN-801/contract-sample.json#L1-L155)
   - [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-801/unit-test-results.txt#L1-L38)
   - [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-801/build-check.txt#L1-L78)

---

## 2. Round-2 Remediation Verification (All Round-1 Findings Resolved)

### 1. Caller-Scoped Retention-Window Expiry Without Stale-UI Event Loss (`kanban/realtime/replay.py`) - RESOLVED
- `_evaluate_caller_replay` ([replay.py](file:///home/adamoutler/kanban/kanban/realtime/replay.py#L471-L527)) fetches `(min_seq, max_seq, overall_max)` from `_fetch_retention_stats` and computes `expired_upper_seq = (min_seq - 1) if min_seq > 0 else overall_max`.
- Whenever `last_seq < expired_upper_seq`, it scans `(last_seq, expired_upper_seq]` with `collect_events=False` using the caller's per-request `_ReplayScanState` (`target_auth_cache` and `workspace_auth_cache`).
- If `>= 1` caller-authorized event on the caller's subscribed channels expired outside the 15-minute retention window (whether `< 500` retained events or `0` retained events remain), `expired_missed` evaluates to `True`, triggering `resync_required=True` with `latest_event_id` bounded strictly to `highest_authorized_seq` (never leaking foreign project sequence numbers). This guarantees `bindQueryInvalidation` ([realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L603-L608)) invalidates TanStack Query caches and prevents silent stale board/drawer UI state after laptop sleep or tab suspension.
- Conversely, when only restricted foreign projects experience expired or retained bursts (`> 500` events), `expired_missed` and `exceeded_limit` remain `False`, allowing the caller's own project channels to replay delta events cleanly without false `resync_required` full-board refetch storms or cross-project sequence oracle leaks.
- Verified at `100%` statement and branch coverage (`255` statements, `0` missed; `94` branches, `0` partial) across `133` passing backend realtime tests ([unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-801/unit-test-results.txt#L7-L13), [test_sec_rltime_011.py](file:///home/adamoutler/kanban/kanban/tests/realtime/test_sec_rltime_011.py#L967-L1178)).

### 2. Monotonic `RealtimeClient.lastEventId` Progression on `resync_required` (`kanban/web/src/api/realtime.ts`) - RESOLVED
- In `handleFrame` `case 'resync_required':` ([realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L465-L478)), `RealtimeClient` validates `latest_event_id` against `/^[1-9][0-9]*$/` and `<= MAX_EVENT_ID_LENGTH` (`128` chars) and monotonically advances `this.lastEventId` using `BigInt(latestEventId) > BigInt(this.lastEventId)` (avoiding IEEE-754 53-bit truncation across PostgreSQL 64-bit `BIGINT` sequences while rejecting `'0'`, leading-zero `'007'`, non-numeric values, and regressions).
- Subsequent WebSocket reconnects (`sendSubscribe` at [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L270-L283)), incremental drawer channel subscriptions, and SSE fallback connections (`sseUrl` at [realtime.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.ts#L353)) now resume cleanly from the post-resync cursor instead of re-sending the stale pre-gap cursor and triggering repeat full-board resync loops.
- Verified across `49/49` passing Vitest tests (`99.12%` Stmts / `96.29%` Branch / `98.33%` Funcs / `99.12%` Lines in [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-801/unit-test-results.txt#L24-L38) and [realtime.test.ts](file:///home/adamoutler/kanban/kanban/web/src/api/realtime.test.ts#L828-L879)), with all Python and TypeScript static/build gates passing (`EXIT=0` in [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-801/build-check.txt#L1-L78)).

---

## 3. Final UX Specialist Verdict

**`APPROVED`** - Commit `1f3f653fc7ecb422e3d254bd8a0bc723c58560bc` preserves seamless WebSocket and SSE reconnection, eliminates both silent retention-expiry UI staleness and post-resync cursor storms, blocks cross-project sequence oracle and forced-resync DoS vectors, and introduces zero UI regressions.
