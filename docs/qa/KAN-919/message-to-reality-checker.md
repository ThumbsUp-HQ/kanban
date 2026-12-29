# Verification Proof Packet: KAN-919 (Round 3)

**Call `repo_read_file` / `repo_view_image` in parallel on the compact 30-60 line slices below to verify all 5 target source files, all 3 mandatory test files, logs, UI specialist review, and live board screenshot.**

## Turn-1 Primary Source Files

| File | Range / Tool | Behavior Verified |
| :--- | :--- | :--- |
| `kanban/services/realtime_outbox.py` | `L680-L733` | Normalized `activity_event_type`, `issue_key`, `project_key`, `project_id`, `to_state_id`, `to_state_name`, safe `actor_label`, and explicit `WORK_COMPLETED` `verification_proof` `<= 7168`-byte compaction |
| `kanban/workflows/async_gate.py` | `L111-L155` | `_enqueue_gate_outbox_event` parity across `DISPATCH`, `GATE_PENDING`, `GATE_APPROVED`, `GATE_REJECTED`, `GATE_TIMED_OUT`, `GATE_CANCELLED` with byte-bounded payloads |
| `kanban/web/src/api/realtime.ts` | `L39-L85` | `SSE_EVENT_NAMES` registering `comment.*`, `link.*`, `workflow.gate.*`, `gate.*`, and `issue.transition_rejected` |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L257-L315` | `shouldProcessIssueUpdatedEvent` strict `project_key` / `resync_required` filtering, immediate card state move (`pendingStatePatchesRef`), and lock-and-trailing-refresh |
| `kanban/web/src/features/gates/useGateRealtimeSync.ts` | `L93-L148` | `resolveSyncedState` preserving real workflow state groups (`completed`, `cancelled`, `unstarted`, `backlog`, `started`) from cached states |
| `kanban/tests/realtime/test_board_activity_outbox_events.py` | `L695-L745` | `WORK_COMPLETED` transition resolution and `> 7168B` `verification_proof` compaction assertion (`<= MAX_PAYLOAD_BYTES`) |
| `kanban/web/src/api/__tests__/realtime.test.ts` | `L494-L553` | `bindQueryInvalidation` routing, `qk.objectLinks` invalidation, and flat `kb:issue-updated` detail verification |
| `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx` | `L890-L950` | `IssuesWorkspaceRoute` 9-event burst lock-and-trailing-refresh, immediate move, and cross-project event ignore |
| `docs/qa/KAN-919/unit-test-results.txt` | `L1-L49` | `KAN919_TESTS_PASSED`: pytest `3/3` (`realtime_outbox=96%` branch cov, `0` warnings, `EXIT=0`) + Vitest `3 files 97/97 PASSED` (`EXIT=0`) |
| `docs/qa/KAN-919/build-check.txt` | `L1-L53` | `ALL_8_GATES_PASSED`: `ruff`, `format`, `mypy`, `lint-imports --no-logo`, `typecheck`, `lint`, `check_no_dashes`, `secret_scan_gate` (all `EXIT=0`) |
| `docs/qa/KAN-919/ui-specialist-review.md` | `L1-L55` | Signed native `ux-architect` review (`APPROVED`) confirming all 3 live-Postgres Playwright PNGs (`01`..`03`) |
| `docs/qa/KAN-919/screenshots/01-board-live-sync-light-desktop.png` | `repo_view_image` | Live-Postgres + uvicorn Playwright capture (`1440x900` Light) after 9-event burst + `workflow.gate.approved`: `KAN-2` in `Done` `[data-state-group="completed"]` |

### Additional Proof Artifacts

- `docs/qa/KAN-919/api-specialist-review.md` (native `backend-architect` `APPROVED`)
- `docs/qa/KAN-919/git-diff.patch`
- `docs/qa/KAN-919/screenshots/02-board-live-sync-dark-tablet.png` (`1024x768` Dark)
- `docs/qa/KAN-919/screenshots/03-board-live-sync-light-mobile.png` (`390x844` Light)
