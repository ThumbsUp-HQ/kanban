# Verification Proof Packet - KAN-927

**Ticket:** KAN-927 ([DESIGN-AUDIT-04] Reconcile DeleteBlastRadiusModal comment count and remove raw object_links DB jargon)
**Branch:** `feat/KAN-927`
**API Specialist Review:** `docs/qa/KAN-927/api-specialist-review.md` - **APPROVED**
**UI Specialist Review:** `docs/qa/KAN-927/ui-specialist-review.md` - **APPROVED**

## Turn-1 Primary Source Files

- `kanban/services/issue_delete.py:L144-L188` (file length: 513 lines) - Active non-deleted `issue_comments` count reconciliation (`max(int(priv_res[3]), active_comment_count)`), canonical `blast_hash` including `comment_count`, and humanized `summary_text` with zero `object_link` / `sub-issue` jargon.
- `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx:L47-L65,L150-L245` (file length: 273 lines) - `staleTime: 0`, `gcTime: 0`, `isFetching` tracking, `queryClient.removeQueries` on close, portal render via `createPortal(..., document.body)`, `Counting...` / `Counts unavailable` loading states, humanized singular/plural copy, and consistent `Trash` casing.
- `kanban/web/src/features/drawer-actions/drawerActions.css:L360-L370` (file length: 658 lines) - Raises `.modal-backdrop` `z-index` from `100` to `1200` so `.kb-topbar` (`z-index: 300`) is cleanly dimmed behind the modal scrim.
- `kanban/tests/issues/test_issue_delete_blast_radius.py:L173-L245` (file length: 245 lines) - Backend RLS non-superuser test for comment parity and plural humanized `summary_text`.
- `kanban/tests/api/test_issue_delete.py:L138-L143` (file length: 715 lines) - Updated existing API preview assertion to humanized `summary_text`.
- `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.test.tsx:L430-L545` (file length: 751 lines) - Loading (`Counting...`), reopen cache clear (`gcTime: 0`), `Counts unavailable`, and singular grammar with zero DB jargon.
- `kanban/web/e2e/fixtures/delete-preview-kan-142.json:L1-L11` (file length: 11 lines) - Updated E2E preview fixture `summary_text`.
- `kanban/web/e2e/drawer/overflow-actions.spec.ts:L374-L390` (file length: 416 lines) - Updated E2E assertions for humanized copy and `Trash` casing.

## Additional Proof Artifacts

- `docs/qa/KAN-927/git-diff.patch`: Commit-scoped diff (`git diff main..HEAD -- . ':!docs/qa'`).
- `kanban/tests/issues/test_issue_delete_blast_radius.py:L55-L172`: Singular parity and edit/delete non-double-counting tests.
- `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.test.tsx:L546-L751`: `Trash` casing, button order, help hint, and zero-inline-style AST tests.

## Turn-1 File:Line Verification Table

