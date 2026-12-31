# Verification Proof Packet: KAN-919 (Round 5)

> **Auditor Note:** Always pass explicit `start_line`/`end_line` bounds when reading `viewRegistry.tsx` (2,564 lines) and `realtime.ts` (1,260 lines); never full-file read them. For a single 83-line verbatim summary of all key frontend hunks plus the `DEGEN` isolation test, read `docs/qa/KAN-919/primary-source-excerpts.md` (`L1-L83`).

**Turn-1 Primary Source Slices (208 lines total across all 8 code/test files; zero inline PNGs; `Screenshots: N/A - Non-UI Event Sync Ticket`).**

## Turn-1 Primary Source Files

| File | Range | Lines | Behavior Verified |
| :--- | :--- | :---: | :--- |
| `kanban/workflows/async_gate.py` | `L111-L128` | 18 | `_GATE_TOPIC_TO_ACTIVITY_EVENT` (all 6 `GateEventType` values) and `_enqueue_gate_outbox_event` |
| `kanban/services/realtime_outbox.py` | `L680-L702` | 23 | Normalized outbox envelope, `project_id`/`to_state_*`, `WORK_COMPLETED` `verification_proof` compaction |
| `kanban/web/src/api/realtime.ts` | `L51-L70` | 20 | `SSE_EVENT_NAMES` registering `comment.*`, `link.*`, `workflow.gate.*`, and `gate.updated` |
| `kanban/web/src/api/realtime.ts` | `L1191-L1206` | 16 | `bindQueryInvalidation` routing for `workflow.gate.*` / `gate.*` + `dispatchIssueUpdated(event)` |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L280-L286` | 7 | Strict `eventProjectKey === projectKey` filter (`shouldProcessIssueUpdatedEvent`) |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L752-L759` | 8 | `refreshLive` lock guard (`if (isRefreshing) { pendingRefresh = true; return; }`) with zero abort |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L803-L816` | 14 | `.finally` trailing refresh execution + `handleIssueUpdated` project-key guard |
| `kanban/web/src/features/gates/useGateRealtimeSync.ts` | `L99-L114` | 16 | `resolveSyncedState` preserving real workflow `matched.group` (`completed` on `Done`) |
| `kanban/tests/realtime/test_board_activity_outbox_events.py` | `L526-L538` | 13 | Gate outbox parity assertions (`GATE_PENDING`..`GATE_CANCELLED`) |
| `kanban/tests/realtime/test_board_activity_outbox_events.py` | `L723-L738` | 16 | `WORK_COMPLETED` `verification_proof` compaction (`<= MAX_PAYLOAD_BYTES`, `truncated=True`) |
| `kanban/web/src/api/__tests__/realtime.test.ts` | `L519-L535` | 17 | `SSE_EVENT_NAMES` coverage (`comment.*`, `link.*`, `workflow.gate.*`, `issue.transition_rejected`) |
| `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx` | `L1083-L1103` | 21 | 9-event burst lock-and-trailing-refresh, zero aborts, immediate state move, `issuesFetchCount === 3` |
| `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx` | `L1181-L1199` | 19 | Negative test: foreign `project_key: 'OTHER'` triggers zero refetches of mounted `DEGEN` board |

## Additional Proof Artifacts (Read On Demand)

- `docs/qa/KAN-919/primary-source-excerpts.md` (83-line verbatim line-numbered excerpts for `realtime.ts`, `viewRegistry.tsx`, `useGateRealtimeSync.ts`, and the `DEGEN` foreign-`project_key` test)
- `docs/qa/KAN-919/unit-test-results.txt` (verbatim stdout for `pytest -q -W error` w/ 96% branch cov on `realtime_outbox.py` and `vitest run realtime useGateRealtimeSync`, ending `EXIT_CODE=0`)
- `docs/qa/KAN-919/build-check.txt` (verbatim stdout for `make check`, `pnpm --dir kanban/web typecheck`, and `uv run python -m scripts.check_no_dashes --all`, ending `EXIT_CODE=0`)
- `docs/qa/KAN-919/git-diff.patch` (cumulative KAN-919 diff across all 8 files, including `DEGEN` test, excluding `docs/qa/` and unrelated sibling hunks)
- `docs/qa/KAN-919/api-specialist-review.md` (native `backend-architect` `APPROVED`)
- `docs/qa/KAN-919/ui-specialist-review.md` (native `ux-architect` `Verdict: APPROVED`, burst-sequence visual proof verified)
- `docs/qa/KAN-919/changed-files-manifest.txt` (SHA-256 manifest covering all 8 target/test files and QA packet artifacts)
- **Burst-Sequence Screenshots (`1440x900` Light, local `kanban/web/dist`, WS/SSE mocked `OPEN`, zero `Reconnecting...` toast; unlisted from Turn 1):**
  - `docs/qa/KAN-919/screenshots/01-pre-burst-backlog.png` (`fetchCount=1`, `aborted=0`: `DEGEN-1` in `Backlog 1`, `Done 0`)
  - `docs/qa/KAN-919/screenshots/02-mid-burst-immediate-move.png` (`fetchCount=2`, `aborted=0`: foreign `OTHER-42` ignored; 9-event burst moves `DEGEN-1` immediately to `Done 1` with `completed` emerald border & `Updated` chip while fetch #2 is still in flight)
  - `docs/qa/KAN-919/screenshots/03-post-trailing-reconciled.png` (`fetchCount=3`, `aborted=0`: single trailing refresh settles with `DEGEN-1` in `Done 1` showing approved gate badge & `Updated` chip)

## Extra Bounded Ranges (Optional Follow-Up)

- `kanban/workflows/async_gate.py`: call sites at `L606`, `L728`, `L751`, `L1184`, `L1302`, `L1566`, `L1913`, `L2031`
- `kanban/web/src/api/realtime.ts`: `L70-L77` (`gate.*` topics), `L1116-L1163` (`comment.*` & `link.*` `dispatchIssueUpdated`)
- `kanban/web/src/features/views/viewRegistry.tsx`: `L713-L714` (`isRefreshing` / `pendingRefresh` declarations), `L822-L834` (`pendingStatePatchesRef` immediate move)
- `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx`: `L1112-L1180` (`DEGEN` board test setup and foreign `OTHER` event list)
