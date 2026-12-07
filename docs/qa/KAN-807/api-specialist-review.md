# API Specialist Review - KAN-807 (`[SEC-RLTIME-002][CRITICAL]`)

- **Ticket:** `KAN-807` - Unthrottled WebSocket Subscribe Frame and N+1 `authorize_event_recipients` Queries Enable DB Pool Exhaustion
- **Commit Reviewed:** `60d136cc` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `60d136cc` eliminates the `CWE-400` authenticated DB-pool exhaustion amplification vector on `/ws` while preserving live WebSocket/SSE board updates, cursor replay, `@mention` notifications, and anti-enumeration semantics:

1. **Per-Connection WebSocket Sliding-Window Rate Limits (`kanban/api/ws.py`):** Adds `_SlidingWindowRateLimiter` (`L43-L66`) with `MAX_WS_FRAMES_PER_WINDOW=120`, `MAX_WS_SUBSCRIBE_PER_WINDOW=10`, `MAX_WS_REPLAY_PER_WINDOW=5`, `MAX_WS_RATE_LIMIT_STRIKES=5`, and `WS_RATE_LIMIT_WINDOW_S=10.0` (`L36-L40`). In `handle_ws_connection` (`L269-L274`, `L292-L294`, `L328-L347`), frame floods close immediately with `WS_CLOSE_CONNECTION_LIMIT` (`RATE_LIMIT_EXCEEDED`), and subscribe/replay bursts return structured `{"type": "error", "code": "RATE_LIMIT_EXCEEDED", "req_id": ...}` frames before closing after 5 strikes.
2. **O(1) Batched Channel Resolution & Newly-Subscribed-Only Replay (`kanban/realtime/hub.py`):** `_resolve_channels_batch` (via `_classify_channel_request`, `_batch_resolve_slugs_and_keys`, `_batch_resolve_issue_keys`, and `authorize_principal_objects`) collapses 64-channel subscribe resolution from up to 128 sequential SQL queries into O(1) batched queries. `handle_subscribe` tracks `newly_subscribed_channels` and replays only newly added channels rather than re-replaying all `conn.subscribed_channels`.
3. **Batched Replay Authorization (`kanban/realtime/replay.py`):** `_fetch_and_filter_events` collects candidate events and target IDs in a single pass and executes one batched `authorize_principal_objects` call instead of calling `authorize_event_recipients` per row (eliminating up to 1,000 sequential SQL round-trips per replay).
4. **Batched Delivery-Time RLS Filter (`kanban/realtime/rls_filter.py`):** `authorize_event_recipients` (`L115-L227`) replaces the per-candidate N+1 loop with a single batched SQL query against `effective_resource_access` joined with `principals`, enforcing `p.status = 'ACTIVE'`, `p.workspace_id = :ws_id`, `(era.allow_mask & 1) = 1 AND (era.deny_mask & 1) = 0`, `app.credential_capability_mask`, and `app.agent_principal_id` OBO intersection. Adds `authorize_principal_objects` (`L230-L259`) using `unnest(CAST(:obj_ids AS uuid[]))` with `app_has_object_capability(oid, 1)`.

---

## API Contract, Error Codes & Verification Evidence

- **Wire Compatibility:** Existing `subscribe`, `subscribed`, `ping`/`pong`, `event`, and `resync_required` frames are unchanged; throttling introduces canonical `{"type": "error", "code": "RATE_LIMIT_EXCEEDED", ...}` frames and `WS_CLOSE_CONNECTION_LIMIT` closure.
- **Tests & Coverage (`docs/qa/KAN-807/unit-test-results.txt`, `EXIT_CODE=0`):**
  - `kanban/tests/realtime/test_sec_rltime_002.py` + `kanban/tests/realtime/`: **81 passed in 72.08s** (`TOTAL: 1485 stmts, 456 branches -> 97%`).
  - Touched module coverage: `kanban/realtime/rls_filter.py` **100%**, `kanban/realtime/replay.py` **99%**, `kanban/realtime/hub.py` **96%**, `kanban/api/ws.py` **96%**, `kanban/tests/realtime/test_sec_rltime_002.py` **100%**.
- **Static Gates (`docs/qa/KAN-807/build-check.txt`, `EXIT_CODE=0`):** `ruff check`, `ruff format --check` (`3623 files`), `mypy` (`1542 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `scripts.check_no_dashes --all`.

## Final Verdict

**APPROVED** - Commit `60d136cc` cleanly closes `SEC-RLTIME-002` with O(1) batched SQL authorization, newly-subscribed-only replay, per-connection rate limiting, and `96%-100%` coverage across all touched modules.