| Requirement / DoD Clause | Exact Location | Status | Evidence |
| :--- | :--- | :--- | :--- |
| Reconcile comment count against active non-deleted `issue_comments` (mitigates legacy `get_issue_blast_radius_privileged` `JOIN objects` bug) without double-counting `COMMENT_EDITED` / `COMMENT_DELETED` | `kanban/services/issue_delete.py:L144-L155` | VERIFIED | Queries `func.count(IssueComment.id)` filtered by `issue_id`, `workspace_id == issue.workspace_id`, and `deleted_at.is_(None)`, then takes `max(int(priv_res[3]), active_comment_count)`. |
| `blast_hash` rotates on comment create/delete and stays stable on edit | `kanban/services/issue_delete.py:L167-L177` | VERIFIED | Tested in `kanban/tests/issues/test_issue_delete_blast_radius.py:L148-L169`. |
| Backend `summary_text` removes raw `object_links` / `object_link` and `sub-issues` jargon with singular/plural grammar | `kanban/services/issue_delete.py:L183-L187` | VERIFIED | `BlastRadiusResponse` field names unchanged. |
| Frontend renders `Counting...` while loading/refetching (including reopen via `gcTime: 0` and `isPreviewFetching`) and `Counts unavailable` on error | `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx:L47-L65,L153,L199-L204` | VERIFIED | Zero fallback to `0`; confirm button disabled when `isPreviewLoading || isPreviewFetching || !blastHash || deleteMutation.isPending` (`L260-L262`). |
| Full-bleed modal scrim dims `.kb-topbar` (`z-index: 300`) | `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx:L160-L272`, `kanban/web/src/features/drawer-actions/drawerActions.css:L360-L370` | VERIFIED | Rendered via `createPortal(modalContent, document.body)` with `.modal-backdrop { z-index: 1200; }`. Verified in Playwright (`parent="BODY"`, `zIndex="1200"`). |
| Frontend JSX removes `object_links` / `object_link` and `sub-issues` with singular/plural grammar and consistent `Trash` casing | `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx:L170-L172,L206-L266` | VERIFIED | `[Cancel] [Move <KEY> to Trash]` order with crisp solid `#dc2626` enabled button (`opacity: 1`). |
| Existing API delete test and E2E fixtures/specs aligned | `kanban/tests/api/test_issue_delete.py:L138-L143`, `kanban/web/e2e/fixtures/delete-preview-kan-142.json:L8`, `kanban/web/e2e/drawer/overflow-actions.spec.ts:L374-L390` | VERIFIED | All expected strings match humanized copy and `Trash` casing. |
| Mandatory unit tests and >=95% coverage (`-W error`) | `docs/qa/KAN-927/unit-test-results.txt` | VERIFIED | Vitest: 21 passed, 100% Stmts / 98.73% Branch / 100% Funcs / 100% Lines on `DeleteBlastRadiusModal.tsx`. Pytest (`-W error`, non-superuser `kanban_app` RLS): 11 passed, 95% coverage on `kanban/services/issue_delete.py`. |
| Build, lint, typecheck, format, and no-dash validation | `docs/qa/KAN-927/build-check.txt` | VERIFIED | All checks exit 0. |
| Desktop 1440x900 (Light/Dark), Tablet 1024x768 (Light), and Mobile 390x844 (Light) PNG screenshots (hermetic local Playwright only; never touched `192.168.1.101` or `k.hackedyour.info`) | `docs/qa/KAN-927/screenshots/delete-modal-light-1440x900.png`, `docs/qa/KAN-927/screenshots/delete-modal-dark-1440x900.png`, `docs/qa/KAN-927/screenshots/delete-modal-tablet-light-1024x768.png`, `docs/qa/KAN-927/screenshots/delete-modal-mobile-light-390x844.png` | VERIFIED | All 4 screenshots assert `btn={"disabled":false,"opacity":"1","bg":"rgb(220, 38, 38)"}`, `backdrop={"parent":"BODY","zIndex":"1200"}`, zero `Reconnecting...` chip, `tab="Comments (1)"`, `summary="1 child work item unparented, 1 inbound link will be flagged"`, `1 comment`, `0 attachments`, and `[Cancel] [Move KAN-142 to Trash]`. |
| Commit-scoped source/test diff | `docs/qa/KAN-927/git-diff.patch` | VERIFIED | Generated from `git diff main..HEAD -- . ':!docs/qa'`. |

## Pre-Existing Out-of-Scope Advisory Findings

- `database/migrations/sql/p3_09b_issue_delete_blast_radius.up.sql:65-72`: legacy SQL function joins `issue_comments` to `objects` (no spine row exists). Mitigated in `kanban/services/issue_delete.py`; a future linear migration should drop that join.
- `kanban/services/activity_feed.py:142-144,496`: counts `COMMENT_CREATED`, `COMMENT_EDITED`, and `COMMENT_DELETED` events together rather than active comments; track as a separate follow-up.
- `kanban/services/issue_delete.py:449`: `restore_issue` note `"sub-issues remain unparented"` (asserted by `test_issue_delete.py:488`).
