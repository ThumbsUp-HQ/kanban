## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/realtime/replay.py` | `L44-L48, L93-L619` | Primary Source |
| `kanban/web/src/api/realtime.ts` | `L456-L470` | Frontend Cursor Sync |
| `kanban/tests/realtime/test_sec_rltime_011.py` | `L1-L1178` | Backend Test |
| `kanban/web/src/api/realtime.test.ts` | `L825-L872` | Frontend Test |

---

# Reality-Checker Forensic Orientation: KAN-801 (SEC-RLTIME-011)

## Summary of Additive Security Hardening (`CWE-200`)
- **Caller-Scoped Outbox Replay & Bounded Batch Scanning (`kanban/realtime/replay.py`):**
  - Replaced workspace-wide `get_outbox_missed_count` and workspace-wide `latest_event_id` reporting in `OutboxReplayer.replay_events()` (`L570-L611`) with bounded paginated scanning (`_scan_authorized_events`, `L405-L469`; `_filter_and_authorize_rows`, `L381-L403`; `_evaluate_caller_replay`, `L471-L526`) over `fetch_replay_outbox_events` (`_MIN_SCAN_BATCH_SIZE = 500`, `_MAX_SCAN_BATCH_SIZE = 2000`, `_MAX_SCAN_BATCHES = 20`, `_ALL_HISTORY_MINUTES = 52_560_000`, batch limit `min(max(max_events + 1, 500), 2000)`).
  - Pre-filters raw rows by `workspace_id`, excluded client topics, `requires_object_id`, and caller-subscribed channels (`_build_candidate_event`, `L259-L313`; `_collect_batch_candidates`, `L315-L339`), then batch-authorizes uncached `target_id`s via `authorize_principal_objects` and workspace allowlisted topics via `authorize_workspace_principals` (`_authorize_batch_candidates`, `L341-L379`) using a shared per-request `_ReplayScanState` cache (`L93-L101`).
  - **Caller-Scoped Expired-Gap Check (`_evaluate_caller_replay`, `L471-L526`):** Queries `get_outbox_retention_stats` internally (`_fetch_retention_stats`, `L138-L158`) to compute `expired_upper_seq = (min_seq - 1) if min_seq > 0 else overall_max` (never exposing workspace-wide `max_seq`/`overall_max`). On the fast path (`last_seq >= expired_upper_seq`), skips expired scanning. When `last_seq < expired_upper_seq`, scans `(last_seq, expired_upper_seq]` with `_ALL_HISTORY_MINUTES`, authorizing rows `<= expired_upper_seq` through `_ReplayScanState`: foreign-only expired bursts (`600` restricted Project B events) yield `expired_missed = False`, while `>= 1` authorized expired event (or hitting `_MAX_SCAN_BATCHES`) sets `expired_missed = True` and updates `highest_authorized_seq` from both expired and retained authorized events.
  - `latest_event_id` is computed strictly as `max(last_seq, highest_authorized_seq)` across events matching the caller's authorized subscribed channels, eliminating the cross-project sequence/velocity oracle (`CWE-200`) across normal replay, partial/full retention expiry, `last_event_id="0"`, `> 500` authorized overflow, and scan-cap fail-safe.
  - Updated `_check_retention` (`L179-L203`) to delegate caller-scoped calls to `_evaluate_caller_replay` while preserving the 3-argument fallback (`_check_retention_workspace`, `L160-L177`) and `_fetch_and_filter_events` (`L528-L551`).
- **Frontend Monotonic `resync_required` Cursor Sync (`kanban/web/src/api/realtime.ts`):**
  - Updated `RealtimeClient.handleFrame` (`case 'resync_required':`, `L456-L470`) to advance `this.lastEventId` monotonically when `obj.latest_event_id` is a valid positive ASCII integer string (`<= MAX_EVENT_ID_LENGTH`), ignoring `'0'` and malformed values and preventing regression.

## Proof Artifacts in `docs/qa/KAN-801/`
- `git-diff.patch`: Cumulative unified diff from pre-KAN-801 commit `22f84baa08bde3f84160318618d7b16d996d6722` to current `HEAD` across `kanban/realtime/replay.py`, `kanban/tests/realtime/test_sec_rltime_011.py`, `kanban/web/src/api/realtime.ts`, and `kanban/web/src/api/realtime.test.ts`.
- `unit-test-results.txt`: Raw `-W error` pytest output across `kanban/tests/realtime/` (`133 passed, 0 failed, 0 warnings`; `kanban/realtime/replay.py`: `100%` statement+branch coverage - `255 stmts, 0 miss, 94 branch, 0 brpart`) plus Vitest `src/api/realtime.test.ts` (`49 passed, 0 failed`; `kanban/web/src/api/realtime.ts`: `99.12%` stmts, `96.29%` branch, `98.33%` funcs, `99.12%` lines).
- `build-check.txt`: Raw outputs of `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy` (`Success: no issues found in 1755 source files`), `uv run lint-imports` (`2 kept, 0 broken`), `uv run python -m scripts.check_no_dashes --all`, `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `pnpm --dir kanban/web check:api`, and `pnpm --dir kanban/web build` (all `EXIT=0`).
- `contract-sample.json`: Canonical authorized replay (including `<500` retained partial/full retention-expiry `resync_required` samples) vs. cross-project oracle/resync-DoS rejection examples. Screenshots: N/A - Non-UI Ticket.
- `changed-files-manifest.txt`: SHA-256 integrity manifest verified via `sha256sum -c`.
