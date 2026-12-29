# Verification Proof Packet: KAN-919

## Scope & Implementation Summary

| Surface | File & Exact Lines | Behavior Verified |
| :--- | :--- | :--- |
| Outbox Activity Enrichment | `kanban/services/realtime_outbox.py` (`L306-L720`) | Normalized `activity_event_type`, `issue_key`, `project_key`, `project_id`, `to_state_id`, `to_state_name`, safe `actor_label`, and `<= 7168`-byte `ensure_ascii=True` compaction on `WORK_COMPLETED` |
| Gate Outbox Parity | `kanban/workflows/async_gate.py` (`L111-L157`, `L589-L2023`) | Shared `_enqueue_gate_outbox_event` parity across `DISPATCH`, `PENDING`, `APPROVED`, `REJECTED`, `TIMED_OUT`, `CANCELLED` (real `hook_name` on `cancel()`) |
| Realtime Event Routing | `kanban/web/src/api/realtime.ts` (`L39-L82`, `L983-L1200`) | Registered `comment.*`, `link.*`, `workflow.gate.*`, `gate.*` in `SSE_EVENT_NAMES` & `bindQueryInvalidation`; `qk.objectLinks` invalidation; flat `kb:issue-updated` detail |
| Lock-and-Trailing-Refresh | `kanban/web/src/features/views/viewRegistry.tsx` (`L257-L370`, `L699-L830`) | Strict `project_key` / `resync_required` filtering, immediate card state move (`pendingStatePatchesRef`), lock-and-trailing-refresh with zero mid-flight abort thrashing |
| Gate State Group Sync | `kanban/web/src/features/gates/useGateRealtimeSync.ts` (`L54-L135`, `L235-L420`) | `inferStateGroup` + `resolveSyncedState` resolving real state `group` (`completed`, `cancelled`, `unstarted`, `backlog`, `started`) from cached states or catalog |
| Automated Tests | `kanban/tests/realtime/test_board_activity_outbox_events.py` (`L1-L873`), `kanban/web/src/api/__tests__/realtime.test.ts` (`L489-L708`), `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx` (`L714-L1079`) | 9+ activity categories, >7168B proof compaction, all `GateEventType.*`, 9-event burst trailing refresh, immediate card move, cross-project ignore, `Done` group preservation |

## Verification & Coverage Evidence

- **Backend Tests (`docs/qa/KAN-919/unit-test-results.txt`):**
  - `uv run pytest kanban/tests/realtime/test_board_activity_outbox_events.py -W error --cov=kanban.services.realtime_outbox --cov-branch --cov-report=term-missing`: `3 passed in 1.76s` (`0` failures, `0` warnings), `kanban/services/realtime_outbox.py` coverage `96%` (`346` stmts, `4` miss).
  - `uv run pytest kanban/tests/services/test_realtime_outbox.py -W error`: `9 passed in 0.17s`.
  - `uv run pytest kanban/tests/workflows/test_async_gate.py -W error`: `19 passed in 9.62s`.
- **Frontend Tests (`docs/qa/KAN-919/unit-test-results.txt`):**
  - `pnpm --dir kanban/web test:unit realtime useGateRealtimeSync`: `8` test files passed, `126` tests passed (`0` failures).
  - `pnpm --dir kanban/web test:unit viewRegistry ViewSwitchNoBlanking paginationMergeIntegration`: `3` test files passed, `82` tests passed (`0` failures).
- **Static & Security Checks (`docs/qa/KAN-919/build-check.txt`):**
  - `uv run ruff check`, `uv run ruff format --check`, `uv run mypy` (`1924` files), `uv run lint-imports` (`2 kept, 0 broken`), `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `python3 scripts/check_no_dashes.py --all`, `python3 scripts/ci/secret_scan_gate.py --full-history`: all exited `0`.
- **Artifacts & Specialist Reviews:**
  - `docs/qa/KAN-919/git-diff.patch`
  - `docs/qa/KAN-919/unit-test-results.txt`
  - `docs/qa/KAN-919/build-check.txt`
  - `docs/qa/KAN-919/api-specialist-review.md`
  - `docs/qa/KAN-919/ui-specialist-review.md`
- **Screenshots:** `N/A - Non-UI Event Sync Ticket`
