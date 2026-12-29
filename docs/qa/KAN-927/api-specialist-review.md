# API Specialist Review - KAN-927

**Reviewer:** `api-rev-927` (backend-architect read-only specialist)
**Ticket:** KAN-927 ([DESIGN-AUDIT-04] Reconcile DeleteBlastRadiusModal comment count and remove raw object_links DB jargon)
**Verdict:** APPROVED

Read-only audit verified against all 5 criteria (zero files edited by reviewer):

1. **Comment count reconciliation (PASS):**
   - `kanban/services/issue_delete.py:149-155` counts `IssueComment.id` filtered by `issue_id`, `workspace_id == issue.workspace_id`, and `deleted_at.is_(None)`. Creating adds 1 row (`kanban/services/comments.py:338-346`), editing emits `COMMENT_EDITED` without inserting (`comments.py:654-660`), deleting sets `deleted_at` and emits `COMMENT_DELETED` (`comments.py:752-760`) - zero double-counting.
   - Note (non-blocking, out of scope): `kanban/services/activity_feed.py:142-144,496` counts all events in `COMMENT_EVENT_TYPES` (`COMMENT_CREATED`, `COMMENT_EDITED`, `COMMENT_DELETED`), so `activity.counts.comments` will exceed `delete-preview.comments` after edits/deletes. `issue_delete.py` is correct for active comment parity; track aligning `activity_feed.py` counts as a separate follow-up if desired.

2. **Legacy `get_issue_blast_radius_privileged` JOIN bug mitigation (PASS):**
   - Confirmed `database/migrations/sql/p3_09b_issue_delete_blast_radius.up.sql:65-72` joins `issue_comments c` to `objects o ON o.id = c.id`. Because `issue_comments` has no `objects` spine row (`database/migrations/sql/p1_09_prose_tables.up.sql:5-16`), `v_comments` always evaluates to `0`.
   - `kanban/services/issue_delete.py:149-155` cleanly mitigates this in-service without mutating applied migration `p3_09b`. (`max(int(priv_res[3]), active_comment_count)` at line 155 is safe today since `priv_res[3]` is `0`; a future linear migration should drop the bogus `JOIN objects` so both agree.)

3. **RLS safety under `kanban_app` (PASS):**
   - `issue_comments` enforces RLS (`database/migrations/sql/p1_14_force_rls.up.sql:187-188`) with restrictive workspace policy (`database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql:1038,1103`) and SELECT policy `workspace_id = app_current_workspace_id() AND app_has_object_capability(issue_id, 1)` (`p1_14_force_rls.up.sql:855-859`).
   - Both callers require `Capability.DELETE` (implies `VIEW`) before calling `compute_blast_radius` (`kanban/api/v1/issue_delete.py:43`, `kanban/services/issue_delete.py:235`), and the new query explicitly filters `IssueComment.workspace_id == issue.workspace_id`. Verified by `test_kan927_rls_non_superuser_comment_count_and_plural_summary` (`kanban/tests/issues/test_issue_delete_blast_radius.py:173-245`).

4. **Humanized `summary_text` and grammar (PASS):**
   - `kanban/services/issue_delete.py:183-187` handles 0, 1, and >1 grammatically (`"child work item"`/`"child work items"`, `"inbound link"`/`"inbound links"`) with zero `object_link` or `sub-issue` DB jargon.
   - `kanban/tests/api/test_issue_delete.py:139-142` matches `"2 child work items unparented, 3 inbound links will be flagged"`.
   - Advisory follow-ups: `kanban/services/issue_delete.py:449` (`restore_issue` note `"sub-issues remain unparented"`, asserted at `test_issue_delete.py:488`). E2E fixture/spec `kanban/web/e2e/fixtures/delete-preview-kan-142.json:8` and `kanban/web/e2e/drawer/overflow-actions.spec.ts:376,381,386` were subsequently updated per coordinator note #18.

5. **`blast_hash` rotation on comment create/delete (PASS):**
   - `kanban/services/issue_delete.py:165-177` includes `"comment_count": comment_count` in canonical sorted-JSON SHA-256 input. Create rotates `blast_hash` (0->1), edit preserves it (1->1), delete rotates it back (1->0). Covered in `kanban/tests/issues/test_issue_delete_blast_radius.py:148-169`.

Verification results (pytest `-W error` with `--cov=kanban.services.issue_delete`, 11 passed, 95% coverage) are recorded verbatim in `docs/qa/KAN-927/unit-test-results.txt`.
