# Verification Proof Packet: KAN-919 (Round 2 Remediation on `fix/kan919-r2`)

> **Auditor Note:** Always pass explicit `start_line`/`end_line` bounds when reading `viewRegistry.tsx` (2,572 lines) and `realtime.ts` (1,262 lines); never full-file read them. For a single 83-line verbatim summary of key frontend hunks plus the `DEGEN` isolation test, read `docs/qa/KAN-919/primary-source-excerpts.md` (`L1-L83`).

## Round 2 Bounce Fixes (`fix/kan919-r2`, branched from `3d2dfb6f0`)

1. **`sticky_payload` spoofing fix (`kanban/services/realtime_outbox.py:L631-L656`):**
   - Excluded `id`, `key`, `issue_key`, `project_key`, `activity_event_type`, and `actor_label` when spreading `raw_payload` into `sticky_payload`, matching the `outbox_payload` pattern at `L690-L702`.
   - Replaced `setdefault` with explicit assignment for resolved `sticky_project_id` and `sticky_project_key` so DB/identity-map resolved project context always overrides caller-supplied values.
   - Added negative unit test `test_sticky_outbox_payload_cannot_be_spoofed_by_raw_payload` at `kanban/tests/realtime/test_board_activity_outbox_events.py:L895-L955` proving spoofed `id`, `key`, `issue_key`, `project_key`, `project_id`, `activity_event_type`, and `actor_label` cannot override trusted routing metadata (with `resolve_actor_label` monkeypatched to `"@trusted-actor"` to isolate the `sticky_payload` merge filter from `resolve_actor_label`'s input precedence).
2. **`resolveSyncedState` absent-`cachedStates` fallback verification (`kanban/web/src/features/gates/useGateRealtimeSync.ts:L93-L135`):**
   - Verified all absent-cache fallback branches in `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx:L752-L865`: `sameState === false` (`Done` -> `completed`), `issue.state` absent + `fallbackName` present (`NOHYPHEN` -> `started`), `sameState === true` (`KAN-43` preserves `name`, `group`, `color_hex`), and `issue.state` absent + `fallbackName` absent (`KAN-44` returns `undefined`).
3. **Burst-sequence visual proof verification (`docs/qa/KAN-919/screenshots/`):**
   - Confirmed all three tracked `1440x900` Light screenshots exist in-tree, are valid PNGs, and visually match their descriptions: `01-pre-burst-backlog.png`, `02-mid-burst-immediate-move.png`, and `03-post-trailing-reconciled.png`.

## Primary Source Slices

| File | Range | Behavior Verified |
| :--- | :--- | :--- |
| `kanban/workflows/async_gate.py` | `L111-L128` | `_GATE_TOPIC_TO_ACTIVITY_EVENT` (all 6 `GateEventType` values) and `_enqueue_gate_outbox_event` |
| `kanban/services/realtime_outbox.py` | `L631-L656` | `sticky_payload` excludes routing metadata keys from `raw_payload` spread; resolved `project_id`/`project_key` overwrite |
| `kanban/services/realtime_outbox.py` | `L690-L714` | Normalized `outbox_payload` envelope, `project_id`/`to_state_*`, `WORK_COMPLETED` `verification_proof` compaction |
| `kanban/web/src/api/realtime.ts` | `L39-L77` | `SSE_EVENT_NAMES` registering `comment.*`, `link.*`, `workflow.gate.*`, and `gate.*` |
| `kanban/web/src/api/realtime.ts` | `L1191-L1207` | `bindQueryInvalidation` routing for `workflow.gate.*` / `gate.*` + `dispatchIssueUpdated(event)` |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L266-L286` | Strict `eventProjectKey === projectKey` filter (`shouldProcessIssueUpdatedEvent`) |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L752-L759` | `refreshLive` lock guard (`if (isRefreshing) { pendingRefresh = true; return; }`) with zero abort |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L803-L816` | `.finally` trailing refresh execution + `handleIssueUpdated` project-key guard |
| `kanban/web/src/features/gates/useGateRealtimeSync.ts` | `L93-L135` | `resolveSyncedState` matched-cache and absent-cache fallback branches |
| `kanban/tests/realtime/test_board_activity_outbox_events.py` | `L526-L538` | Gate outbox parity assertions (`GATE_PENDING`..`GATE_CANCELLED`) |
| `kanban/tests/realtime/test_board_activity_outbox_events.py` | `L723-L738` | `WORK_COMPLETED` `verification_proof` compaction (`<= MAX_PAYLOAD_BYTES`, `truncated=True`) |
| `kanban/tests/realtime/test_board_activity_outbox_events.py` | `L895-L955` | Negative test: caller-supplied routing metadata cannot spoof `sticky_payload` |
| `kanban/web/src/api/__tests__/realtime.test.ts` | `L519-L535` | `SSE_EVENT_NAMES` coverage (`comment.*`, `link.*`, `workflow.gate.*`, `issue.transition_rejected`) |
| `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx` | `L752-L865` | `resolveSyncedState` absent-`cachedStates` fallback coverage (`Done`, `NOHYPHEN`, `KAN-43`, `KAN-44`) |
| `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx` | `L1155-L1244` | Negative test: foreign `project_key: 'OTHER'` triggers zero refetches of mounted `DEGEN` board |

## Verification Logs & Proof Artifacts

- `docs/qa/KAN-919/unit-test-results.txt`: verbatim stdout/stderr for `pytest -q -W error --cov=kanban.services.realtime_outbox --cov-branch --cov-report=term-missing kanban/tests/realtime/test_board_activity_outbox_events.py` (`4 passed in 1.90s`, **97% branch coverage**, `PYTEST_EXIT_CODE=0`) and `vitest run src/api/__tests__/realtime.test.ts src/features/gates/__tests__/useGateRealtimeSync.test.tsx` (`2 passed`, `29 passed`, `VITEST_EXIT_CODE=0`), ending `OVERALL_UNIT_TEST_EXIT_CODE=0`.
- `docs/qa/KAN-919/build-check.txt`: verbatim stdout/stderr for `ruff check` (`0`), `ruff format --check` (`0`), `mypy` (`0`), `lint-imports` (`0`, 2 kept / 0 broken), `tsc --noEmit` (`0`), and `uv run python -m scripts.check_no_dashes --all` (`0`), ending `OVERALL_BUILD_CHECK_EXIT_CODE=0`.
- `docs/qa/KAN-919/git-diff.patch`: `fix/kan919-r2` diff against base `3d2dfb6f0` (excluding `docs/qa/KAN-919/`).
- `docs/qa/KAN-919/api-specialist-review.md` & `docs/qa/KAN-919/ui-specialist-review.md`: prior specialist reviews retained unchanged (fresh specialist sign-off to be executed post-merge if requested).
- `docs/qa/KAN-919/changed-files-manifest.txt`: SHA-256 manifest computed last covering all 8 source/test files and QA packet artifacts, verified with `sha256sum -c`.
- **Burst-Sequence Screenshots (`1440x900` Light, tracked in git):**
  - `docs/qa/KAN-919/screenshots/01-pre-burst-backlog.png` (`DEGEN-1` in `Backlog 1`, `Done 0`)
  - `docs/qa/KAN-919/screenshots/02-mid-burst-immediate-move.png` (`DEGEN-1` moved immediately to `Done 1` with emerald `completed` border and `Updated` chip)
  - `docs/qa/KAN-919/screenshots/03-post-trailing-reconciled.png` (`DEGEN-1` settled in `Done 1` with approved gate badge and `Updated` chip)
