## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/realtime/hub.py` | `L288-L347, L574-L575, L1307-L1309` | Primary Source |
| `kanban/api/sse.py` | `L45-L106, L168-L251, L340-L364` | Primary Source |
| `kanban/tests/realtime/test_sec_rltime_009.py` | `L1-L731` | Test |

---

# Reality-Checker Forensic Orientation: KAN-752 (SEC-RLTIME-009)

## Summary of Additive Security Hardening (`CWE-613`)
- **`SSEConnection` closed state, queue drain, and sentinel guarantee (`kanban/realtime/hub.py`):**
  - Added `closed: bool = False` on `SSEConnection` and `_enqueue_frame` helper rejecting any new frame once `self.closed` is `True` (enforced across `send_json`, `send_event`, `send_heartbeat`, and `_enqueue_frame`).
  - Added `_close_and_drain()` called by `SSEConnection.close()`, `RealtimeHub.unregister_connection()` (for `SSEConnection`), and synchronously inside `RealtimeHub.handle_security_event()` before yielding to `asyncio.gather()`: sets `self.closed = True`, drains all pending items via `self.queue.get_nowait()` until `asyncio.QueueEmpty`, and enqueues the `None` end-of-stream sentinel (`with contextlib.suppress(asyncio.QueueFull): self.queue.put_nowait(None)`).
  - Eliminated the `asyncio.gather` event-loop yield race between unregistration and SSE queue drain during session/principal revocation.
- **Cancellation-safe SSE endpoint & generator lifecycle (`kanban/api/sse.py`):**
  - `_bind_sse_channels` now catches `BaseException` (including `asyncio.CancelledError`) to unregister `conn.id` immediately on channel-resolution failures or mid-setup client disconnects.
  - Added `_is_connection_closed(conn)` checks in `_sse_event_generator` and `_stream_replay_frames` before yielding `: open\n\n`, before/after `replay_events`, before each replayed frame, before `await conn.queue.get()`, and immediately after waking from `await conn.queue.get()` (`if _is_connection_closed(conn) or msg is None: break`).
  - Added `_SSELifecycleIterator` and `_SSEStreamingResponse` (subclassing `StreamingResponse`) plus a `try/except BaseException` wrapper around `_bind_sse_channels` and response construction so `hub.unregister_connection(conn.id)` runs idempotently even if a client disconnects/cancels before `sse_event_generator` starts iterating or closes `body_iterator` directly, while preserving all `401`, `422`, and `429 CONNECTION_LIMIT_EXCEEDED` HTTP responses.

## Proof Artifacts in `docs/qa/KAN-752/`
- `git-diff.patch`: Unified diff generated via `git show --format="" HEAD -- kanban/`.
- `unit-test-results.txt`: Raw `-W error` pytest output across `kanban/tests/realtime/` (116 passed, 0 failed, 0 warnings; `kanban/api/sse.py`: 99% statement+branch coverage, `kanban/realtime/hub.py`: 97% statement+branch coverage, combined: 97%).
- `build-check.txt`: Raw outputs of `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`, and `uv run python -m scripts.check_no_dashes --all` (`EXIT=0`).
- `contract-sample.json`: Canonical authorized vs. full-queue revocation / pre-iteration abort contract examples. Screenshots: N/A - Non-UI Ticket.
- `changed-files-manifest.txt`: SHA-256 integrity manifest verified via `sha256sum -c`.
