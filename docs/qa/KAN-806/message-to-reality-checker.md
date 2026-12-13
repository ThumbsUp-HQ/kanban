## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/realtime/__init__.py` | `L12-L18, L40-L46` | Primary Source |
| `kanban/realtime/hub.py` | `L29-L1579` | Primary Source |
| `kanban/tests/realtime/test_sec_rltime_001.py` | `L1-L875` | Test |

---

# Reality-Checker Forensic Orientation: KAN-806 (`SEC-RLTIME-001`)

## Summary of Additive Security Hardening
- **Finding Closed:** `SEC-RLTIME-001` (`CWE-400`, Critical) - Unbounded synchronous WebSocket fan-out and missing pong-timeout eviction in `kanban/realtime/hub.py`.
- **Target Files Modified/Added:**
  - `kanban/realtime/hub.py`
  - `kanban/realtime/__init__.py` (export `WS_CLOSE_SLOW_CONSUMER`)
  - `kanban/tests/realtime/test_sec_rltime_001.py`

## Key Controls Implemented
1. **Bounded Per-Connection Outbound Queue & Dedicated Writer Task (`WebSocketConnection`):**
   - Added `send_queue_maxsize` (default `1024`), `send_timeout_s` (default `2.0`), and `close_timeout_s` (default `0.25`) with fail-closed `__post_init__` validation (`ValueError` on non-positive values).
   - `enqueue_raw` / `enqueue_json` / `enqueue_event` perform non-blocking `send_queue.put_nowait(...)` and ensure a single per-connection `_writer_loop` task drains frames sequentially under `asyncio.timeout(self.send_timeout_s)`.
   - On `asyncio.QueueFull` (`SEND_QUEUE_FULL`), `TimeoutError` (`WRITE_TIMEOUT`), or send failure (`SEND_FAILED`), the connection is marked closed, its queue is cleared, it is unregistered from `RealtimeHub`, and its socket is closed with `WS_CLOSE_SLOW_CONSUMER` (`4408`, preserving browser reconnect/SSE fallback semantics in `kanban/web/src/api/realtime.ts`).
2. **Non-Blocking Fan-Out, Exception Isolation, and <= 250ms Revocation SLA (`RealtimeHub`):**
   - `dispatch_envelope`, `_dispatch_notification_candidates`, and `drain` enqueue WebSocket frames without awaiting socket writes directly and isolate exceptions per connection (`_dispatch_single_candidate`) and per broker envelope (`_broker_listener_loop`).
   - `handle_security_event` safely parses optional UUIDs and unregisters/closes all matching connections concurrently with bounded `close_timeout_s`, keeping `security.session_revoked` / `security.principal_deactivated` enforcement under 250ms even with stalled peers.
3. **Heartbeat Non-Blocking & `last_pong_at` Eviction (`_run_heartbeat_tick`):**
   - Enqueues `{"type": "ping"}` without awaiting socket writes and evicts connections whose `(now - conn.last_pong_at).total_seconds() > self._pong_timeout_s` (default `75.0s`) with `WS_CLOSE_SLOW_CONSUMER` (`4408`, reason `"PONG_TIMEOUT"`).

## Verification Proof Index
- `docs/qa/KAN-806/git-diff.patch`: Scoped unified diff for `KAN-806` (`kanban/realtime/__init__.py`, `kanban/realtime/hub.py`, `kanban/tests/realtime/test_sec_rltime_001.py`).
- `docs/qa/KAN-806/unit-test-results.txt`: `uv run pytest kanban/tests/realtime/test_sec_rltime_001.py kanban/tests/realtime/ -q -W error --cov=kanban.realtime --cov=kanban.tests.realtime.test_sec_rltime_001 --cov-report=term-missing` -> `75 passed in 71.63s`, `0` warnings (`kanban/realtime/hub.py` 96%, `kanban/realtime/__init__.py` 100%, `kanban/tests/realtime/test_sec_rltime_001.py` 99%).
- `docs/qa/KAN-806/build-check.txt` and `docs/qa/KAN-806/build-or-typecheck.txt`: `ruff check .`, `ruff format --check .`, `mypy` (1541 source files), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exited `0`.
- `docs/qa/KAN-806/contract-sample.json`: Canonical wire payloads for happy-path delivery, slow-consumer eviction (`4408`), and security revocation (`4401`).
- `docs/qa/KAN-806/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
