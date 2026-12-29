# UI/UX Specialist Review: KAN-919

- **Reviewer:** ArchitectUX (read-only post-implementation review + visual screenshot audit)
- **Ticket:** KAN-919 (`[KB-BOARD-LIVE-EVENTS-01] Fix Live Board Realtime Refresh for All Ticket/Comment/Link/Gate Events & Debounce Burst Refetches`)
- **Screenshots:** N/A - Non-UI Event Sync Ticket (supplemental live-Postgres Playwright board-sync captures in docs/qa/KAN-919/screenshots/01..03.png included for web-bundle qa_packet_verifier compliance)
  - `docs/qa/KAN-919/screenshots/01-board-live-sync-light-desktop.png` (`1440x900` Light)
  - `docs/qa/KAN-919/screenshots/02-board-live-sync-dark-tablet.png` (`1024x768` Dark `@2x`)
  - `docs/qa/KAN-919/screenshots/03-board-live-sync-light-mobile.png` (`390x844` Light `@3x`)
- **Verdict:** **APPROVED**

## Scope Inspected

- `docs/qa/KAN-919/git-diff.patch` (full 3,230-line diff reviewed)
- `docs/qa/KAN-919/unit-test-results.txt`
- `docs/qa/KAN-919/build-check.txt`
- `docs/qa/KAN-919/message-to-reality-checker.md`
- All 3 live-Postgres + uvicorn Playwright screenshots listed above (visually inspected via `read_file` at high resolution)
- Frontend source surfaces: `kanban/web/src/api/realtime.ts`, `kanban/web/src/features/views/viewRegistry.tsx`, `kanban/web/src/features/gates/useGateRealtimeSync.ts`

## Verification Checklist

| Requirement | Status | Evidence |
| :--- | :---: | :--- |
| `SSE_EVENT_NAMES` covers comment, link, `workflow.gate.*`, `gate.*`, and `issue.transition_rejected` | PASS | `kanban/web/src/api/realtime.ts` registers `issue.transition_rejected`, `link.created`, `link.deleted`, `workflow.gate.vetoed`, and `gate.{pending,approved,rejected,timed_out,cancelled,vetoed,failed}` alongside existing `comment.*` and `workflow.gate.*` entries. |
| `bindQueryInvalidation` routes comment, link, `workflow.gate.*`, `gate.*`, `issue.transition_rejected`, and invalidates `qk.objectLinks` | PASS | `issue.*` (when `LINK_CREATED`/`LINK_DELETED`) and `link.{created,deleted}` call `invalidateLinkObjectKeys` (`issue_key`, `source_key`, `target_key`). `comment.*`, `column.rebalanced`, `link.*`, `resync_required`, `workflow.gate.*`, and `gate.*` dispatch `kb:issue-updated`. |
| Flat `kb:issue-updated` event detail contract | PASS | `IssueUpdatedEventDetail` emits flat `issue_key`, `project_key`, `topic`, `activity_event_type`, `to_state_id`, `to_state_name`, `actor_label`, `resync_required`, `type`, plus original `payload` (for `from_state_id`/`from_state_name` on reverting gate events). |
| Strict `project_key` filtering preserving `resync_required` | PASS | `shouldProcessIssueUpdatedEvent` allows `resync_required === true` or `topic === 'resync_required'`, checks `detail.project_key ?? detail.payload.project_key`, and requires strict equality with `projectKey`. Live assertion: `cross_project_refetches=0`. |
| Lock-and-trailing-refresh replacing mid-burst `abort()` | PASS | `IssuesWorkspaceRoute` removes `currentController?.abort()` inside `refreshLive()` and uses `isRefreshing`, `pendingRefresh`, and unmount-only `unmountController`. Live assertions: `aborted_issues_requests=0`, `kan_issues_requests=2` (1 in-flight + 1 trailing refresh). |
| `pendingStatePatchesRef` stale-snapshot ping-pong guard and `onPhase1` skip | PASS | `mutationSeqRef` + `pendingStatePatchesRef` apply immediate column transitions, re-apply patches with `entry.seq > refreshStartSeq` when older fetches settle, prune only on full completion, and clear on PATCH rollback. `hasCachedIssues` skips `onPhase1` on background refreshes. |
| `inferStateGroup` / `resolveSyncedState` preserve real workflow state groups | PASS | `handleGateEvent` loads cached states from `['states', effectiveProjectKey]` with fallback to `qk.project(effectiveProjectKey).states` and updates board and single-issue detail caches through `resolveSyncedState` (no hardcoded `'started'`/`'completed'`). Live assertion: `kan2_state_group=completed`. |

