# API & Backend Specialist Gate Review: KAN-751 (`SEC-SNDBX-013`, `CWE-367`)

- **Ticket:** `KAN-751` (`[SEC-SNDBX-013][MEDIUM] Incomplete TOCTOU Snapshot Coverage and Un-Locked Editable Custom Field Mutation Race`, `CWE-367`, `A04:2021-Insecure Design`)
- **Specialist Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Reviewed Merge Commit:** `2bd9c6db16d697f6dbd12e7102250b66d70bb4d6` (`main` HEAD `ce98e9df459b40a3eecb2de12fbe34a48e983739`)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

Direct source inspection of `kanban/workflows/engine.py`, `kanban/workflows/async_gate.py`, `kanban/custom_fields/values_service.py`, `kanban/issues/workflow_service.py`, `agent/tests/gates/test_gate_runner_rls_session.py`, `kanban/tests/workflows/test_sec_sndbx_013.py`, and the forensic proof bundle in `docs/qa/KAN-751/` confirms that `SEC-SNDBX-013` (`CWE-367`) is closed fail-closed with zero database schema migration disruption and 100% wire contract preservation:

1. **Domain-Separated 32-Byte Composite TOCTOU Snapshot Digest (`kb-issue-toctou-snapshot-v1`):** `TransitionEngine.execute_transition` (`kanban/workflows/engine.py:L470-L483`) replaces the single-column cached `issue.description_sha256` snapshot with `compute_issue_toctou_snapshot_digest` (`kanban/workflows/engine.py:L190-L272`), hashing freshly computed UTF-8 SHA-256 digests of `description_markdown` and `summary`, canonically sorted active editable `IssueCustomFieldValue` rows (`is_enabled=True`, `field_kind="editable"`), and canonically sorted `IssueComment` rows (`id`, `sha256(body_markdown)`, UTC `edited_at`, UTC `deleted_at`) into a 32-byte `BYTEA` digest stored in `WorkflowTransitionExecution.issue_body_sha256_snapshot`.
2. **Row-Level `FOR UPDATE` (`populate_existing=True`) & Constant-Time `hmac.compare_digest` Verification:** Both `GateCoordinator.record_decision` (`kanban/workflows/async_gate.py:L834-L840, L1062-L1140`) and the `fail_open_warn` branch of `GateCoordinator.record_failure` (`kanban/workflows/async_gate.py:L1434-L1440, L1525-L1538`) acquire a PostgreSQL `FOR UPDATE` row lock on `Issue` with `populate_existing=True`, recompute the composite digest, and verify `hmac.compare_digest(current_snapshot_sha256, bytes(execution.issue_body_sha256_snapshot))` alongside `issue.state_id == execution.from_state_id` before committing any transition or mutator field updates. Any mid-evaluation tamper aborts fail-closed (`status="cancelled"`, `STALE_SNAPSHOT`, hold cleared, ephemeral tokens revoked).
3. **Serialized Editable Custom Field Locking & `fencing_token` Propagation:** `_assert_issue_mutable_for_custom_fields` (`kanban/custom_fields/values_service.py:L170-L222`) acquires `FOR UPDATE` (`populate_existing=True`) on `Issue` before calling `validate_caller_lease_and_fencing(session, caller, issue, fencing_token=fencing_token)` and enforcing `409 ISSUE_ARCHIVED` and `409 TRANSITION_HELD`. Optional `fencing_token: int | None = None` is propagated backwards-compatibly through `put_single_field` (`L313-L327`), `patch_fields_batch` (`L378-L393`), and `apply_to_issue_in_tx` (`L543-L561`).
4. **Dispatch-Transaction Workflow Comment Snapshot Synchronization:** `_refresh_pending_gate_snapshot` (`kanban/issues/workflow_service.py:L279-L294`) refreshes `exec_row.issue_body_sha256_snapshot` within the same transaction immediately after `begin_work` (`L554`), `transition_ticket` (`L679`), and `complete_work` (`L1026`) flush their dispatch-transaction caller comment, preventing self-induced `STALE_SNAPSHOT` false positives while keeping subsequent out-of-band comment edits fail-closed.

---

## 2. Detailed Technical Audit & File/Line Verification

