# API / Backend Specialist Review: KAN-921 (`[KB-ACTIVITY-CHRONOLOGICAL-ASC]`)

**Reviewer:** `backend-architect` (read-only audit)
**Scope:** `kanban/issues/workflow_service.py`, `kanban/workflows/async_gate.py`, `kanban/api/v1/activity.py`, `kanban/api/v1/schemas/activity.py`, `kanban/services/activity_feed.py`, `kanban/services/public_share_service.py`, `agent/gates/runner.py`, and `kanban/api/internal/gate_worker.py`.

## Evidence Verified

- `docs/qa/KAN-921/git-diff.patch` (`2620` lines reviewed end-to-end)
- `docs/qa/KAN-921/unit-test-results.txt` (`backend=78 passed`, `-W error`, `100%` modified lines covered; `frontend=87 passed`; `playwright=6 passed`; `EXIT=0`)
- `docs/qa/KAN-921/build-check.txt` (`ALL_GATES_PASSED`: all 11 static, migration, secret, and web gates `EXIT=0`)
- Live read-only checks on `kanban/issues/workflow_service.py:920-1085`, `kanban/workflows/async_gate.py:90-150,890-960,1070-2080`, `kanban/api/v1/activity.py:1-97`, `kanban/api/v1/schemas/activity.py:95-130`, and `agent/gates/runner.py:1220-1295`

## Verification Findings

### 1. Causal `complete_work` Savepoint Ordering - PASS

- `kanban/issues/workflow_service.py:1025-1057`: `IssueComment` insertion, `session.flush()`, and `COMMENT_CREATED` activity recording execute strictly before `_execute_hooks_or_gate(...)` inside `async with session.begin_nested():`.
- Guarantees `COMMENT_CREATED` receives `chain_seq = N` and `GATE_PENDING` receives `chain_seq = N + 1`, while synchronous/deterministic hook failures roll back the comment and activity atomically (verified by `test_sync_hook_failure_rolls_back_comment_and_activity_atomically`).

### 2. Deferred `WORK_COMPLETED` and `verdict_json` Integrity - PASS

- `kanban/issues/workflow_service.py:1060-1077`: emits `WORK_COMPLETED` and releases caller lease immediately only when `gate_hold is None`. When held, stores `pending_complete_work = True` and `verification_proof = verification_proof or {}` on `exec_row.verdict_json` without nesting `verdict_sha256`.
- `kanban/workflows/async_gate.py:1416-1438,1538-1546` (approve branch): extracts `pending_complete_work`, `pending_verification_proof`, and `("commit_attestation", "slsa_provenance", "ci_check_run")` before overwriting `execution.verdict_json`, retains those attestation keys, clears `pending_complete_work`, and emits `WORK_COMPLETED` strictly after `ISSUE_STATE_CHANGED`.
- Non-approve paths overwrite `execution.verdict_json` and never emit `WORK_COMPLETED`:
  - Reject: `async_gate.py:1092-1101`
  - Stale snapshot cancel: `async_gate.py:1249-1254`
  - Timeout / fail-closed error: `async_gate.py:1810-1819`
  - Operator cancel: `async_gate.py:1988-1989`
  - `fail_open_warn` commit: `async_gate.py:1785-1792` (and `completed` target states force fail-closed at `L1701`)

### 3. Pending Proof Loaders and `chain_seq DESC` Fallback - PASS

- `agent/gates/runner.py:647-722` (`_load_latest_verification_proof`) and `kanban/api/internal/gate_worker.py:277-330` (`_load_latest_proof_plain`):
  - Order fallback `WORK_COMPLETED` lookups by `(ActivityRecord.recorded_at.desc(), ActivityRecord.chain_seq.desc())`.
  - Inspect the latest `WorkflowTransitionExecution` with `status == "pending_async"`; when `verdict_json["pending_complete_work"]` is truthy, return the pending `verification_proof` if it contains `artifacts`, `reality_checker`, or `qa_dir`, or `None` if empty/invalid (never leaking stale prior `WORK_COMPLETED` proofs).

### 4. `chain_seq` Exposure, Default `order="asc"`, `v2` Cursor, and Public Share Tie-Break - PASS

- `kanban/api/v1/schemas/activity.py:107-109`: exposes `chain_seq: int = Field(default=0, ge=0)` on `ActivityItemResponse`.
- `kanban/api/v1/activity.py:42,77` and `kanban/services/activity_feed.py:466,672`: default `order="asc"` across both issue and project endpoints/services.
- `kanban/services/activity_feed.py:59-135,522-540,739-757`: uses `v2` HMAC cursor encoding exact integer UTC microseconds + integer `chain_seq` (eliminating float64 nanosecond loss and UUID tie-breaking), validates segment count, `v2` prefix, and `chain_seq >= 0` (raising `422 INVALID_CURSOR` on mismatch), and orders queries by `(recorded_at, chain_seq)`.
- `kanban/services/public_share_service.py:2584`: orders `list_public_issue_history` by `(ActivityRecord.recorded_at.asc(), ActivityRecord.chain_seq.asc())`.

### 5. KAN-919 and KAN-922 Preservation - PASS

- **KAN-919 intact:** `kanban/workflows/async_gate.py:111-147` (`_enqueue_gate_outbox_event`) and all call sites (`approved`, `rejected`, `stale`/`cancelled`, `timed_out`/`rejected`, `cancel`) retain normalized `issue_key`, `project_key`, `project_id`, `activity_event_type`, `to_state_id`, `to_state_name`, sanitized `actor_label`, and `<= 7168B` `compact_outbox_payload`.
- **KAN-922 intact:** `agent/gates/runner.py:1235-1282` retains `secret_session_factory` forwarding, `svc-agent-runtime` `read_only=True` `RLSContext` lookup, and `bytearray` zeroization in `finally:`.

## Non-Blocking Observations

1. `kanban/workflows/async_gate.py:1772-1778`: in the `fail_open_warn` stale-TOCTOU sub-branch, `execution.status` is set to `"cancelled"` without overwriting `execution.verdict_json`. This is unreachable for `state_group == "completed"` targets (which force fail-closed at `L1701`), never emits `WORK_COMPLETED`, and is ignored by proof loaders filtering `status == "pending_async"`, though clearing `verdict_json` there would be cleaner defense-in-depth in a follow-up.
2. `kanban/services/activity_feed.py:112`: changing the cursor format to `v2` intentionally invalidates legacy 5-segment cursors with `422 INVALID_CURSOR` (safe fail-closed transition).

## Verdict

APPROVED
