# Reality-Checker Verification Handoff: KAN-921

**Ticket:** KAN-921 (`[KB-ACTIVITY-CHRONOLOGICAL-ASC]`)
**Branch:** `fix/KAN-921-r2`
**Scope:** Causal `complete_work` emission order, deferred `WORK_COMPLETED` on gated transitions, pending proof loader fix, strict oldest-first (`ASC`) Activity feed default with `chain_seq` exposure and keyset tie-breaking, and frontend chronological `ASC` timeline interleaving.

**Bounded-Read Auditor Note:** Read `docs/qa/KAN-921/primary-source-excerpts.md` (`L1-L65`) in Turn 1 for verbatim line-numbered primary-source excerpts of `workflow_service.py`, `activity.py`, `activity_feed.py`, and `test_activity_causal_order.py`.
Total Turn-1 cited reads below sum to 202 lines (`<= 220` lines) to prevent context compression while preserving full primary-source auditability.

## Turn-1 Primary Source Files

| File | Range / Tool | Purpose |
| :--- | :--- | :--- |
| `kanban/api/v1/activity.py` | `L38-L50` | `list_issue_activity` strict `order: Annotated[ActivityOrder, ...] = "asc"` default |
| `docs/qa/KAN-921/primary-source-excerpts.md` | `L1-L65` | Verbatim line-numbered excerpts of `workflow_service.py` (`L1013-L1095`), `activity.py` (`L42`, `L77`), `activity_feed.py` (`L530-L538`, `L747-L755`), and `test_activity_causal_order.py` |
| `docs/qa/KAN-921/unit-test-results.txt` | `L1-L44` | Raw verbatim exit-0 `uv run pytest kanban/tests/api/test_activity_causal_order.py -W error` (5 passed) and `ActivitySection` Vitest (20 passed) |
| `docs/qa/KAN-921/build-check.txt` | `L1-L25` | Raw verbatim exit-0 `make check` (`ruff`, `fmt`, `mypy`, `lint-imports`, `check_no_dashes`, `check_docs_taxonomy`, `check-migrations`) + `pnpm --dir kanban/web typecheck` |
| `docs/qa/KAN-921/ui-specialist-review.md` | `L1-L55` | Signed native `ux-architect` `APPROVED` review |

## Turn-2 Visual Proof Screenshots

Call `repo_view_image` on these 4 multi-viewport PNG captures in Turn 2 (kept separate from Turn 1 to keep Turn-1 prefill compact):

| Screenshot | Tool | Viewport & Content Verified |
| :--- | :--- | :--- |
| `docs/qa/KAN-921/screenshots/01-all-light-desktop.png` | `repo_view_image` | Desktop `1440x900` Light `All` tab chronological ASC progression |
| `docs/qa/KAN-921/screenshots/01-all-light-mobile.png` | `repo_view_image` | Mobile `390x844` Light `All` tab (`>=44px` tabs, `scrollWidth <= innerWidth`) |
| `docs/qa/KAN-921/screenshots/02-history-dark-desktop.png` | `repo_view_image` | Desktop `1440x900` Dark `History` tab chronological ASC progression |
| `docs/qa/KAN-921/screenshots/02-history-dark-mobile.png` | `repo_view_image` | Mobile `390x844` Dark `History` tab (`>=44px` tabs, `scrollWidth <= innerWidth`) |

### Additional Modified and Test Files

<details>
<summary>All remaining KAN-921 source, test, and QA artifact files</summary>

- `kanban/issues/workflow_service.py` (`L1013-L1095`: savepoint-wrapped `COMMENT_CREATED` before `_execute_hooks_or_gate`, `WORK_COMPLETED` only when `gate_hold is None`)
- `kanban/workflows/async_gate.py` (`L1149-L1183` reject path, `L1526-L1563` approve path)
- `kanban/api/v1/activity.py` (`order="asc"` default on issue and project endpoints)
- `kanban/services/activity_feed.py` (`L525-L542`, `L742-L758`: `recorded_at ASC, chain_seq ASC` ordering)
- `kanban/tests/api/test_activity_causal_order.py` (causal emission order, reject/stale/timeout/cancel, and `.123456` `chain_seq` tie-breaking tests)
- `kanban/web/src/features/activity/ActivitySection.tsx` & `ActivitySection.test.tsx`
- `agent/gates/runner.py` & `agent/tests/gates/test_gate_runner.py`
- `kanban/api/internal/gate_worker.py`
- `kanban/api/v1/schemas/activity.py`
- `kanban/services/public_share_service.py`
- `kanban/tests/api/test_activity_feed.py`
- `kanban/web/src/features/activity/activityApi.ts` & `activityApi.test.ts`
- `kanban/web/src/features/gates/useGateRealtimeSync.ts` & `__tests__/useGateRealtimeSync.test.tsx`
- `kanban/web/e2e/qa/kan-921-screenshots.spec.ts`
- `docs/qa/KAN-921/api-specialist-review.md`
- `docs/qa/KAN-921/git-diff.patch`
- `docs/qa/KAN-921/screenshots/01-all-light-tablet.png`
- `docs/qa/KAN-921/screenshots/02-history-dark-tablet.png`

</details>
