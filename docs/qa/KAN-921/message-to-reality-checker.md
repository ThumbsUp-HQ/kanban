# Reality-Checker Verification Handoff: KAN-921

**Ticket:** KAN-921 (`[KB-ACTIVITY-CHRONOLOGICAL-ASC] Sort Ticket Activity Oldest-First (ASC) with Interleaved Comments & Fix Inverted complete_work/Gate Order`)
**Branch:** `fix/kan921-r5` (branched from `348be2e544aee99a58ff67fe2ef41e95dd935326`)
**Purpose:** Evidence-navigation refresh fixing `#c10` (`Grade B-`, pure navigation miss) with verbatim programmatically extracted primary-source excerpts (`EXCERPT_MISMATCHES=0`), fresh `COVERAGE_CORE=ctrace` PG16 pytest and Vitest coverage results, `make check` (`7/7`) + `typecheck` + scoped `eslint --max-warnings 0` + `build` outputs, and AST-verified case-level test mapping.

## First-Step Direct Read List

Read these exact files/ranges first (all line counts verified on disk):

| Order | File / Tool | Exact Size on Disk | What It Proves |
| :--- | :--- | :--- | :--- |
| 1 | `docs/qa/KAN-921/primary-source-excerpts.md` | 216 lines (`CHECKED=188`, `EXCERPT_MISMATCHES=0`) | Verbatim 1-indexed excerpts of `workflow_service.py` (`L1031-L1063`, `L1078-L1096`), `activity.py` (`L35-L43`, `L68-L76`), `activity_feed.py` (`L644-L654`, `L884-L894`), `async_gate.py` (`L1297-L1313`, `L1686-L1710`), and `ActivitySection.tsx` (`L82-L97`, `L469-L506`) |
| 2 | `kanban/tests/api/test_activity_causal_order.py` | 659 lines (5 async tests) | End-to-end PG16 causal emission, reject/stale/timeout/cancel, rollback, ungated order, and `.123456` `chain_seq` tie-breaking tests |
| 3 | `docs/qa/KAN-921/unit-test-results.txt` | 53 lines (`EXIT=0` pytest) | Fresh `COVERAGE_CORE=ctrace` pytest (`5 passed in 4.87s`, isolated PG16 torn down) + Vitest activity suite (`9 files, 179 passed`, `ActivitySection.test.tsx 22/22`) with exact coverage table |
| 4 | `docs/qa/KAN-921/build-check.txt` | 35 lines (`EXIT=0`) | Fresh `make check` (`7/7`, 139 migrations, single head `p6_72_customizable_rework_breaker_bounds`) + `typecheck` + scoped `eslint --max-warnings 0` + `vite build` |
| 5 | `repo_view_image`: `docs/qa/KAN-921/screenshots/01-all-light-desktop.png` | PNG (`1440x900`) | Desktop Light `All` tab: strict ASC progression with single interleaved `CommentCard` (zero duplicate `COMMENT_CREATED`) |
| 6 | `repo_view_image`: `docs/qa/KAN-921/screenshots/01-all-light-mobile.png` | PNG (`390x844`) | Mobile Light `All` tab: wrapped `>=44px` tabs, zero horizontal overflow |
| 7 | `repo_view_image`: `docs/qa/KAN-921/screenshots/02-history-dark-desktop.png` | PNG (`1440x900`) | Desktop Dark `History` tab: oldest-first rows + `Load newer activity` button |
| 8 | `repo_view_image`: `docs/qa/KAN-921/screenshots/02-history-dark-mobile.png` | PNG (`390x844`) | Mobile Dark `History` tab: oldest-first rows + `Load newer activity` button |

Authoritative CSP header reference (for any Playwright CSP notices): `kanban/web/e2e/support/csp.ts:6`.

## AST-Verified Case-Level Test Mapping

All line ranges below were extracted via Python `ast.parse` directly from `kanban/tests/api/test_activity_causal_order.py` (659 lines):

| Requirement / Invariant | Primary Source Location | Test Function (AST-Verified) | Result |
| :--- | :--- | :--- | :--- |
| Gated `complete_work` emits `COMMENT_CREATED(N)` then `GATE_PENDING(N+1)`, defers `WORK_COMPLETED` until approval | `kanban/issues/workflow_service.py` `L1031-L1063`, `L1078-L1096`; `kanban/workflows/async_gate.py` `L1686-L1710` | `test_gated_complete_work_causal_order_and_deferred_work_completed` (`L146-L304`) | PASSED |
| Reject, stale-cancel, timeout, and operator cancel never emit `WORK_COMPLETED` | `kanban/workflows/async_gate.py` `L1297-L1313` | `test_gated_complete_work_reject_stale_timeout_cancel_never_emit_work_completed` (`L307-L412`) | PASSED |
| Sync deterministic hook failure rolls back `IssueComment` and `COMMENT_CREATED` atomically | `kanban/issues/workflow_service.py` `L1031-L1063` | `test_sync_hook_failure_rolls_back_comment_and_activity_atomically` (`L415-L496`) | PASSED |
| Ungated `complete_work` emits `ISSUE_CREATED -> COMMENT_CREATED -> ISSUE_STATE_CHANGED -> WORK_COMPLETED` in `chain_seq` ASC | `kanban/issues/workflow_service.py` `L1078-L1096` | `test_ungated_complete_work_causal_order` (`L499-L530`) | PASSED |
| Default `order="asc"`, equal-timestamp `.123456` `chain_seq` keyset cursor pagination, and public share parity | `kanban/api/v1/activity.py` `L35-L43`, `L68-L76`; `kanban/services/activity_feed.py` `L644-L654`, `L884-L894` | `test_equal_timestamp_chain_seq_tie_breaking_cursor_and_public_share` (`L533-L659`) | PASSED |
| Frontend `compareTimelineAsc`, `All` tab merge, `chain_seq` inheritance, and active `COMMENT_CREATED` dedup | `kanban/web/src/features/activity/ActivitySection.tsx` `L82-L97`, `L469-L506` | `ActivitySection.test.tsx` (`KAN-921: renders strict oldest-first interleaved All timeline...`, 22/22 tests passed) | PASSED |

## Preserved Specialist Reviews & Additional Evidence

- `docs/qa/KAN-921/api-specialist-review.md` (56 lines): preserved intact for fresh replacement against merged HEAD.
- `docs/qa/KAN-921/ui-specialist-review.md` (65 lines): preserved intact for fresh replacement against merged HEAD.
- `docs/qa/KAN-921/screenshots/01-all-light-tablet.png` & `02-history-dark-tablet.png`: Tablet `1024x768` canonical captures.
- `docs/qa/KAN-921/git-diff.patch`: refreshed diff of KAN-921 implementation commit `3f387ba67` plus current QA packet refresh.
- `docs/qa/KAN-921/changed-files-manifest.txt`: recomputed last (`sha256sum -c` verified, `0 FAILED`).
- Full-tree `pnpm --dir kanban/web lint` reports 7 pre-existing errors exclusively in unrelated `kanban/web/e2e/kan984-veto-breaker.spec.ts` (left untouched outside KAN-921 scope); scoped `eslint --max-warnings 0` on all KAN-921 frontend files passed with 0 errors and 0 warnings.
- Scoped single-directory Vitest coverage on `src/features/activity/` reports 97.17% Stmts, 92.98% Branch, 95.73% Funcs, and 97.25% Lines (`ActivitySection.tsx`: 93.54% Stmts, 89.18% Branch, 94.54% Funcs, 93.52% Lines; `activityApi.ts`: 100% Stmts, 95.45% Branch, 100% Funcs, 100% Lines).