### 2.1 Composite 32-Byte TOCTOU Snapshot Digest (`kanban/workflows/engine.py`)
- **`compute_issue_toctou_snapshot_digest_from_parts` (`kanban/workflows/engine.py:L190-L238`):**
  - Computes fresh `hashlib.sha256((description_markdown or "").encode("utf-8")).hexdigest()` (`L200`) and `hashlib.sha256((summary or "").encode("utf-8")).hexdigest()` (`L201`), eliminating reliance on potentially unrefreshed generated `issue.description_sha256` ORM state.
  - Normalizes `editable_custom_fields` by sorting `(str(field_id), json.dumps(value_json, sort_keys=True, separators=(",", ":"), ensure_ascii=False))` (`L203-L209`), guaranteeing key-order-independent canonical JSON hashing.
  - Normalizes `comments` by sorting `(str(comment_id), hashlib.sha256((body or "").encode("utf-8")).hexdigest(), _iso_utc(edited_at), _iso_utc(deleted_at))` (`L211-L225`), where `_iso_utc` normalizes both timezone-aware and naive timestamps to `dt.UTC` ISO-8601 strings.
  - Serializes `{"v": 1, "description_sha256": ..., "summary_sha256": ..., "editable_custom_fields": ..., "comments": ...}` with `sort_keys=True, separators=(",", ":"), ensure_ascii=False` and returns `hashlib.sha256(b"kb-issue-toctou-snapshot-v1\x00" + canonical_bytes).digest()` (`L227-L238`) - an exact 32-byte `bytes` digest compatible with `WorkflowTransitionExecution.issue_body_sha256_snapshot` (`BYTEA`) with zero migration needed.
- **`compute_issue_toctou_snapshot_digest` (`kanban/workflows/engine.py:L240-L272`):**
  - Queries `IssueCustomFieldValue` joined to `CustomFieldDefinition` filtered by `IssueCustomFieldValue.issue_id == issue.id`, `CustomFieldDefinition.is_enabled.is_(True)`, and `CustomFieldDefinition.field_kind == "editable"` (`L245-L257`). Scripted `CustomFieldValue` cache rows (`custom_field_values`) are excluded so mid-gate read-only scripted cache warming never triggers false aborts, whereas disabling an active editable field that holds a value alters the active tuple list and triggers `STALE_SNAPSHOT`.
  - Queries all `IssueComment` rows for `IssueComment.issue_id == issue.id` (`L259-L265`), including soft-deleted rows (`deleted_at IS NOT NULL`), ensuring comment insertion, body edits, soft deletion, and hard deletion all mutate the composite digest.
- **`TransitionEngine.execute_transition` (`kanban/workflows/engine.py:L366-L375, L470-L483`):**
  - Locks `Issue` with `select(Issue).where(Issue.id == issue.id).with_for_update().execution_options(populate_existing=True)` (`L366-L375`) and computes `issue_body_sha256 = await compute_issue_toctou_snapshot_digest(session, issue)` (`L470`).

### 2.2 Row-Level `FOR UPDATE` Refresh & Constant-Time TOCTOU Verification (`kanban/workflows/async_gate.py`)
- **`AgentGateDispatcher.dispatch` (`kanban/workflows/async_gate.py:L542-L549`):**
  - Upgrades `Issue` locking to `select(Issue).where(Issue.id == execution.issue_id).with_for_update().execution_options(populate_existing=True)` before setting `execution.status = "pending_async"` and `issue.pending_transition_exec_id = execution.id` (`L572-L573`).
- **`GateCoordinator.record_decision` (`kanban/workflows/async_gate.py:L834-L840, L1061-L1140`):**
  - Acquires `FOR UPDATE` on `WorkflowTransitionExecution` (`L783-L788`), `WorkflowHookInvocation` (`L797-L805`), and `Issue` with `.execution_options(populate_existing=True)` (`L834-L840`) so identity-map cached attributes (`summary`, `description_markdown`, `state_id`) cannot mask concurrent SQL updates.
  - On final hook approval (`L1062-L1069`), computes `current_snapshot_sha256 = await compute_issue_toctou_snapshot_digest(session, issue)` and verifies `hmac.compare_digest(current_snapshot_sha256, bytes(execution.issue_body_sha256_snapshot))` and `issue.state_id == execution.from_state_id`.
  - On mismatch (`L1070-L1140`), sets `invocation.status = "error"`, `invocation.error_code = "STALE_SNAPSHOT"`, `execution.status = "cancelled"`, clears `issue.pending_transition_exec_id = None`, revokes ephemeral MCP tokens (`revoke_ephemeral_tokens_by_execution`), records `ActivityEventType.GATE_ABORTED_STALE`, and enqueues `GateEventType.CANCELLED` without applying `accumulated_updates` or mutating `issue.state_id`.
- **`GateCoordinator.record_failure` (`kanban/workflows/async_gate.py:L1434-L1440, L1524-L1538`):**
  - Acquires `FOR UPDATE` with `.execution_options(populate_existing=True)` on `Issue` (`L1434-L1440`).
  - On the `fail_open_warn` commit path (`L1525-L1538`, already restricted to non-`completed` target states and error codes outside `_FAIL_CLOSED_SECURITY_CODES`), recomputes `compute_issue_toctou_snapshot_digest` and checks `hmac.compare_digest` + `issue.state_id == execution.from_state_id`; any mid-flight tamper cancels the execution (`execution.status = "cancelled"`, `issue.pending_transition_exec_id = None`, tokens revoked) instead of failing open into a tampered state commit.

