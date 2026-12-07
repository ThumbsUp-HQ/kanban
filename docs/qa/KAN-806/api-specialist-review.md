# API Specialist Review - KAN-806 (`SEC-RLTIME-001`)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-806` - `[SEC-RLTIME-001][CRITICAL] Unbounded Synchronous WebSocket Fan-Out Allows Single Slow Client to Stall Global Hub and Revocation SLA`
- **Commit Audited:** `46637c74` (merged on `main`)
- **Files Audited:**
  - `kanban/realtime/hub.py`
  - `kanban/realtime/__init__.py`
  - `kanban/tests/realtime/test_sec_rltime_001.py`
  - `docs/qa/KAN-806/git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `contract-sample.json`
- **Verdict:** **APPROVED**

## 1. Bounded Per-Connection Queue & Dedicated Writer Isolation (`CWE-400` Closure)
- **Bounded Outbound Queue (`kanban/realtime/hub.py:L111-L278`):**
  - `WebSocketConnection` validates configuration bounds in `__post_init__` (`L137-L148`: `send_queue_maxsize >= 1` default `1024`, `send_timeout_s > 0` default `2.0s`, `close_timeout_s > 0` default `0.25s`).
  - `enqueue_raw` (`L222-L239`), `enqueue_json` (`L241-L244`), and `enqueue_event` (`L246-L248`) enqueue frames non-blockingly via `put_nowait`, preserving strict FIFO ordering per WebSocket connection. On `asyncio.QueueFull` (`L228-L237`), the connection is marked `_closed = True`, its queue is cleared, and `_schedule_eviction` (`L167-L173`) asynchronously unregisters and closes the socket with `WS_CLOSE_SLOW_CONSUMER = 4408` (`"SEND_QUEUE_FULL"`, exported in `kanban/realtime/__init__.py:L15`, `L43`).
  - `_writer_loop` (`L184-L220`) drains frames sequentially with `async with asyncio.timeout(self.send_timeout_s): await self.websocket.send_text(raw)` (`L194-L195`), evicting and closing slow or broken peers (`"WRITE_TIMEOUT"` / `"SEND_FAILED"`) without blocking the global hub.
  - `close()` (`L260-L277`) cancels the writer task and closes the underlying WebSocket under `asyncio.timeout(self.close_timeout_s)` so stalled TCP peers cannot hang shutdown or revocation.

## 2. Global Hub Fan-Out, Heartbeat Eviction, & `<= 250ms` Revocation SLA
- **Non-Blocking Fan-Out & Exception Isolation (`L967-L1150`):**
  - `dispatch_envelope` (`L1070-L1108`), `_dispatch_single_candidate` (`L1020-L1050`), and `_dispatch_notification_candidates` (`L985-L1017`) route WebSocket frames through `_send_event_nonblocking` / `_send_json_nonblocking` (`L967-L983`) with per-connection `try/except` isolation, ensuring one stalled or erroring socket never blocks or aborts delivery to healthy tenants.
  - `_broker_listener_loop` (`L1110-L1150`) routes `security.session_revoked` and `security.principal_deactivated` directly to `handle_security_event` (`L1123-L1127`) and isolates per-envelope failures (`L1137-L1143`) without triggering the 0.5s broker reconnect penalty.
  - `handle_security_event` (`L873-L908`) safely parses optional UUIDs (`_parse_optional_uuid`, `L76-L83`) and unregisters + closes matched connections concurrently via `asyncio.gather(..., return_exceptions=True)`, preserving the `<= 250ms` revocation SLA even under slow-client load.
- **Pong-Timeout Eviction & Bounded Drain (`L444-L498`, `L521-L525`, `L1152-L1182`):**
  - `_run_heartbeat_tick` (`L1152-L1182`) enqueues pings non-blockingly (`L1167`) and evicts stale connections exceeding `pong_timeout_s` (default `75.0s`) via `_evict_stale_pong_connection` (`L521-L525`, code `4408`, reason `"PONG_TIMEOUT"`).
  - `drain()` (`L444-L498`) enqueues `server.draining` non-blockingly and closes all active connections concurrently within `timeout_seconds`.
- **Wire Contract & Diagnostics Preserved:** Canonical event frames (`_build_event_payload`, `L61-L73`), SSE frames (`L294-L319`), and `subscribe_ack`/`ping`/`server.draining` contracts are unchanged; `get_diagnostics_snapshot` (`L377-L421`) adds non-breaking observability fields (`pong_timeout_s`, `slow_consumer_evictions`, `pong_timeout_evictions`).

## 3. Verification Evidence
- **Unit & Realtime Regression Suite (`docs/qa/KAN-806/unit-test-results.txt`):**
  - `75 passed in 71.63s` (`EXIT_CODE=0`) across `kanban/tests/realtime/test_sec_rltime_001.py` and `kanban/tests/realtime/`.
  - **Coverage:**
    - `kanban/realtime/__init__.py`: `5/5` stmts (`100%`).
    - `kanban/realtime/hub.py`: `675` stmts (`16` miss), `238` branches (`23` partial) -> `96%`.
    - Overall realtime suite coverage: `97%`.
- **Static & Policy Gates (`docs/qa/KAN-806/build-check.txt`, `EXIT_CODE=0`):**
  - `uv run ruff check .`: `All checks passed!`
  - `uv run ruff format --check .`: `3620 files already formatted`
  - `uv run mypy`: `Success: no issues found in 1541 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`1352 files, 5386 dependencies`)
  - `uv run python -m scripts.check_no_dashes --all`: passed.
- **Diff Hygiene (`docs/qa/KAN-806/git-diff.patch`):** Clean 1603-line unified diff scoped strictly to `KAN-806`.

## Final Verdict
**APPROVED** - Commit `46637c74` closes `SEC-RLTIME-001` (`CWE-400`) fail-closed by decoupling WebSocket writes into bounded per-connection queues with dedicated timeout-guarded writer tasks, isolating fan-out exceptions, enforcing pong-timeout eviction, and preserving the `<= 250ms` revocation SLA with `96%-100%` coverage and zero wire contract regressions.
