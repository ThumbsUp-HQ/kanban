## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/ws.py` | `L9-L19, L42-L94, L365-L377, L397-L406, L449-L476` | Primary Source |
| `kanban/realtime/hub.py` | `L22-L1220` | Primary Source |
| `kanban/realtime/replay.py` | `L14-L20, L211-L219, L240-L284` | Primary Source |
| `kanban/realtime/rls_filter.py` | `L22-L28, L245-L300` | Primary Source |
| `kanban/tests/realtime/test_sec_rltime_002.py` | `L1-L806` | Test |

---

# Reality-Checker Forensic Orientation: KAN-807 (`SEC-RLTIME-002`)

## Summary of Additive Security Hardening
- **Finding Closed:** `SEC-RLTIME-002` (`CWE-400`, Critical) - Unthrottled WebSocket `subscribe` frames and N+1 SQL queries in `authorize_event_recipients` and `OutboxReplayer` enabling authenticated PostgreSQL pool exhaustion.
- **Target Files Modified/Added:**
  - `kanban/realtime/rls_filter.py`
  - `kanban/realtime/replay.py`
  - `kanban/realtime/hub.py`
  - `kanban/api/ws.py`
  - `kanban/tests/realtime/test_sec_rltime_002.py`

## Key Controls Implemented
1. **Single Batched RLS Queries (`kanban/realtime/rls_filter.py`, `kanban/realtime/replay.py`):**
   - Replaced the N+1 candidate loop in `authorize_event_recipients` with a single batched SQL query against `effective_resource_access` joined with `principals` (`p.status = 'ACTIVE'`, `p.workspace_id = :ws_id`, `(era.allow_mask & 1) = 1`, `(era.deny_mask & 1) = 0`, plus `app.credential_capability_mask` and `app.agent_principal_id` OBO checks), keeping query count `O(1)` (`<= 4` SQL statements even for 33+ candidates from a `principal_id = uuid(0)` broker session).
   - Added `authorize_principal_objects` using a single `unnest(CAST(:obj_ids AS uuid[]))` + `app_has_object_capability(oid, 1)` query and updated `OutboxReplayer._fetch_and_filter_events` to collect all candidate events first and batch-authorize all fetched `object_id`/`project_id` targets in one call.
2. **Batched Channel Resolution & Newly-Subscribed-Only Replay (`kanban/realtime/hub.py`):**
   - Added `_resolve_channels_batch` (with `_batch_resolve_slugs_and_keys`, `_batch_resolve_issue_keys`, and `_classify_channel_request`) to deduplicate channels, batch-resolve workspace slugs / project keys / issue keys, and batch-authorize all project/issue/doc UUIDs via `authorize_principal_objects` in `O(1)` SQL round-trips (`<= 10` total queries for 64 channels + 40 replayed events).
   - Updated `handle_subscribe` to track `newly_subscribed_channels` and pass only newly added channels to `self._replayer.replay_events(...)`, eliminating redundant replay of previously subscribed channels.
3. **Per-Connection WS Rate Limiting (`kanban/api/ws.py`):**
   - Added `_SlidingWindowRateLimiter` enforcing `MAX_WS_FRAMES_PER_WINDOW = 120`, `MAX_WS_SUBSCRIBE_PER_WINDOW = 10`, and `MAX_WS_REPLAY_PER_WINDOW = 5` per `WS_RATE_LIMIT_WINDOW_S = 10.0s`, failing closed BEFORE opening any DB session with canonical `RATE_LIMIT_EXCEEDED` error frames and closing abusive sockets (`4429 RATE_LIMIT_EXCEEDED`) after `MAX_WS_RATE_LIMIT_STRIKES = 5` or inbound frame floods.

## Verification Proof Index
- `docs/qa/KAN-807/git-diff.patch`: Scoped unified diff against `fix/KAN-806-ws-fanout-stall` containing only KAN-807 changes.
- `docs/qa/KAN-807/unit-test-results.txt`: `uv run pytest kanban/tests/realtime/test_sec_rltime_002.py kanban/tests/realtime/ -q -W error --cov=kanban.realtime --cov=kanban.api.ws --cov=kanban.tests.realtime.test_sec_rltime_002 --cov-report=term-missing` -> `81 passed in 72.08s`, `0` warnings (`kanban/realtime/rls_filter.py` 100%, `kanban/realtime/replay.py` 99%, `kanban/realtime/hub.py` 96%, `kanban/api/ws.py` 96%, `kanban/realtime/__init__.py` 100%, `kanban/tests/realtime/test_sec_rltime_002.py` 100%).
- `docs/qa/KAN-807/build-check.txt` and `docs/qa/KAN-807/build-or-typecheck.txt`: `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` all exited `0`.
- `docs/qa/KAN-807/contract-sample.json`: Canonical wire payloads and query-count/rate-limit bounds.
- `docs/qa/KAN-807/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
