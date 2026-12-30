# UI/UX Specialist Review: KAN-921

- **Reviewer:** ArchitectUX (read-only post-implementation review + 6-viewport screenshot audit)
- **Verdict:** **APPROVED**
- **Ticket:** KAN-921 (`[KB-ACTIVITY-CHRONOLOGICAL-ASC] Sort Ticket Activity Oldest-First (ASC) with Interleaved Comments & Fix Inverted complete_work/Gate Order`)
- **Screenshots (all 6 visually inspected at high resolution):**
  - `docs/qa/KAN-921/screenshots/01-all-light-desktop.png` (`1440x900` Light, `All` tab)
  - `docs/qa/KAN-921/screenshots/01-all-light-tablet.png` (`1024x768` Light, `All` tab)
  - `docs/qa/KAN-921/screenshots/01-all-light-mobile.png` (`390x844` Light, `All` tab)
  - `docs/qa/KAN-921/screenshots/02-history-dark-desktop.png` (`1440x900` Dark, `History` tab)
  - `docs/qa/KAN-921/screenshots/02-history-dark-tablet.png` (`1024x768` Dark, `History` tab)
  - `docs/qa/KAN-921/screenshots/02-history-dark-mobile.png` (`390x844` Dark, `History` tab)
- **Verdict:** **APPROVED**

## Scope Inspected

- `docs/qa/KAN-921/git-diff.patch` (full 2,620-line diff reviewed)
- `docs/qa/KAN-921/unit-test-results.txt`
- `docs/qa/KAN-921/build-check.txt`
- `docs/qa/KAN-921/message-to-reality-checker.md`
- All 6 screenshots listed above (`01-all-light-*` and `02-history-dark-*`)
- Frontend source surfaces: `kanban/web/src/features/activity/activityApi.ts`, `kanban/web/src/features/activity/ActivitySection.tsx`, `kanban/web/src/features/gates/useGateRealtimeSync.ts`

## Verification Checklist

| Requirement | Status | Evidence |
| :--- | :---: | :--- |
| `order="asc"` default request (frontend + backend) | PASS | `activityApi.ts` adds `ActivityOrder = 'asc' \| 'desc'`, `chain_seq?: number \| undefined` on `ActivityItem`, and defaults `fetchActivity(..., order = 'asc')` sending `tab` and `order`. `ActivitySection.tsx` requests `fetchActivity(issueKey, activeTab, cursor, 'asc')`. Backend `activity.py` and `activity_feed.py` default both issue and project endpoints to `order="asc"`. |
| `chain_seq` + `created_at` inheritance from `COMMENT_CREATED` ledger row onto `CommentCard` | PASS | `ActivityItemResponse` exposes `chain_seq: int`. `commentCreatedMetaById` maps `comment_id -> { chain_seq, created_at }`, and both `sortedComments` and `sortedAllTimeline` apply `meta?.created_at ?? comment.created_at` plus `chainSeq: meta?.chain_seq`. Unit test confirms a comment with later raw timestamp (`14:40:00.500Z`) inherits `14:40:00.000Z` / `chain_seq=10` and renders strictly before `GATE_PENDING` (`chain_seq=11`). |
| Conditional deduplication of `COMMENT_CREATED` rows | PASS | `ActivitySection.tsx` suppresses `COMMENT_CREATED` only when `commentsById.get(cid)` exists and neither the hydrated comment nor `item.comment` is tombstoned (`!isTombstoned`). Unhydrated/paginated `COMMENT_CREATED`, deleted tombstones, `COMMENT_EDITED`, and `COMMENT_DELETED` rows remain visible. Verified by unit test (`2` remaining `comment created` rows, active row deduplicated) and `01-all-light-desktop.png`. |
| Defensive ASC sorting across all 4 tabs (`All`, `Comments`, `History`, `Gates`) | PASS | `sortedComments`, `sortedHistoryItems`, `sortedGateItems`, and `sortedAllTimeline` all sort via `compareTimelineAsc` (`timestampMs ASC`, `chainSeq ASC`, defined `chainSeq` before undefined, `originalIndex ASC`). |
| `useGateRealtimeSync.ts` appends/sorts ASC without regressing KAN-919 | PASS | `handleGateEvent` appends `[...oldActivity.items, newActivityItem]` and sorts by `(created_at ASC, chain_seq ?? MAX_SAFE_INTEGER ASC)`. All KAN-919 fixes remain intact (`useGateRealtimeSync.test.tsx`: 18 passed). |
| `ActivityEventRow.tsx` bare log labels untouched | PASS | `ActivityEventRow.tsx` is unchanged in `git-diff.patch`; visually verified original labels across all 6 screenshots (`issue created`, `changed State from ...`, `evaluating gate via ...`, `approved transition in ...`, `work completed`). |
| `"Load newer activity"` button + page accumulation | PASS | Button label updated from `"Load older activity"` to `"Load newer activity"`. `pagination` state tracks `{ issueKey, tab, cursor, accumulated }`, merges pages deduplicated by `id`, and resets on tab switch (click and keyboard) and `handleRefresh`. |
| `#comment-<uuid>` hash anchor & `threadReadSentinelRef` preserved | PASS | Unit test asserts `#comment-${commentId}` exists inside `tabPanel` and `tabPanel.lastElementChild` is `activity-thread-read-sentinel`. |
| Mobile `>= 44px` tabs & zero horizontal overflow (`1440x900`, `1024x768`, `390x844`) | PASS | Verified visually across all 6 screenshots and asserted by Playwright (`height >= 44` on mobile `.activity-tab`, `scrollWidth <= innerWidth` across all 6 runs). |

