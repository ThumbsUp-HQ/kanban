# UI/UX Consumption Specialist Gate Review: KAN-751 (SEC-SNDBX-013)

- **Ticket:** `KAN-751` (`[SEC-SNDBX-013][MEDIUM] Async Gate TOCTOU Snapshot Covers Only description_sha256, Allowing Mid-Evaluation Tampering of Issue Summary, Custom Fields, and Comments`, `CWE-367`)
- **Reviewed Merge Commit:** `2bd9c6db16d697f6dbd12e7102250b66d70bb4d6` (current `main` HEAD `ce98e9df459b40a3eecb2de12fbe34a48e983739`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX, native read-only specialist subagent)
- **Verdict:** **APPROVED**

---

## 1. Scope & Evidence Audited Directly from Disk

1. `kanban/workflows/engine.py` (lines 190-273, 366-375, 470-483)
2. `kanban/workflows/async_gate.py` (lines 542-551, 834-843, 1061-1140, 1434-1443, 1524-1539)
3. `kanban/custom_fields/values_service.py` (lines 170-221, 313-326, 378-400, 543-561)
4. `kanban/issues/workflow_service.py` (lines 279-294, 540-568, 661-691, 995-1038)
5. `kanban/api/v1/custom_field_execution.py` (lines 94-139) and `kanban/api/v1/issue_workflow.py` (lines 84-120)
6. `kanban/tests/workflows/test_sec_sndbx_013.py` (lines 1-1190)
7. `docs/qa/KAN-751/git-diff.patch` (lines 1-1630)
8. `docs/qa/KAN-751/message-to-reality-checker.md` (lines 1-63)

---

## 2. Frontend/UX & MCP Workflow Consumption Compatibility Audit

### 2.1 Seamless Inline Summary, Workpad, and Comment Dispatch (`_refresh_pending_gate_snapshot`)
- **Issue Lifecycle Order Preserved Without False-Positive `STALE_SNAPSHOT`:** In `kanban/issues/workflow_service.py`, `_execute_hooks_or_gate` opens the `pending_async` `WorkflowTransitionExecution` row before the caller's dispatch-transaction comment is persisted to `issue_comments`. Because the composite TOCTOU digest (`compute_issue_toctou_snapshot_digest` in `kanban/workflows/engine.py`, lines 190-273) now binds `issue_comments`, an unrefreshed snapshot would self-invalidate every comment-bearing async transition.
- **Exact Refresh Wiring Verified Across All Three Workflow Entrypoints:**
  - `_refresh_pending_gate_snapshot(session, issue, gate_hold)` (`kanban/issues/workflow_service.py`, lines 279-294) short-circuits cleanly when `gate_hold is None` (synchronous/hookless one-click UI transitions) and updates `exec_row.issue_body_sha256_snapshot = await compute_issue_toctou_snapshot_digest(session, issue)` immediately after flushing the dispatch comment when `exec_row.status == "pending_async"`:
    1. `begin_work` (`kanban/issues/workflow_service.py`, lines 540-558): When `use_workpad=False`, refreshes the snapshot at line 554 right after flushing the `plan_markdown` comment; when `use_workpad=True` (lines 540-542), writes to `issue_workpads` rather than `issue_comments`, keeping the snapshot valid in both agent and UI modes.
    2. `transition_ticket` (`kanban/issues/workflow_service.py`, lines 669-680): Refreshes the snapshot at line 679 right after flushing an inline `comment_markdown`.
    3. `complete_work` (`kanban/issues/workflow_service.py`, lines 1011-1027): Refreshes the snapshot at line 1026 right after flushing the `summary_markdown` and rendered verification proof comment.
- **Scripted Custom Field Cache Exclusion Prevents Background False Positives:** `compute_issue_toctou_snapshot_digest` (`kanban/workflows/engine.py`, lines 246-256) explicitly filters on `CustomFieldDefinition.field_kind == "editable"` and `CustomFieldDefinition.is_enabled.is_(True)` against `IssueCustomFieldValue`, excluding scripted `CustomFieldValue` cache rows so background computed-field evaluations never cause spurious `STALE_SNAPSHOT` failures (`kanban/tests/workflows/test_sec_sndbx_013.py`, lines 376-411).
- **Unchanged HTTP `200` / `202 Accepted` Transition DTOs:** Both synchronous transitions (`HTTP 200`, `status="approved"`) and async-gated transitions (`HTTP 202`, `status="pending_async"`, `execution_id`, `pending_hook_name` in `kanban/api/v1/issue_workflow.py`, lines 84-120) preserve 100% identical request and response payloads for board drag-and-drop, issue drawer workflow selectors, and MCP `/mcp/agent` tools.

