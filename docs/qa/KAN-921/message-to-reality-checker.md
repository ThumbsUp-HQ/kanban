# Reality-Checker Verification Handoff: KAN-921

**Ticket:** KAN-921 (`[KB-ACTIVITY-CHRONOLOGICAL-ASC]`)
**Branch:** `feat/kan-921`
**Scope:** Causal `complete_work` emission order, deferred `WORK_COMPLETED` on gated transitions, pending proof loader fix, strict oldest-first (`ASC`) Activity feed default with `chain_seq` exposure and keyset tie-breaking, and frontend chronological `ASC` timeline interleaving.

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `kanban/issues/workflow_service.py` | `L1010-L1085` | `complete_work`: savepoint-wrapped `IssueComment` + `COMMENT_CREATED` (`chain_seq = N`) before `_execute_hooks_or_gate` (`GATE_PENDING = N+1`), atomic rollback on sync failure, deferred `pending_complete_work` on `verdict_json` when held |
| `kanban/workflows/async_gate.py` | `L1418-L1545` | `GateCoordinator.record_decision` approve branch: extracts `pending_complete_work` + `verification_proof` and preserves attestation keys before `verdict_json` overwrite, emits `WORK_COMPLETED` after `ISSUE_STATE_CHANGED` |
| `kanban/services/activity_feed.py` | `L65-L155` | `encode_activity_cursor` / `decode_activity_cursor`: v2 exact integer microsecond + `chain_seq` keyset cursor (zero float64 loss, zero random UUID tie-breaking); defaults `get_issue_activity` & `get_project_activity` to `order="asc"` |
| `kanban/web/src/features/activity/ActivitySection.tsx` | `L310-L455` | `order="asc"` query, ledger `chain_seq` + `created_at` inheritance onto hydrated `CommentCard` entries, active-only `COMMENT_CREATED` deduplication, defensive ASC sorting across tabs, and `"Load newer activity"` page accumulation |
| `kanban/tests/api/test_activity_causal_order.py` | `L146-L220` | Gated `complete_work` causal `chain_seq` order (`COMMENT_CREATED` -> `GATE_PENDING`), zero premature `WORK_COMPLETED`, and pending proof retrieval |
| `kanban/web/src/features/activity/ActivitySection.test.tsx` | `L727-L805` | Strict oldest-first interleaved `All` timeline, ledger `chain_seq` inheritance, active-only `COMMENT_CREATED` deduplication, and `"Load newer activity"` |
| `docs/qa/KAN-921/unit-test-results.txt` | `L1-L117` | `78 passed` backend pytest (`-W error`, 100% modified line coverage), `87 passed` Vitest (`4` files), `6 passed` Playwright multi-viewport checks |
| `docs/qa/KAN-921/build-check.txt` | `L1-L76` | All 11 static & build gates `EXIT=0` (`ruff`, `ruff format`, `mypy`, `lint-imports --no-logo`, `check_no_dashes`, `check_docs_taxonomy`, `check-migrations`, `secret_scan_gate`, `typecheck`, `lint`, `build`) |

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
- `docs/qa/KAN-921/git-diff.patch`
- `docs/qa/KAN-921/screenshots/01-all-light-desktop.png`
- `docs/qa/KAN-921/screenshots/01-all-light-tablet.png`
- `docs/qa/KAN-921/screenshots/01-all-light-mobile.png`
- `docs/qa/KAN-921/screenshots/02-history-dark-desktop.png`
- `docs/qa/KAN-921/screenshots/02-history-dark-tablet.png`
- `docs/qa/KAN-921/screenshots/02-history-dark-mobile.png`

</details>

## Visual Proof Verification Summary

- **Desktop (`1440x900`), Tablet (`1024x768`), Mobile (`390x844`):** Captured in Light (`01-all-light-*`, `All` tab) and Dark (`02-history-dark-*`, `History` tab).
- **Verified Invariants:** Strict oldest-first (`07:06 AM` -> `09:15 AM` -> `02:40 PM` comment -> `03:37 PM` evaluating gate -> `03:43 PM` approved -> `In Progress to Done` -> `work completed`), zero duplicate `COMMENT_CREATED` rows when hydrated, `"Load newer activity"` pagination button, `>= 44px` mobile tab touch targets, and `scrollWidth <= innerWidth`.