### 2.3 Editable Custom Field `FOR UPDATE` Serialization & Lease Fencing (`kanban/custom_fields/values_service.py`)
- **`_assert_issue_mutable_for_custom_fields` (`kanban/custom_fields/values_service.py:L170-L222`):**
  - Acquires `select(Issue).where(Issue.id == issue.id).with_for_update().execution_options(populate_existing=True)` (`L180-L190`), serializing editable custom field writes against `TransitionEngine.execute_transition`, `AgentGateDispatcher.dispatch`, `GateCoordinator.record_decision`, and `acquire_or_renew_issue_lease`.
  - Enforces `validate_caller_lease_and_fencing(session, caller, issue, fencing_token=fencing_token)` (`L192`) against the refreshed `issue.fencing_token`, followed by `ObjectRecord.archived_at` (`409 ISSUE_ARCHIVED`, `L194-L201`), `issue.pending_transition_exec_id is not None` (`409 TRANSITION_HELD`, `L203-L209`), `Capability.EDIT` (`L211`), and `GranularPermission.FIELD_MODIFY_CUSTOM_FIELDS` (`L212-L221`), returning the locked `Issue`.
- **Backwards-Compatible `fencing_token` Propagation:**
  - `IssueCustomFieldValueService.put_single_field` (`L313-L327`), `patch_fields_batch` (`L378-L393`), and `apply_to_issue_in_tx` (`L543-L561`) accept `fencing_token: int | None = None`, rejecting stale fencing tokens with `409 FENCING_TOKEN_STALE` and foreign active leases with `409 LEASE_HELD` while keeping existing callers and REST DTO schemas (`IssueCustomFieldValueUpdateRequest`, `IssueCustomFieldsPatchRequest`) 100% backwards-compatible.

### 2.4 Dispatch-Transaction Snapshot Refresh (`kanban/issues/workflow_service.py`)
- **`_refresh_pending_gate_snapshot` (`kanban/issues/workflow_service.py:L279-L294`):**
  - When `gate_hold is not None` and `exec_row.status == "pending_async"`, recomputes `exec_row.issue_body_sha256_snapshot = await compute_issue_toctou_snapshot_digest(session, issue)` inside the same database transaction immediately after `begin_work` (`L554`, `use_workpad=False` comment path), `transition_ticket` (`L679`), and `complete_work` (`L1026`) flush their dispatch-transaction `IssueComment` row, prior to transaction commit and outbox relay wake-up.

---

## 3. Compatibility with Prior Workflow & Sandbox Invariants (`KAN-713`, `KAN-749`, `KAN-750`)

- **Deferred `sync_mutator` Buffering (`SEC-SNDBX-009` / `KAN-713`):** `TransitionEngine.execute_transition` (`kanban/workflows/engine.py:L550, L785-L795`) buffers `sync_mutator` `field_updates` in `WorkflowHookInvocation.output_json` without mutating `Issue` or `IssueCustomFieldValue` prior to async gate dispatch, and `GateCoordinator.record_decision` (`kanban/workflows/async_gate.py:L1159-L1180`) applies `accumulated_updates` only after composite TOCTOU verification passes (verified end-to-end in `test_03_environment_and_mode_compatibility_parity`, `kanban/tests/workflows/test_sec_sndbx_013.py:L784-L894`).
- **Sequential Multi-Hook `agent_interceptor` Chains:** Intermediate `agent_interceptor` approvals (`kanban/workflows/async_gate.py:L1038-L1059`) record `invocation.status = "allowed"` and open the next invocation via `_open_next_agent_invocation` without posting premature comments or mutating fields until the final hook passes composite TOCTOU verification (`test_sec_sndbx_013.py:L808-L884`).
- **Cryptographic Hook Manifests, Wasm Cache Tenant Isolation & Ephemeral Scoped Writes (`KAN-749` / `KAN-750`):** `_is_valid_hook_manifest` (`kanban/workflows/async_gate.py:L377-L391, L562-L570, L848-L855, L1448-L1451`), workspace-verified `_fetch_wasm_bytes` (`kanban/workflows/engine.py:L932-L970`), SAVEPOINT-scoped transient bit-3 (`READ | COMMENT`) ACLs in `_ephemeral_agent_write_scope` / `_post_agent_gate_comment` (`kanban/workflows/async_gate.py:L281-L375`), `revoke_ephemeral_tokens_by_execution`, same-project `_apply_links` validation (`L1807-L1902`), and `_FAIL_CLOSED_SECURITY_CODES` (`L1904-L1920`) remain intact and unmodified.

---

