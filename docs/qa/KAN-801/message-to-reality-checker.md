## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/realtime/replay.py` | `L44-L47, L91-L518` | Primary Source |
| `kanban/tests/realtime/test_sec_rltime_011.py` | `L1-L915` | Test |

---

# Reality-Checker Forensic Orientation: KAN-801 (SEC-RLTIME-011)

## Summary of Additive Security Hardening (`CWE-200`)
- **Caller-Scoped Outbox Replay & Bounded Batch Scanning (`kanban/realtime/replay.py`):**
  - Replaced workspace-wide `get_outbox_missed_count` and workspace-wide `latest_event_id` reporting in `OutboxReplayer.replay_events()` (`L463-L517`) with bounded paginated scanning (`_scan_authorized_events`, `L359-L422`) over `fetch_replay_outbox_events` (`_MIN_SCAN_BATCH_SIZE = 500`, `_MAX_SCAN_BATCH_SIZE = 2000`, `_MAX_SCAN_BATCHES = 20`, batch limit `min(max(max_events + 1, 500), 2000)`).
  - Pre-filters raw rows by `workspace_id`, excluded client topics, `requires_object_id`, and caller-subscribed channels (`_build_candidate_event`, `L237-L291`; `_collect_batch_candidates`, `L293-L317`), then batch-authorizes uncached `target_id`s via `authorize_principal_objects` and workspace allowlisted topics via `authorize_workspace_principals` (`_authorize_batch_candidates`, `L319-L357`) using a per-request `_ReplayScanState` cache (`L91-L100`).
  - `latest_event_id` is computed strictly as `max(last_seq, highest_authorized_seq)` across events matching the caller's authorized subscribed channels, eliminating the cross-project sequence/velocity oracle (`CWE-200`) both during normal replay and on `resync_required=True` responses (including `last_event_id="0"`, `> 500` authorized overflow, and scan-cap fail-safe).
  - Foreign-project bursts (`> 500` or `> 1000` events in restricted or unsubscribed projects) are filtered out per batch without counting toward `self._max_events` (`500`), preventing cross-project replay resync DoS while still delivering subsequent authorized events in quiet subscribed projects (`seq_a2 > seq_b_last`).
  - Updated `_check_retention` (`L148-L180`) to accept optional `principal_id` and `channel_set` for caller-scoped retention checks while preserving the 3-argument fallback (`_check_retention_workspace`, `L115-L146`) and `_fetch_and_filter_events` (`L424-L443`) / `replay_events` signatures with zero edits to `kanban/realtime/hub.py` or `kanban/api/sse.py`.

## Proof Artifacts in `docs/qa/KAN-801/`
- `git-diff.patch`: Unified diff generated via `git show --format="" HEAD -- kanban/`.
- `unit-test-results.txt`: Raw `-W error` pytest output across `kanban/tests/realtime/test_sec_rltime_011.py` and `kanban/tests/realtime/` (`121 passed, 0 failed, 0 warnings`; `kanban/realtime/replay.py`: `100%` statement+branch coverage - `218 stmts, 0 miss, 88 branch, 0 brpart`).
- `build-check.txt`: Raw outputs of `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy kanban/realtime/replay.py kanban/tests/realtime/test_sec_rltime_011.py`, `uv run lint-imports` (`2 kept, 0 broken`), and `uv run python -m scripts.check_no_dashes --all` (`EXIT=0`). Note: repo-wide `mypy` reports only 4 pre-existing errors in untouched `kanban/tests/ops/test_sec_opsio_007.py` from base commit `d5bf8876`.
- `contract-sample.json`: Canonical authorized replay vs. cross-project oracle/resync-DoS rejection examples. Screenshots: N/A - Non-UI Ticket.
- `changed-files-manifest.txt`: SHA-256 integrity manifest verified via `sha256sum -c`.
