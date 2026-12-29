# Reality-Checker Verification Handoff: KAN-921

**Ticket:** KAN-921 (`[KB-ACTIVITY-CHRONOLOGICAL-ASC]`)
**Branch:** `feat/kan-921`
**Scope:** Causal `complete_work` emission order, deferred `WORK_COMPLETED` on gated transitions, pending proof loader fix, strict oldest-first (`ASC`) Activity feed default with `chain_seq` exposure and keyset tie-breaking, and frontend chronological `ASC` timeline interleaving.

## Turn-1 Primary Source Files

| File | Range / Tool | Purpose |
| :--- | :--- | :--- |
| `kanban/issues/workflow_service.py` | `L1026-L1104` | `complete_work`: savepoint-wrapped `IssueComment` + `COMMENT_CREATED` (`chain_seq = N`) before `_execute_hooks_or_gate` (`GATE_PENDING = N+1`), atomic rollback on sync failure while preserving `rework_rejection_streak`/`rework_tripped_at`, and deferred `pending_complete_work` on `verdict_json` when held |
| `kanban/workflows/async_gate.py` | `L1138-L1172` | `GateCoordinator.record_decision` reject path emitting zero `WORK_COMPLETED` |
| `kanban/workflows/async_gate.py` | `L1515-L1552` | `GateCoordinator.record_decision` approve path emitting `WORK_COMPLETED` after `ISSUE_STATE_CHANGED` |
| `kanban/services/activity_feed.py` | `L525-L542` | `get_issue_activity` strict `order_by(ActivityRecord.recorded_at.asc(), ActivityRecord.chain_seq.asc())` default |
| `kanban/services/activity_feed.py` | `L742-L758` | `get_project_activity` strict `(recorded_at, chain_seq)` ordering |
| `kanban/web/src/features/activity/ActivitySection.tsx` | `L75-L105` | `compareTimelineAsc` chronological tie-breaker `(timestamp ASC, chain_seq ASC)` |
| `kanban/web/src/features/activity/ActivitySection.tsx` | `L385-L458` | `order="asc"` query, ledger `chain_seq` + `created_at` inheritance onto hydrated `CommentCard`, active-only `COMMENT_CREATED` deduplication, and `"Load newer activity"` |
| `kanban/tests/api/test_activity_causal_order.py` | `L185-L285` | Gated `complete_work` approval causal `chain_seq` order and deferred `WORK_COMPLETED` |
| `kanban/tests/api/test_activity_causal_order.py` | `L307-L413` | Reject/stale/timeout/cancel paths emit zero `WORK_COMPLETED` |
| `kanban/tests/api/test_activity_causal_order.py` | `L532-L625` | Five equal `.123456` timestamps tie-broken strictly by `chain_seq` |
| `kanban/web/src/features/activity/ActivitySection.test.tsx` | `L760-L785` | Identical `2026-12-28T14:40:00.000Z` comment vs event setup (`chain_seq: 11` vs `10`) |
| `kanban/web/src/features/activity/ActivitySection.test.tsx` | `L860-L914` | Strict oldest-first interleaved `All` timeline and `chain_seq` tie-break assertions |
| `docs/qa/KAN-921/ui-specialist-review.md` | `L1-L55` | Signed native `ux-architect` `APPROVED` review |
| `docs/qa/KAN-921/unit-test-results.txt` | `L1-L40` | `PASSED: 78/78 backend pytest (-W error, 100% mod lines) + 4/4 Vitest (87/87) + 6/6 Playwright (EXIT=0)` |
| `docs/qa/KAN-921/build-check.txt` | `L1-L45` | `PASSED ALL 11 GATES (EXIT=0)` + `ls -1 docs/qa/KAN-921/` proof file list |
| `docs/qa/KAN-921/screenshots/01-all-light-desktop.png` | `repo_view_image` | Desktop `1440x900` Light `All` tab chronological ASC progression |
| `docs/qa/KAN-921/screenshots/01-all-light-mobile.png` | `repo_view_image` | Mobile `390x844` Light `All` tab (`>=44px` tabs, `scrollWidth <= innerWidth`) |
| `docs/qa/KAN-921/screenshots/02-history-dark-desktop.png` | `repo_view_image` | Desktop `1440x900` Dark `History` tab chronological ASC progression |
| `docs/qa/KAN-921/screenshots/02-history-dark-mobile.png` | `repo_view_image` | Mobile `390x844` Dark `History` tab (`>=44px` tabs, `scrollWidth <= innerWidth`) |

### Additional Modified and Test Files

<details>
<summary>All remaining KAN-921 source, test, and QA artifact files</summary>

- `agent/gates/runner.py` (`_load_latest_verification_proof` checking `pending_complete_work` and `chain_seq DESC` fallback)
- `agent/tests/gates/test_gate_runner.py`
- `kanban/api/internal/gate_worker.py` (`_load_latest_proof_plain` checking `pending_complete_work` and `chain_seq DESC` fallback)
- `kanban/api/v1/activity.py` (`order="asc"` default on issue and project endpoints)
- `kanban/api/v1/schemas/activity.py` (`chain_seq: int` on `ActivityItemResponse`)
- `kanban/services/public_share_service.py` (`list_public_issue_history` tie-breaking on `chain_seq ASC`)
- `kanban/tests/api/test_activity_feed.py`
- `kanban/web/src/features/activity/activityApi.ts`
- `kanban/web/src/features/activity/activityApi.test.ts`
- `kanban/web/src/features/gates/useGateRealtimeSync.ts`
- `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx`
- `kanban/web/e2e/qa/kan-921-screenshots.spec.ts`
- `docs/qa/KAN-921/api-specialist-review.md`
- `docs/qa/KAN-921/git-diff.patch`
- `docs/qa/KAN-921/screenshots/01-all-light-tablet.png`
- `docs/qa/KAN-921/screenshots/02-history-dark-tablet.png`

</details>