## 4. Test Execution, Branch Coverage & Static Gate Verification

Verified directly from `docs/qa/KAN-751/unit-test-results.txt`, `docs/qa/KAN-751/build-check.txt`, and `kanban/tests/workflows/test_sec_sndbx_013.py` (`L1-L1190`):

- **Dedicated Security & Concurrency Suite (`kanban/tests/workflows/test_sec_sndbx_013.py`):** `4 passed in 4.45s` (`-W error`, `EXIT_CODE=0`)
  - `test_01_authorized_happy_path_non_regression` (`L378-L505`): Clean composite TOCTOU approval, `begin_work` / `transition_ticket` / `complete_work` dispatch-transaction comment snapshot refresh, hookless one-click transitions, and leased editable custom field writes with valid `fencing_token`.
  - `test_02_exploit_vectors_closed_fail_closed` (`L512-L719`): Vectors A-H covering mid-gate `summary` tamper, raw SQL `description_markdown` tamper without ORM refresh, comment insert/edit/soft-delete, `409 TRANSITION_HELD` on `put_single_field` and `patch_fields_batch`, bypassed DB `IssueCustomFieldValue` mutation caught by `STALE_SNAPSHOT`, `fail_open_warn` timeout `record_failure` cancelled on `summary` tamper, `409 FENCING_TOKEN_STALE` across `put_single_field` / `patch_fields_batch` / `apply_to_issue_in_tx`, and `409 LEASE_HELD` against non-holder attackers.
  - `test_03_environment_and_mode_compatibility_parity` (`L726-L931`): Canonical JSON & naive/aware UTC timestamp determinism, `sync_mutator` + sequential 2-hook `agent_interceptor` chain + mid-gate scripted `CustomFieldValue` cache write non-interference, and `STALE_SNAPSHOT` cancellation when an active editable `CustomFieldDefinition` with a stored value is disabled mid-gate.
  - `test_04_concurrency_for_update_and_force_rls_savepoint` (`L938-L1190`): Two-session concurrent PostgreSQL `FOR UPDATE` blocking proofs in both lock acquisition orders (`4a` transition-first -> `409 TRANSITION_HELD`; `4b` custom-field-first -> clean snapshot & approval) plus `SAVEPOINT`-isolated `SET LOCAL ROLE kanban_app` execution under `FORCE ROW LEVEL SECURITY` (`4c`, outsider rejected fail-closed with `404`).
- **Subsystem & Regression Suites (`EXIT_CODE=0` across all runs):**
  - `kanban/tests/sandbox/`: `92 passed in 4.55s`
  - `agent/tests/gates/test_gate_runner_rls_session.py`: `6 passed in 4.56s`
  - `kanban/tests/workflows/` + `kanban/tests/custom_fields/` (with `-W error --cov-branch`): `280 passed in 257.80s`
  - `kanban/tests/api/test_issue_workflow.py` + `kanban/tests/issues/` (`-W error`): `41 passed in 14.48s`
  - `kanban/tests/api/test_sec_domain_007.py` + `kanban/tests/api/test_issues.py` (`-W error`): `24 passed in 17.88s`
- **Branch + Statement Coverage (`>=95%` Mandate Exceeded):**
  - `kanban/custom_fields/values_service.py`: **`97%`** (`205` stmts, `2` miss; `76` branch, `7` partial)
  - `kanban/workflows/async_gate.py`: **`97%`** (`620` stmts, `7` miss; `176` branch, `17` partial)
  - `kanban/workflows/engine.py`: **`97%`** (`496` stmts, `4` miss; `136` branch, `13` partial)
  - Aggregate across touched workflow/custom-field modules: **`97%`** (`1321` stmts, `13` miss; `388` branch, `37` partial)
- **Repo-Wide Static & Hygiene Gates (`docs/qa/KAN-751/build-check.txt`):**
  - `uv run ruff check .`: `All checks passed!` (`EXIT_CODE=0`)
  - `uv run ruff format --check .`: `4361 files already formatted` (`EXIT_CODE=0`)
  - `uv run mypy`: `Success: no issues found in 1756 source files` (`EXIT_CODE=0`)
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`EXIT_CODE=0`)
  - `uv run python -m scripts.check_no_dashes --all`: `EXIT_CODE=0`

---

## 5. Gate Verdict

**APPROVED** - Merge commit `2bd9c6db16d697f6dbd12e7102250b66d70bb4d6` (`main` HEAD `ce98e9df459b40a3eecb2de12fbe34a48e983739`) closes `SEC-SNDBX-013` (`CWE-367`) fail-closed across all async gate TOCTOU and editable custom field concurrency vectors while maintaining `97%` branch+statement coverage, full `FORCE ROW LEVEL SECURITY` compliance, and 100% API/workflow contract compatibility.
