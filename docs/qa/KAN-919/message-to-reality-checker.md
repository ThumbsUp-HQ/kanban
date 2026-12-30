# Verification Proof Packet: KAN-919 (Round 5)

**Call `repo_read_file` in parallel on the lean slices below (616 lines total across source, tests, and raw logs; no inline PNGs in Turn 1).**

## Turn-1 Primary Source Files

| File | Range / Tool | Behavior Verified |
| :--- | :--- | :--- |
| `kanban/workflows/async_gate.py` | `L111-L155` | `_GATE_TOPIC_TO_ACTIVITY_EVENT` (all 6 `GateEventType` values) and `_enqueue_gate_outbox_event` |
| `kanban/workflows/async_gate.py` | `L606-L612` | Call site 1/8: `GATE_DISPATCH` (`_open_next_agent_invocation` chained hook) |
| `kanban/workflows/async_gate.py` | `L728-L734` | Call site 2/8: `GATE_DISPATCH` (`AgentGateDispatcher.dispatch` initial hook) |
| `kanban/workflows/async_gate.py` | `L751-L757` | Call site 3/8: `GATE_PENDING` (`AgentGateDispatcher.dispatch`) |
| `kanban/workflows/async_gate.py` | `L1184-L1190` | Call site 4/8: `GATE_REJECTED` (`GateCoordinator.record_decision` rejection) |
| `kanban/workflows/async_gate.py` | `L1302-L1308` | Call site 5/8: `GATE_CANCELLED` (`GateCoordinator.record_decision` stale snapshot) |
| `kanban/workflows/async_gate.py` | `L1566-L1572` | Call site 6/8: `GATE_APPROVED` (`GateCoordinator.record_decision` approval) |
| `kanban/workflows/async_gate.py` | `L1913-L1919` | Call site 7/8: `GATE_TIMED_OUT` / `GATE_REJECTED` (`GateCoordinator.record_failure`) |
| `kanban/workflows/async_gate.py` | `L2031-L2037` | Call site 8/8: `GATE_CANCELLED` (`GateCoordinator.cancel` operator cancel) |
| `kanban/services/realtime_outbox.py` | `L680-L718` | Normalized outbox envelope, `project_id`/`to_state_*`, and `WORK_COMPLETED` `verification_proof` compaction (`<= 7168B`) |
| `kanban/web/src/api/realtime.ts` | `L39-L83` | `SSE_EVENT_NAMES` registering `comment.*`, `link.*`, `workflow.gate.*`, `gate.*`, and `issue.transition_rejected` |
| `kanban/web/src/api/realtime.ts` | `L1115-L1163` | `bindQueryInvalidation` routing for `comment.*` and `link.*` (`qk.objectLinks`) + `kb:issue-updated` |
| `kanban/web/src/api/realtime.ts` | `L1188-L1206` | `bindQueryInvalidation` routing for `workflow.gate.*` and `gate.*` + `kb:issue-updated` |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L713-L716` | `isRefreshing` and `pendingRefresh` lock-and-trailing-refresh state flags |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L753-L760` | `refreshLive` lock guard (`if (isRefreshing) { pendingRefresh = true; return; }`) with zero mid-flight abort |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L799-L835` | `.finally` trailing refresh execution + `handleIssueUpdated` immediate `pendingStatePatchesRef` card move |
| `kanban/web/src/features/gates/useGateRealtimeSync.ts` | `L93-L135` | `resolveSyncedState` preserving real workflow state groups from cached states |
| `kanban/tests/realtime/test_board_activity_outbox_events.py` | `L527-L539` | Gate outbox parity assertions for `GATE_PENDING`, `GATE_APPROVED`, `GATE_REJECTED`, `GATE_TIMED_OUT`, `GATE_CANCELLED` |
| `kanban/tests/realtime/test_board_activity_outbox_events.py` | `L720-L740` | `WORK_COMPLETED` `verification_proof` `> 7168B` compaction assertion (`<= MAX_PAYLOAD_BYTES`) |
| `kanban/web/src/api/__tests__/realtime.test.ts` | `L518-L540` | `SSE_EVENT_NAMES` coverage (`comment.*`, `link.*`, `workflow.gate.*`, `issue.transition_rejected`) |
| `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx` | `L1083-L1110` | 9-event burst lock-and-trailing-refresh, zero aborts, immediate state move, `issuesFetchCount === 3` |
| `docs/qa/KAN-919/unit-test-results.txt` | `L1-L113` | Raw verbatim `pytest` (outbox 96% branch cov, `-W error`, 22/22 async gate) and `vitest` (3 files, 97/97) stdout |
| `docs/qa/KAN-919/build-check.txt` | `L1-L70` | Raw verbatim `ruff`, `format`, `mypy`, `lint-imports`, `typecheck`, `eslint`, `vite build`, `check_no_dashes`, `secret_scan_gate`, `ls -1` stdout |

## Additional Proof Artifacts (Turn-2 Screenshots)

- `docs/qa/KAN-919/api-specialist-review.md` (native `backend-architect` `APPROVED`)
- `docs/qa/KAN-919/ui-specialist-review.md` (native `ux-architect` `APPROVED`, `N/A - Non-UI Event Sync Ticket`)
- `docs/qa/KAN-919/git-diff.patch`
- `docs/qa/KAN-919/changed-files-manifest.txt`
- `docs/qa/KAN-919/screenshots/01-board-live-sync-light-desktop.png` (supplemental live-Postgres capture, `1440x900` Light)
- `docs/qa/KAN-919/screenshots/02-board-live-sync-dark-tablet.png` (supplemental live-Postgres capture, `1024x768` Dark)
- `docs/qa/KAN-919/screenshots/03-board-live-sync-light-mobile.png` (supplemental live-Postgres capture, `390x844` Light)

Extra context ranges (read on demand): `kanban/web/src/api/realtime.ts` `L1045-L1095` (`invalidateLinkObjectKeys` + `issue.transition_rejected` routing at `L1069`), `kanban/web/src/features/views/viewRegistry.tsx` `L257-L340` (`shouldProcessIssueUpdatedEvent` + `extractImmediateTransitionPatch`) and `L618-L620` (`pendingStatePatchesRef` declaration), and `kanban/web/src/api/__tests__/realtime.test.ts` `L658-L678` (`qk.objectLinks` invalidation assertions).