### 2.2 Fail-Closed Custom Field Conflicts & Race Serialization During Pending Gates
- **Row-Locked Mutability & RFC 7807 Problem Details:** `_assert_issue_mutable_for_custom_fields` (`kanban/custom_fields/values_service.py`, lines 170-221) acquires a row-level lock on `Issue` via `select(Issue).where(Issue.id == issue.id).with_for_update().execution_options(populate_existing=True)` (lines 180-185) before validating lease/fencing and hold state:
  - Active async gate (`locked_issue.pending_transition_exec_id is not None`, lines 215-220): Fails closed with canonical RFC 7807 `409 Conflict` (`code="TRANSITION_HELD"`, `title="Issue Held by Pending Transition"`, `detail="Issue modification is blocked while an asynchronous transition gate is pending"`), matching the exact conflict semantics already consumed by the issue drawer for summary/description edits.
  - Archived object (`archived_at is not None`, lines 206-213): Fails closed with RFC 7807 `409 ISSUE_ARCHIVED`.
  - Active lease / stale fencing token (`validate_caller_lease_and_fencing`, lines 192-198): Fails closed with RFC 7807 `409 LEASE_HELD` for non-holders or `409 FENCING_TOKEN_STALE` for stale fencing tokens.
- **Clean Serialization of Concurrent Edits:** Because both `TransitionEngine.execute_transition` (`kanban/workflows/engine.py`, lines 366-375) and `_assert_issue_mutable_for_custom_fields` (`kanban/custom_fields/values_service.py`, lines 180-185) lock the `Issue` row `FOR UPDATE` with `populate_existing=True`, a custom field edit that acquires the row lock first is cleanly incorporated into the subsequent gate snapshot, while an edit arriving after transition initiation waits for commit and receives a deterministic `409 TRANSITION_HELD` response (`kanban/tests/workflows/test_sec_sndbx_013.py`, lines 980-1075).

### 2.3 Canonical `STALE_SNAPSHOT` Cancellation Without Corrupting UI Board State
- **Constant-Time Composite Verification on Decision & `fail_open_warn` Paths:** Both `GateCoordinator.record_decision` (`kanban/workflows/async_gate.py`, lines 834-843 and 1061-1140) and `GateCoordinator.record_failure` (`fail_open_warn` branch, lines 1434-1443 and 1524-1539) re-lock `Issue` with `.with_for_update().execution_options(populate_existing=True)`, recompute `compute_issue_toctou_snapshot_digest(session, issue)`, and verify `hmac.compare_digest(current_snapshot_sha256, bytes(execution.issue_body_sha256_snapshot))`.
- **Clean UI Board & Drawer Recovery on Mid-Flight Tampering:** When any covered surface (`summary`, `description_markdown`, `issue_comments` create/edit/soft-delete/hard-delete, or enabled editable `issue_custom_field_values`) changes mid-flight:
  1. `invocation.status = "error"` and `invocation.error_code = "STALE_SNAPSHOT"` (`kanban/workflows/async_gate.py`, lines 1072-1075).
  2. `execution.status = "cancelled"` with `verdict_json["decision"] = "cancelled"` and `reason = "Issue modified concurrently (stale snapshot)"` (lines 1077-1083).
  3. `issue.pending_transition_exec_id = None` (line 1086) while `issue.state_id` remains unchanged at `execution.from_state_id`, ensuring the issue card is never left permanently locked or moved into a half-committed target column.
  4. Ephemeral gate tokens are revoked (`revoke_ephemeral_tokens_by_execution`, line 1087), `ActivityEventType.GATE_ABORTED_STALE` is recorded in the issue timeline (lines 1100-1114), and `GateEventType.CANCELLED` (`workflow.gate.cancelled` with `reason_preview: "STALE_SNAPSHOT: Issue modified concurrently"`, lines 1117-1137) is emitted to the realtime outbox so connected WebSocket/SSE board and drawer clients immediately clear the pending gate badge and preserve column consistency.

---

## 3. UI Regression & API Signature Compatibility Check

- **Zero UI Component or Style Regressions:** `docs/qa/KAN-751/git-diff.patch` touches exclusively backend workflow, custom-field service, and test files (`kanban/workflows/engine.py`, `kanban/workflows/async_gate.py`, `kanban/custom_fields/values_service.py`, `kanban/issues/workflow_service.py`, `agent/tests/gates/test_gate_runner_rls_session.py`, `kanban/tests/workflows/test_sec_sndbx_013.py`). Zero files under `kanban/web/` were modified, and reusing the 32-byte `WorkflowTransitionExecution.issue_body_sha256_snapshot` column avoided any schema/DTO drift.
- **Backwards-Compatible Optional `fencing_token` Parameter:** `fencing_token: int | None = None` is appended as a keyword-compatible optional parameter defaulting to `None` on `_assert_issue_mutable_for_custom_fields` (`kanban/custom_fields/values_service.py`, line 175), `IssueCustomFieldValueService.put_single_field` (line 320), `patch_fields_batch` (line 384), and `apply_to_issue_in_tx` (line 551). Existing REST callers (`PUT /api/v1/issues/{issue_key}/custom-fields/{field_ref}` and `PATCH /api/v1/issues/{issue_key}/custom-fields` in `kanban/api/v1/custom_field_execution.py`, lines 94-139) continue invoking these methods without `fencing_token` with zero breakage.

---

## 4. Final Specialist Verdict

**APPROVED** - Commit `2bd9c6db16d697f6dbd12e7102250b66d70bb4d6` (HEAD `ce98e9df459b40a3eecb2de12fbe34a48e983739`) closes the `CWE-367` async gate TOCTOU gap across summary, comments, and editable custom fields while preserving 100% frontend board/drawer UX ergonomics, MCP transition workflows, realtime `workflow.gate.cancelled` state recovery, and backwards-compatible service contracts.
