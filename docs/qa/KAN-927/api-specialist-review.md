# API & Backend Architecture Specialist Review - KAN-927

- **Ticket:** `KAN-927` (`[DESIGN-AUDIT-04] Reconcile DeleteBlastRadiusModal comment count and remove raw object_links DB jargon`)
- **Reviewer:** `backend-architect` (Native Subagent Audit)
- **Target Worktree:** `swarm-b-kan927-6e91fc89`
- **Verdict:** **APPROVED**

## 1. Executive Summary

Audited `docs/qa/KAN-927/git-diff.patch`, `kanban/services/issue_delete.py`, `kanban/api/v1/schemas/issue_delete.py`, `kanban/api/v1/issue_delete.py`, `database/migrations/sql/p3_09b_issue_delete_blast_radius.up.sql`, `kanban/tests/issues/test_issue_delete_blast_radius.py`, `kanban/tests/api/test_issue_delete.py`, `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx`, `docs/qa/KAN-927/message-to-reality-checker.md`, and raw test/build logs (`unit-test-results.txt`, `build-check.txt`).

The backend and frontend changes accurately resolve the `"0 comments"` vs `"Comments (1)"` discrepancy, eliminate raw `"object_links"` / `"sub-issues"` database jargon with singular/plural-safe humanized copy, preserve the `BlastRadiusResponse` OpenAPI wire contract and `Kb-Blast-Hash` TOCTOU concurrency hash invariants, and maintain non-superuser `kanban_app` Row-Level Security (`FORCE RLS`) and anti-enumeration guarantees.

## 2. Requirement-by-Requirement Forensic Verification (`file:line`)

### 2.1 Root Cause & Comment Count Reconciliation (`BR-03`, `Feature 8q`)
- **Historical Root Cause (`database/migrations/sql/p3_09b_issue_delete_blast_radius.up.sql:65-72`):** `get_issue_blast_radius_privileged` executed `FROM issue_comments c JOIN objects o ON o.id = c.id`. Because `issue_comments` rows are not registered in the `objects` spine, that join always returned `0` regardless of how many comments existed on an issue.
- **Append-Only Safe Reconciliation (`kanban/services/issue_delete.py:144-155`):** Without mutating the already-applied historical migration `p3_09b`, `compute_blast_radius` queries `select(func.count(IssueComment.id)).where(IssueComment.issue_id == issue_id, IssueComment.workspace_id == issue.workspace_id, IssueComment.deleted_at.is_(None))` and computes `comment_count = max(int(priv_res[3]), active_comment_count)`.
- **RLS & Activity Parity Guarantees:**
  - Under `kanban_app` `FORCE ROW LEVEL SECURITY`, any caller authorized to call `GET /api/v1/issues/{issue_ref}/delete-preview` or `DELETE /api/v1/issues/{issue_ref}` holds `Capability.DELETE` (and `Capability.VIEW`) on the parent issue, granting full visibility over active `issue_comments` on that issue (verified under non-superuser `kanban_app` RLS in `kanban/tests/issues/test_issue_delete_blast_radius.py:173-245`).
  - Counting active non-deleted `IssueComment` rows matches `Comments (1)` for newly created comments (`test_issue_delete_blast_radius.py:95-115`), avoids double-counting `COMMENT_EDITED` activity events, drops back to `0` when a comment is soft-deleted (`test_issue_delete_blast_radius.py:118-170`), and accurately counts imported comments that lack `ActivityRecord` entries.
  - Anti-enumeration (`KB-P3-09b` Case 3) remains intact: only integer counts are returned; zero hidden child keys, link endpoints, or comment IDs are exposed.

### 2.2 TOCTOU `blast_hash` & OpenAPI Wire Schema Stability
- **`kanban/services/issue_delete.py:167-178` & `240-258`:** `canonical_dict["comment_count"]` (`L170`) feeds the deterministic sorted-JSON SHA-256 `blast_hash` across both `GET /api/v1/issues/{issue_ref}/delete-preview` and `DELETE /api/v1/issues/{issue_ref}` (`compute_blast_radius(session, issue.id, for_update=True)` at `L240`). Creating or deleting a comment rotates `blast_hash`, while editing an existing comment body preserves `blast_hash` (`test_issue_delete_blast_radius.py:148-170`).
- **`kanban/api/v1/schemas/issue_delete.py:24-37`:** `BlastRadiusResponse` (`ConfigDict(extra="forbid")`) and the HTTP 412 `BLAST_RADIUS_CHANGED` `current_preview` payload (`issue_delete.py:242-252`) retain identical field names and types, preserving 100% OpenAPI and TypeScript client compatibility.
- **`kanban/services/issue_delete.py:441`:** `restore_issue` preserves `resp.note = "sub-issues remain unparented"`, maintaining backwards compatibility with `kanban/tests/api/test_issue_delete.py:435`.

### 2.3 Humanized Copy, Loading State & `"Trash"` Casing Alignment
- **Backend `summary_text` (`kanban/services/issue_delete.py:183-187`):** Replaces `"sub-issue(s) unparented"` and `"inbound object_link(s) flagged"` with singular/plural-safe `"1 child work item unparented, 1 inbound link will be flagged"` / `"N child work items unparented, M inbound links will be flagged"`. Zero `"object_link"` or `"sub-issue"` substrings remain in `summary_text`.
- **Frontend API Consumption (`kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx:79, 163, 191-221, 227-257`):** Eliminates the silent `: 0` fallback while `previewData` is loading (`Counting...` when `isPreviewLoading`, `Counts unavailable` on fetch error, with `confirm-delete-btn` disabled while `isPreviewLoading || !blastHash || deleteMutation.isPending` at `L252`), applies matching singular/plural grammar across all 5 blast-radius counters, and standardizes `"Trash"` casing across title, retention notice, `FieldHelpHint`, screen-reader announcement, and `[Cancel] [Move <KEY> to Trash]` actions.

## 3. Test Coverage & Static Gate Verification

- **Backend Pytest (`docs/qa/KAN-927/unit-test-results.txt`):** `11 passed` under `-W error` across `kanban/tests/issues/test_issue_delete_blast_radius.py` and `kanban/tests/api/test_issue_delete.py` with `95%` coverage on `kanban/services/issue_delete.py`.
- **Frontend Vitest (`docs/qa/KAN-927/unit-test-results.txt`):** `20 passed` in `DeleteBlastRadiusModal.test.tsx` with `100%` Statements, Branches, Functions, and Lines coverage on `DeleteBlastRadiusModal.tsx`.
- **Build / Type / Lint / Dash Check (`docs/qa/KAN-927/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy`, `pnpm --dir kanban/web run typecheck`, `eslint`, `vite build`, and `scripts.check_no_dashes --all` all exited `0`.

## 4. Final Sign-Off

**Verdict: APPROVED**
