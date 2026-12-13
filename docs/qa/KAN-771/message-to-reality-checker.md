## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/issues/workflow_service.py` | `L258-L991` | Primary Source |
| `kanban/tests/workflows/test_sec_sndbx_001.py` | `L1-L1332` | Test |
| `kanban/tests/workflows/test_transition_engine.py` | `L639-L695, L1495-L1501, L1510-L1538, L1546-L1558` | Test |
| `kanban/workflows/async_gate.py` | `L7-L1884` | Primary Source |
| `kanban/workflows/engine.py` | `L461-L948` | Primary Source |
| `mcp/tests/agent/test_workflow_tools.py` | `L179-L194` | Test |

---

# Forensic Audit Guide for Reality-Checker: KAN-771 (SEC-SNDBX-001)

## Summary
Closes `SEC-SNDBX-001` (`CWE-863`, `A01:2021-Broken Access Control`) additively across `kanban/issues/workflow_service.py`, `kanban/workflows/engine.py`, and `kanban/workflows/async_gate.py` while preserving all authorized wire contracts, hookless one-click transitions (`begin_work` with zero DB hooks, `complete_work` with valid `verification_proof` or active `agent_interceptor`), and `WorkflowGateHook` test seams.

## Requirement-to-Proof Mapping

1. **Route `begin_work` Through `TransitionEngine` When Enabled DB Hooks Exist (`kanban/issues/workflow_service.py`)**
   - Extracted shared helpers `_get_enabled_transition_hook_kinds` (`L258-L276`) and `_execute_hooks_or_gate` (`L279-L347`) used uniformly by `begin_work` (`L501-L518`), `transition_ticket` (`L626-L641`), and `complete_work` (`L908-L986`).
   - Whenever `issue.state_id != started_state.id` and enabled `WorkflowTransitionHook` rows match `(project_id, from_state_id/NULL, started_state.id)`, `begin_work` routes through `TransitionEngine.execute_transition(...)` (passing `engine_if_match=None` after `_check_if_match_etag` already verified `if_match` under `FOR UPDATE` prior to assignee/cycle mutation). Hookless projects and idempotent same-state plan updates retain existing `WorkflowGateHook` / bypass behavior.
   - Proven in `kanban/tests/workflows/test_sec_sndbx_001.py` (`test_01_authorized_happy_path_non_regression`, `test_02_sec_sndbx_001_begin_work_and_complete_work_bypass_closure`, `test_03_environment_and_mode_compatibility_parity`).

2. **Require `verification_proof` (or Active `agent_interceptor`) Unconditionally in `complete_work` (`kanban/issues/workflow_service.py:L908-L973`)**
   - Replaced the `if verification_proof:` bypass with an explicit `if verification_proof is None:` guard that fails closed (`422 QA_VERDICT_NOT_READY`) whenever `not has_agent_interceptor`.
   - Non-`None` payloads (including `{}`) validate unconditionally via `VerificationProof.model_validate`, `validate_proof_ticket_key`, and `reality_checker` / 6-section report checks. Active `agent_interceptor` transitions still allow omitted `verification_proof` or `reality_checker=None` and enter `202 pending_agent_gate`.
   - Aligned `mcp/tests/agent/test_workflow_tools.py:L182-L192` (`test_transition_ticket_help_and_guards`) to assert `QA_VERDICT_NOT_READY` when `transition_ticket(..., "Done")` routes through `complete_work` without proof or an `agent_interceptor`.

3. **Enforce Fail-Closed on Completed Target States for Sync Hooks (`kanban/workflows/engine.py`)**
   - `execute_transition` mutator `validate_field_updates` failure handler (`L595-L630`) and `_handle_hook_failure` (`L786-L835`, resolving `target_state` or `WorkflowState(execution.to_state_id)`) now reject `fail_open_warn` whenever `target_state.state_group == "completed"`, matching `async_gate.py:L1229-L1234`.
   - `_record_invocation` (`L903-L911`) records `SYNC_HOOK_REJECTED` activity whenever a `fail_open_warn` hook fails on a `completed` target state.
   - Aligned `kanban/tests/workflows/test_transition_engine.py` (`test_case_6_boundary_timeout_fail_open_wildcard_disabled`, `test_transition_mutator_fail_open_warn`) to verify `fail_open_warn` succeeds (`200`) on `In Progress` and fails closed (`422`) on `Done`.

4. **Verify `compute_hook_manifest_sha256` and `from_state_id` Filtering on `agent_interceptor` (`kanban/workflows/async_gate.py`)**
   - Added `_is_valid_hook_manifest` (`L235-L248` using `hmac.compare_digest` over `compute_hook_manifest_sha256`) and `_reject_manifest_mismatch` (`L251-L295`).
   - Enforced manifest verification in `AgentGateDispatcher.dispatch` (`L420-L427`, before setting `pending_async`), `GateCoordinator.record_decision` (`L560-L567`), `_open_next_agent_invocation` (`L332-L338`), and `GateCoordinator.record_failure` (`L1208-L1210`, with `HOOK_MANIFEST_MISMATCH` added to `_FAIL_CLOSED_SECURITY_CODES` at `L1704`).
   - Extracted `_find_next_agent_hooks` (`L298-L320`) and `_open_next_agent_invocation` (`L323-L389`) used by both `record_decision` and `record_failure`, filtering `remaining_stmt` by `or_(from_state_id == execution.from_state_id, from_state_id IS NULL)`.

## Verification Artifacts
- `docs/qa/KAN-771/git-diff.patch`: Unified diff scoped strictly to KAN-771 files.
- `docs/qa/KAN-771/unit-test-results.txt`: Raw unedited output of `test_sec_sndbx_001.py` (`-W error`), `kanban/tests/sandbox/`, MCP workflow tests, and the 204-test workflow/issue/API regression + branch-coverage suite (`workflow_service.py` 95%, `async_gate.py` 95%, `engine.py` 96%, `test_sec_sndbx_001.py` 100%).
- `docs/qa/KAN-771/build-check.txt` and `docs/qa/KAN-771/build-or-typecheck.txt`: Raw unedited output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `scripts.check_no_dashes --all`.
- `docs/qa/KAN-771/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
