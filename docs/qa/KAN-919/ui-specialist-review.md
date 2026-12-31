# UI & UX Architecture Specialist Review - KAN-919 (Round 5)

- **Ticket:** KAN-919 (`[KB-BOARD-LIVE-EVENTS-01]` Fix Live Board Realtime Refresh for All Ticket/Comment/Link/Gate Events & Debounce Burst Refetches)
- **Verdict:** APPROVED
- **Specialist:** `ux-architect` (API + UI Dual Specialist Gate - Live Board Sync, Lock-and-Trailing-Refresh & Visual Progression Audit)
- **Branch Commit Audited:** `f31241e3f8f44f1b415d44784f3c8a1840cb9774` (`fix/KAN-919-r5` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-919/changed-files-manifest.txt`)

## 1. Scope & Frontend Realtime Architecture Audited

Audited `docs/qa/KAN-919/primary-source-excerpts.md` (`83` lines), `docs/qa/KAN-919/message-to-reality-checker.md` (`44` lines; `208` summed Turn-1 source lines `<= 220`), `kanban/web/src/api/realtime.ts` (`1260` lines), `kanban/web/src/features/views/viewRegistry.tsx` (`2564` lines), `kanban/web/src/features/gates/useGateRealtimeSync.ts` (`617` lines), `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx` (`1201` lines), `kanban/web/src/api/__tests__/realtime.test.ts` (`708` lines), `docs/qa/KAN-919/unit-test-results.txt` (`117` lines), `docs/qa/KAN-919/build-check.txt` (`50` lines), and visually inspected all three `1440x900` Light burst-sequence screenshots in `docs/qa/KAN-919/screenshots/`.

## 2. Live Board UX, Non-Aborting Burst Coalescing & Foreign-Project Isolation

1. **Complete SSE/WS Topic Coverage & Normalized `kb:issue-updated` Fan-Out (`kanban/web/src/api/realtime.ts:L51-L77`, `L1116-L1206`):**
   - `SSE_EVENT_NAMES` registers `comment.{created,updated,deleted}`, `link.{created,deleted}`, `workflow.gate.{dispatch,pending,approved,rejected,timed_out,cancelled,vetoed,started,completed,failed}`, and `gate.{updated,pending,approved,rejected,timed_out,cancelled,vetoed,failed}`.
   - `bindQueryInvalidation` invalidates targeted TanStack Query keys (`qk.issue`, `['comments', ...]`, `['activity', ...]`, `['issues', projectKey]`) and dispatches `kb:issue-updated` across comment, object-link, and workflow-gate lifecycle events so live board cards update without manual page reloads.
2. **Zero-Abort Lock-and-Trailing-Refresh Coalescing & Anti-Ping-Pong State Patching (`kanban/web/src/features/views/viewRegistry.tsx:L713-L835`, `kanban/web/src/features/gates/useGateRealtimeSync.ts:L99-L114`):**
   - `refreshLive` replaces abort-on-every-event thrashing with an `isRefreshing` + `pendingRefresh` lock (`if (isRefreshing) { pendingRefresh = true; return; }`) and executes a single trailing `refreshLive()` inside `.finally(...)` (`unmountController` aborts strictly on component unmount).
   - `handleIssueUpdated` applies `extractImmediateTransitionPatch` immediately into `pendingStatePatchesRef` (`mutationSeqRef`) while `resolveSyncedState` preserves `matched.group` (`completed` on `Done`), preventing stale mid-flight HTTP responses from snapping a transitioned card backward to `Backlog` before the trailing reconciliation fetch resolves.
3. **Strict Project-Key Isolation (`kanban/web/src/features/views/viewRegistry.tsx:L280-L286`, `useGateRealtimeSync.test.tsx:L1112-L1199`):**
   - `shouldProcessIssueUpdatedEvent` enforces `eventProjectKey === projectKey` (bypassing only on explicit `resync_required`).
   - Verified the dedicated `DEGEN` isolation negative test (`useGateRealtimeSync.test.tsx:L1112-L1199`): mounting `<IssuesWorkspaceRoute projectKey="DEGEN" initialLayout="board" />` and dispatching four foreign `project_key: 'OTHER'` events (`issue.updated`, `comment.created`, `link.created`, `issue.transitioned`) triggers **zero** extra refetches (`issuesFetchCount === 1`) and leaves `DEGEN-1` untouched in `Backlog`.

## 3. Visual Inspection of Burst-Sequence Screenshots (`1440x900` Light)

1. **`docs/qa/KAN-919/screenshots/01-pre-burst-backlog.png`:**
   - Renders the `DEGEN Live Sync` Board cleanly at `1440x900` Light (`Backlog 1`, `In Progress 0`, `Done 0`) with `DEGEN-1` ("Realtime burst sync & lock-and-trailing-refresh", `High` priority chip) seated in `Backlog`. Zero `"Reconnecting..."` or `"Offline"` banners/toasts, crisp typography, and breathable column spacing.
2. **`docs/qa/KAN-919/screenshots/02-mid-burst-immediate-move.png`:**
   - Confirms immediate mid-burst local state transition while the in-flight refresh is still locked: `Backlog 0`, `In Progress 0`, `Done 1`, with `DEGEN-1` immediately moved to `Done` displaying the `completed` emerald left accent border, subtle emerald live-activity highlight wash, and bottom-right `Updated` indicator chip. Foreign `OTHER` events did not perturb the board, and zero `"Reconnecting..."` or `"Offline"` toasts appear.
3. **`docs/qa/KAN-919/screenshots/03-post-trailing-reconciled.png`:**
   - Confirms the single trailing refresh settles cleanly without card flicker or state regression: `DEGEN-1` remains in `Done 1` with its emerald `completed` border and `Updated` chip, now enriched with the server-reconciled approved gate status badge in the top-right header row. Zero `"Reconnecting..."` or `"Offline"` toasts and zero layout shift.

## 4. QA Packet & Line-Range Verification

- Verified every `file:Lstart-Lend` citation in `docs/qa/KAN-919/message-to-reality-checker.md` (`208` Turn-1 lines `<= 220`) and every line-numbered excerpt in `docs/qa/KAN-919/primary-source-excerpts.md` (`83` lines) matches actual file bounds (`async_gate.py` `2315`, `realtime_outbox.py` `733`, `realtime.ts` `1260`, `viewRegistry.tsx` `2564`, `useGateRealtimeSync.ts` `617`, `test_board_activity_outbox_events.py` `892`, `realtime.test.ts` `708`, `useGateRealtimeSync.test.tsx` `1201`).
- Verified `docs/qa/KAN-919/unit-test-results.txt` (`pytest` `96%` branch coverage on `realtime_outbox.py`, `PYTEST_EXIT_CODE=0`; Vitest `9 passed` test files / `134 passed` tests including `useGateRealtimeSync.test.tsx` `19 tests`, `VITEST_EXIT_CODE=0`) and `docs/qa/KAN-919/build-check.txt` (`make check`, `pnpm --dir kanban/web typecheck`, and `check_no_dashes --all` all `EXIT_CODE=0`).

**Final UI Specialist Gate Decision:** `APPROVED`
