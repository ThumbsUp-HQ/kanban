# API Specialist Gate Review (Round 2) - KAN-801 (`SEC-RLTIME-011`)

- **Ticket:** `KAN-801` (`[SEC-RLTIME-011][MEDIUM] Workspace-Wide Outbox Sequence Oracle and Cross-Project Replay Resync DoS`, `CWE-200`, `A01:2021 - Broken Access Control`)
- **Reviewer Role:** `backend-architect` (Native Custom Sub-Agent, Read-Only Sandbox)
- **Merged `main` Commits Reviewed:** `1f3f653fc7ecb422e3d254bd8a0bc723c58560bc` (`KAN-801` Round-2 merge commit; `main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary & Round-2 Delta Verification

I performed a direct-from-disk Round-2 forensic audit of `kanban/realtime/replay.py`, `kanban/tests/realtime/test_sec_rltime_011.py`, `kanban/web/src/api/realtime.ts`, and the refreshed proof bundle in `docs/qa/KAN-801/`.

All Round-1 findings are 100% resolved with zero regressions:

1. **Caller-Scoped Retention-Window Expiry Restored Without Foreign Sequence Leaks:** `OutboxReplayer._evaluate_caller_replay()` (`kanban/realtime/replay.py:471-526`) combines an internal O(1) watermark check (`_fetch_retention_stats`, `L138-L158`) with a bounded expired-gap scan (`_ALL_HISTORY_MINUTES = 52_560_000` over `(last_seq, expired_upper_seq]`, `collect_events=False`, `L491-L506`) sharing the per-request `_ReplayScanState` RLS cache (`L93-L101`).
   - Partial expiry (`>= 1` caller-authorized expired event + `<= 500` retained events) and full expiry (`>= 1` caller-authorized expired event + `0` retained events, including `last_event_id="0"`) now deterministically return `resync_required=True` with caller-scoped `latest_event_id` and `events=[]` - preventing silent missed-event drops.
   - Foreign-only expired bursts (`600` expired events in a restricted foreign project with `0` expired events on the caller's subscribed project) remain completely invisible (`expired_missed=False`, `resync_required=False`, zero foreign `seq` disclosure).
2. **Proof Bundle & Static Gates Clean:** `docs/qa/KAN-801/message-to-reality-checker.md` is updated accurately, `kanban/realtime/replay.py` achieves **`100%` statement and branch coverage** (`255` statements, `0` missed, `94` branches, `0` partial across `133 passed` backend tests), `kanban/web/src/api/realtime.ts` achieves `99.12%` statement / `96.29%` branch coverage (`49 passed` Vitest tests), and all 9 backend + frontend static/build checks in `docs/qa/KAN-801/build-check.txt` exit `0`.

---

## 2. Direct-From-Disk Security & Architecture Audit

### 2.1 Bounded Paginated Authorized Scanning (`_scan_authorized_events`)
- **`_ScanOptions`, `_ScanOutcome`, `_filter_and_authorize_rows`, and `_scan_authorized_events` (`kanban/realtime/replay.py:44-48`, `92-123`, `381-469`):**
  - Eliminates workspace-wide `get_outbox_missed_count` and direct exposure of workspace-wide `get_outbox_retention_stats` watermarks.
  - Paginates `fetch_replay_outbox_events(:ws_id, :last_seq, :retention_minutes, :limit)` with `batch_limit = min(max(options.max_events + 1, 500), 2000)` across at most `_MAX_SCAN_BATCHES = 20` batches (`L412`, `L425`), guarding against non-advancing cursors (`if next_cursor <= cursor_seq: break`, `L440-L441`).
  - `_build_candidate_event()` (`L259-L313`) and `_collect_batch_candidates()` (`L315-L339`) filter rows in memory by `workspace_id`, `is_excluded_client_topic`, `requires_object_id`, `WORKSPACE_ALLOWLISTED_TOPICS`, and caller-subscribed channels before `_authorize_batch_candidates()` (`L341-L379`) batch-evaluates uncached `target_id`s via `authorize_principal_objects()` and workspace membership via `authorize_workspace_principals()` into `_ReplayScanState`.
  - `_filter_and_authorize_rows()` (`L381-L403`) enforces `int(row["seq"]) <= upper_seq` whenever `upper_seq is not None`, guaranteeing retained rows (`seq >= min_seq`) fetched in the tail of an expired-gap batch are never miscounted as expired (`test_sec_rltime_011_expired_gap_without_expired_rows_in_workspace`, `kanban/tests/realtime/test_sec_rltime_011.py:1114-1178`).

### 2.2 Elimination of Cross-Project Sequence Oracle & Resync DoS (`_evaluate_caller_replay`)
- **`_fetch_retention_stats` & `_evaluate_caller_replay` (`kanban/realtime/replay.py:138-158`, `471-526`):**
  - Computes `expired_upper_seq = (min_seq - 1) if min_seq > 0 else overall_max` internally (`L486-L487`).
  - **Fast Path (`last_seq >= expired_upper_seq`):** Skips expired history completely when no outbox rows after `last_seq` have aged past `self._retention_minutes`.
  - **Expired-Gap Path (`last_seq < expired_upper_seq`):** Scans `(last_seq, expired_upper_seq]` with `retention_minutes=_ALL_HISTORY_MINUTES` (`52_560_000`) and `collect_events=False` (`L492-L502`), setting `expired_missed = expired_outcome.found_authorized or expired_outcome.scan_cap_hit` (`L503`) and advancing `highest_authorized_seq` strictly from caller-authorized events (`L504-L506`).
  - **Retained-Window Path (`L508-L526`):** Collects caller-authorized events within `self._retention_minutes`, computes `highest_authorized_seq = max(highest_authorized_seq, retained_outcome.highest_authorized_seq)`, and sets `needs_resync = expired_missed or (last_seq == 0 and bool(retained_outcome.events)) or retained_outcome.exceeded_limit or retained_outcome.scan_cap_hit`.
  - Foreign-project bursts (`> 500` or `> 1,100` events in restricted or unsubscribed projects, whether retained or expired) never count toward `max_events` (`500`) and never advance `latest_event_id`.

### 2.3 Channel-Scoped `_check_retention` & Helper Parity
- **`_check_retention` (`kanban/realtime/replay.py:179-202`) & `_fetch_and_filter_events` (`L528-L550`):**
  - When `principal_id` and `channel_set` are supplied, `_check_retention` delegates directly to `_evaluate_caller_replay()`, returning `(needs_resync, highest_seq)` with 100% parity to `replay_events()`.
  - Preserves the 3-argument legacy signature via `_check_retention_workspace()` (`L160-L177`) and preserves `_fetch_and_filter_events()` returning `outcome.events[: self._max_events]`.

### 2.4 Wire Contract Preservation & Frontend Monotonic Cursor Sync
- **Backend Wire Contracts (`kanban/realtime/replay.py:50-90`, `570-611`; `docs/qa/KAN-801/contract-sample.json:1-155`):**
  - `ReplayedEvent.to_dict()`, `ReplayedEvent.to_sse_frame()`, `ReplayResult`, WebSocket `{"type": "resync_required", "latest_event_id": "..."}`, and SSE `event: resync_required\ndata: {"latest_event_id":"...","type":"resync_required"}\n\n` wire shapes remain 100% unchanged.
- **Frontend Client Consumption (`kanban/web/src/api/realtime.ts:465-478`):**
  - `RealtimeClient.handleFrame` (`case 'resync_required':`) monotonically advances `this.lastEventId` when `latest_event_id` is a valid positive ASCII integer string (`/^[1-9][0-9]*$/`, `<= MAX_EVENT_ID_LENGTH`, `BigInt(latestEventId) > BigInt(this.lastEventId)`), ignoring `'0'`, leading-zero, malformed, or regressive values while continuing to emit the internal `resync:<latestEventId>` invalidation event.

---

## 3. Test Coverage & Static Quality Gate Verification

- **Unit & Regression Tests (`docs/qa/KAN-801/unit-test-results.txt:1-38`):**
  - **Backend (`pytest -W error`):** **`133 passed in 161.42s`**, `0` failures, `0` warnings (`PYTEST_EXIT=0`) across `kanban/tests/realtime/test_sec_rltime_011.py` (`8` async tests covering authorized replay, `>500` and `>1,100` foreign-project bursts, `workspace:<ws_id>` RLS filtering, admin vs. single-project member vs. issue/notification scopes, standalone/production SSE & WS parity, exact `500` vs. `501` boundary under non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY`, partial retention expiry `<500` retained, full retention expiry `0` retained, foreign-only expired bursts, cross-workspace sequence gaps, and scan-cap fail-safes) plus the entire `kanban/tests/realtime/` suite.
  - **Backend Coverage:** `kanban/realtime/replay.py` = **`100%`** (`255` statements, `0` missed, `94` branches, `0` partial) - exceeds `>=95%`.
  - **Frontend (`vitest`):** **`49 passed`** (`VITEST_EXIT=0`), `kanban/web/src/api/realtime.ts` = **`99.12%` statements, `96.29%` branches, `98.33%` functions, `99.12%` lines** - exceeds `>=95%`.
- **Repo-Wide Static & Build Gates (`docs/qa/KAN-801/build-check.txt:1-78`):**
  - `ruff check .` -> `All checks passed!` (`EXIT=0`)
  - `ruff format --check .` -> `4345 files already formatted` (`EXIT=0`)
  - `mypy` -> `Success: no issues found in 1755 source files` (`EXIT=0`)
  - `lint-imports` -> `Contracts: 2 kept, 0 broken.` (`EXIT=0`)
  - `check_no_dashes --all` -> `EXIT=0`
  - `pnpm --dir kanban/web typecheck`, `lint`, `check:api`, `build` -> all `EXIT=0`.

---

## 4. Final Specialist Gate Decision

**Status:** **APPROVED**

`KAN-801` (`SEC-RLTIME-011`, `CWE-200`) at merged `main` commit `1f3f653fc7ecb422e3d254bd8a0bc723c58560bc` (`main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`) closes both the cross-project outbox sequence oracle and foreign-burst replay resync DoS fail-closed while preserving 100% of caller-scoped retention-expiry resync guarantees, WebSocket/SSE wire contracts, `100%` backend statement+branch coverage, and 0-error repo-wide build hygiene.