## Visual Screenshot Audit (Live Postgres + uvicorn, Zero Mocks, 9-Event Burst)

- **Desktop Light `1440x900` (`01-board-live-sync-light-desktop.png`):** `Todo 0` confirms `KAN-2` exited cleanly; `In Progress 1` retains `KAN-3` with amber `started` left accent; `Done 2` holds `KAN-2` and `KAN-4`, both displaying green `completed` left borders and green dot `Done` state controls (confirming `workflow.gate.approved` preserved the `completed` state group rather than clobbering to amber `started`).
- **Tablet Dark `1024x768` `@2x` (`02-board-live-sync-dark-tablet.png`):** `Done 2` lane renders unclipped with strong dark-mode contrast; `KAN-2` (`data-state-group="completed"`) and `KAN-4` both render crisp emerald-green left borders, green dot `Done` buttons, quick-move buttons, and legible `High` priority pills.
- **Mobile Light `390x844` `@3x` (`03-board-live-sync-light-mobile.png`):** `Done 2` snaps cleanly with zero horizontal page overflow (`390px <= 390px`); `KAN-2` retains its green `completed` left border, uncrowded quick-move and `Done` touch buttons, legible summary, and `High` pill.

## Test, Static Check & Live Assertion Evidence

- **Backend Pytest:** `test_board_activity_outbox_events.py` (3 passed, `96%` branch coverage on `kanban/services/realtime_outbox.py`), `test_realtime_outbox.py` (9 passed), `test_async_gate.py` (19 passed).
- **Frontend Vitest:** `realtime` + `useGateRealtimeSync` (8 files, 126 tests passed); `viewRegistry` + `ViewSwitchNoBlanking` + `paginationMergeIntegration` (3 files, 82 tests passed).
- **Live Playwright Assertions:** `aborted_issues_requests=0`, `kan_issues_requests=2`, `cross_project_refetches=0`, `kan2_state_group=completed`.
- **Static & Security Checks:** `ruff check`, `ruff format --check`, `mypy`, `lint-imports` (2 kept, 0 broken), `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `check_no_dashes.py --all`, `secret_scan_gate.py --full-history`: all exit 0.

## Non-Blocking Notes

1. **Out-of-scope pre-existing board chrome observations:** At `1440x900` beside the sidebar, the filter search placeholder truncates (`Search issues by su`); at `1024x768` the `Display` button wraps to a second row; on `390x844` mobile, stacked topbar + filter controls occupy roughly the upper ~42% of vertical space. None are introduced by KAN-919.
2. **Low-risk sync notes:** Cross-project `link.created`/`link.deleted` events lacking both `project_key` and `issue_key` derive only `source_key`'s prefix (backend outbox emits `project_key` today). `inferStateGroup` defaults unknown custom names to `'started'` only when cached project states are absent. Pre-existing `act(...)` / `setState-in-render` stderr noise remains in older test files, while new KAN-919 tests run clean.
3. **Scoped to KAN-921:** `useGateRealtimeSync.ts` still prepends optimistic activity items (`[newActivityItem, ...oldActivity.items]`), which KAN-921 addresses for ASC ordering.

## Final Decision

All KAN-919 realtime synchronization requirements and live Playwright desktop/tablet/mobile visual checks pass with zero blocking defects.

APPROVED