## Visual Screenshot Audit (`01-all-light-*`, `02-history-dark-*`)

- **Desktop Light `1440x900` (`01-all-light-desktop.png`):** Clean oldest-first reading order top-to-bottom: `@adam issue created Dec 28, 07:06 AM` -> `changed State from Todo to In Progress Dec 28, 09:15 AM` -> hydrated `CommentCard` (`Dec 28, 02:40 PM`, zero duplicate `comment created` row, `2`, `Reply`) -> `reality-checker evaluating gate ... Dec 28, 03:37 PM` -> `reality-checker approved transition in 812 ms View transcript -> Dec 28, 03:43 PM` -> `changed State from In Progress to Done Dec 28, 03:43 PM` -> `work completed Dec 28, 03:43 PM`. (`Load newer activity` sits just below the `900px` fold; asserted visible by Playwright.)
- **Tablet Light `1024x768` (`01-all-light-tablet.png`):** Balanced layout beside properties rail, crisp 4-tab bar, interleaved `CommentCard`, `GATE_PENDING` visible at bottom, zero horizontal overflow.
- **Mobile Light `390x844` (`01-all-light-mobile.png`):** 4-tab bar wraps cleanly into 2 rows (`All`, `Comments (1)`, `History` / `Gates (2)`) with `>= 44px` touch height, readable ascending entries, and zero horizontal overflow.
- **Desktop Dark `1440x900` (`02-history-dark-desktop.png`):** Strong dark contrast; `History` tab active; 4 ascending rows (`07:06 AM` -> `09:15 AM` -> `03:43 PM` -> `03:43 PM` `work completed`); `"Load newer activity"` button clearly centered above `CommentComposer`.
- **Tablet Dark `1024x768` (`02-history-dark-tablet.png`):** Crisp contrast, unclipped 4-tab bar, exact ASC History order, `"Load newer activity"` visible above composer.
- **Mobile Dark `390x844` (`02-history-dark-mobile.png`):** Clean 2-row wrapped `>= 44px` tab bar, all 4 ascending History rows legible, `"Load newer activity"` visible, zero horizontal overflow.

## Test & Static Check Evidence

- **Backend Pytest (`docs/qa/KAN-921/unit-test-results.txt`):** `78 passed in 52.34s` (`-W error`, 0 warnings).
- **Frontend Vitest (`docs/qa/KAN-921/unit-test-results.txt`):** 4 files, `87 passed`, 0 failed (`activityApi.test.ts`, `useGateRealtimeSync.test.tsx`, `drawerActivityCoverage.test.tsx`, `ActivitySection.test.tsx`).
- **Playwright (`docs/qa/KAN-921/unit-test-results.txt`):** `6 passed` across `desktop`, `tablet`, and `mobile` (`01-all-light` + `02-history-dark`).
- **Build & Security Gates (`docs/qa/KAN-921/build-check.txt`):** All 11 checks exit 0 (`ruff_check`, `ruff_format`, `mypy`, `lint_imports`, `check_no_dashes`, `check_docs_taxonomy`, `check_migrations`, `secret_scan`, `web_typecheck`, `web_lint`, `web_build`).

## Non-Blocking Notes

1. **OpenAPI client sync check:** `build-check.txt` does not list `pnpm --dir kanban/web check:api`. Because `ActivityItemResponse` added `chain_seq: int`, verify `openapi.json` and `src/api/schema.gen.ts` are regenerated/checked in CI so `@kanban/web` schema parity stays green.
2. **Pre-existing narrow mobile `CommentCard` header:** In `01-all-light-mobile.png` (`390x844`), `Adam Outler`, `@adam`, `Dec 28, 02:40 PM`, and `#` wrap tightly inside the comment card header. This predates KAN-921 and is out of scope, worth a small follow-up mobile polish pass.
3. **Legacy CSS class name:** `.activity-feed__load-older` was retained for selector/style compatibility while its visible label correctly reads `"Load newer activity"`.
4. **Pagination screenshot framing:** In `01-all-light-desktop.png`, the `"Load newer activity"` button is below the `900px` viewport fold (`toBeVisible()` asserted in Playwright, and visually confirmed in all 3 `02-history-dark-*` captures).

## Final Decision

All KAN-921 chronological `ASC` ordering, `chain_seq` inheritance, deduplication, pagination, label preservation, accessibility, and 6-viewport Light/Dark visual checks pass with zero blocking defects.

APPROVED
