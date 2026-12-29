# Verification Proof Packet - KAN-927

**Ticket:** KAN-927 ([DESIGN-AUDIT-04] Reconcile DeleteBlastRadiusModal comment count and remove raw object_links DB jargon)
**Branch:** `feat/KAN-927`
**API Specialist Review:** `docs/qa/KAN-927/api-specialist-review.md` - **APPROVED**
**UI Specialist Review:** `docs/qa/KAN-927/ui-specialist-review.md` - **APPROVED**

## Turn-1 File:Line Verification Table

| Requirement / DoD Clause | Exact Location | Status | Evidence |
| :--- | :--- | :--- | :--- |
| Reconcile comment count against active non-deleted `issue_comments` (fixes legacy `get_issue_blast_radius_privileged` `JOIN objects` bug that always returned `0`) without double-counting `COMMENT_EDITED` / `COMMENT_DELETED` | `kanban/services/issue_delete.py:144-155` | VERIFIED | Queries `func.count(IssueComment.id)` filtered by `issue_id`, `workspace_id == issue.workspace_id`, and `deleted_at.is_(None)`, then takes `max(int(priv_res[3]), active_comment_count)`. Matches active `Comments (N)` without mutating applied migration `p3_09b`. |
| `blast_hash` rotates on comment create/delete and stays stable on edit | `kanban/services/issue_delete.py:167-177` | VERIFIED | `"comment_count": comment_count` is part of the canonical sorted-JSON SHA-256 hash; tested in `kanban/tests/issues/test_issue_delete_blast_radius.py:148-169`. |
| Backend `summary_text` removes raw `object_links` / `object_link` and `sub-issues` jargon with singular/plural grammar | `kanban/services/issue_delete.py:183-187` | VERIFIED | Produces `"1 child work item unparented, 1 inbound link will be flagged"` / `"2 child work items unparented, 3 inbound links will be flagged"`. API schema `BlastRadiusResponse` field names are unchanged. |
| Frontend loading state renders `Counting...` instead of silent `0` fallback (and `Counts unavailable` if fetch fails) | `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx:191-196` | VERIFIED | Zero fallback to `0`; button remains disabled when `isPreviewLoading || !blastHash || deleteMutation.isPending` (`L252`). |
| Frontend JSX removes `object_links` / `object_link` and `sub-issues` with singular/plural grammar | `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx:198-220` | VERIFIED | Singular/plural `=== 1` checks for child work item(s), inbound link(s), outbound link(s), comment(s), and attachment(s). |
| Consistent `Trash` casing across title, body, help hint, announcement, and button with `[Cancel] [Move <KEY> to Trash]` order | `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx:79,163,227,230-235,239-257` | VERIFIED | Title `Move KAN-142 to Trash?`, body `Items stay in Trash for 30 days before permanent audited purge.`, CTA `Move KAN-142 to Trash` (`Moving to Trash...` when pending). |
| Existing API delete test and E2E fixtures/specs aligned with humanized `summary_text` and `Trash` casing | `kanban/tests/api/test_issue_delete.py:139-142`, `kanban/web/e2e/fixtures/delete-preview-kan-142.json:8`, `kanban/web/e2e/drawer/overflow-actions.spec.ts:375-389` | VERIFIED | Updated per coordinator note #18 and API/UI specialist notes so unit and E2E CI stay green. |
| Mandatory unit tests and >=95% coverage (`-W error`) | `docs/qa/KAN-927/unit-test-results.txt` | VERIFIED | Vitest: 20 passed, 100% Stmts/Branch/Funcs/Lines on `DeleteBlastRadiusModal.tsx`. Pytest (`-W error`, non-superuser `kanban_app` RLS): 11 passed, 95% coverage on `kanban/services/issue_delete.py`. |
| Build, lint, typecheck, format, and no-dash validation | `docs/qa/KAN-927/build-check.txt` | VERIFIED | `ruff check`, `ruff format --check`, `mypy`, `pnpm --dir kanban/web run typecheck`, `eslint --max-warnings 0` on touched files, `pnpm --dir kanban/web run build`, and `scripts.check_no_dashes --all` all exited 0. |
| Desktop 1440x900 Light and Dark PNG screenshots (hermetic local Playwright only; never touched `192.168.1.101` or `k.hackedyour.info`) | `docs/qa/KAN-927/screenshots/delete-modal-light-1440x900.png`, `docs/qa/KAN-927/screenshots/delete-modal-dark-1440x900.png` | VERIFIED | Both screenshots assert `tab="Comments (1)"`, `summary="1 child work item unparented, 1 inbound link will be flagged"`, `1 comment`, `0 attachments`, `Trash` casing, and `[Cancel] [Move KAN-142 to Trash]` button order with `disabled=false`. |
| Commit-scoped source/test diff | `docs/qa/KAN-927/git-diff.patch` | VERIFIED | Generated from `git diff main..HEAD -- . ':!docs/qa'`. |

## Pre-Existing Out-of-Scope Advisory Findings

- `database/migrations/sql/p3_09b_issue_delete_blast_radius.up.sql:65-72`: legacy SQL function joins `issue_comments` to `objects` (no spine row exists). Mitigated in `kanban/services/issue_delete.py`; a future linear migration should drop that join.
- `kanban/services/activity_feed.py:142-144,496`: counts `COMMENT_CREATED`, `COMMENT_EDITED`, and `COMMENT_DELETED` events together rather than active comments; track as a separate follow-up.
- `kanban/services/issue_delete.py:449`: `restore_issue` note `"sub-issues remain unparented"` (asserted by `test_issue_delete.py:488`).
- Pre-existing layout observation from visual inspection: `.kb-topbar` uses `z-index: 300` while `.modal-backdrop` in `drawerActions.css` uses `z-index: 100`, leaving the top bar undimmed above the modal backdrop.
- `docs/qa/KAN-927/screenshots/delete-modal-light-1440x900.png` and `delete-modal-dark-1440x900.png` were captured immediately after `disabled` cleared (`disabled=false` verified by Playwright `waitForFunction`); computed resting styles verified as `opacity: 1`, `backgroundColor: rgb(220, 38, 38)`, `color: rgb(255, 255, 255)`.
