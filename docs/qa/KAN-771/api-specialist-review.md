# API Specialist Review - KAN-771 (`[SEC-SNDBX-001][CRITICAL]`)

- **Ticket:** `KAN-771` - Workflow Gate Bypasses in `begin_work`, `complete_work` Omitted Proof, Unverified Agent Manifests, and Sync `fail_open_warn` on Done
- **Commit Reviewed:** `d366debe` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `d366debe` closes all four `CWE-863` workflow-gate bypasses in `kanban/issues/workflow_service.py`, `kanban/workflows/engine.py`, and `kanban/workflows/async_gate.py` while preserving hookless one-click `begin_work`, same-state plan updates, `sync_mutator` updates, and `fail_open_warn` semantics on non-completed target states:

1. **`begin_work` Hook Enforcement (`kanban/issues/workflow_service.py`):** Extracts `_get_enabled_transition_hook_kinds` and `_execute_hooks_or_gate`. Whenever `issue.state_id != started_state.id` and enabled `WorkflowTransitionHook` rows match `(project_id, from_state_id or NULL, started_state.id)`, `begin_work` routes through `TransitionEngine.execute_transition(...)` instead of setting `app.transition_exec_id='bypass'`. Hookless projects and same-state plan updates continue to work without regression.
2. **Unconditional `verification_proof` Gate in `complete_work` (`kanban/issues/workflow_service.py`):** When `verification_proof is None`, `complete_work` now fails closed with `422 QA_VERDICT_NOT_READY` unless an enabled `agent_interceptor` hook is attached to the transition.
3. **Fail-Closed Sync Hooks on Completed States (`kanban/workflows/engine.py`):** `TransitionEngine._handle_hook_failure`, disallowed `sync_mutator` field updates (`validate_field_updates`), and error activity recording now check `target_state.state_group == "completed"` and enforce fail-closed even when `hook.failure_policy == "fail_open_warn"`, matching `async_gate.py`'s existing completed-state invariant while preserving `fail_open_warn` on non-completed states (e.g., `In Progress`).
4. **Agent Manifest Verification & `from_state_id` Chaining Filter (`kanban/workflows/async_gate.py`):** Adds `_is_valid_hook_manifest` (constant-time `hmac.compare_digest` against `compute_hook_manifest_sha256`), `_reject_manifest_mismatch` (marks execution `rejected`, clears `issue.pending_transition_exec_id`, raises `422 HOOK_MANIFEST_MISMATCH`), `_find_next_agent_hooks` (adds `or_(from_state_id == execution.from_state_id, from_state_id.is_(None))`), and `_open_next_agent_invocation`. Enforces manifest integrity across dispatch (`AgentGateDispatcher`), decision (`GateCoordinator.record_decision`), failure (`record_failure`), and sequential chaining, and adds `"HOOK_MANIFEST_MISMATCH"` to `_FAIL_CLOSED_SECURITY_CODES`.

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** Canonical RFC 7807 `ProblemException` responses (`422 TRANSITION_REJECTED_BY_HOOK`, `422 QA_VERDICT_NOT_READY`, `422 HOOK_MANIFEST_MISMATCH`, `422 HOOK_MUTATION_NOT_ALLOWED`, `422 HOOK_TIMEOUT` / `SYNC_HOOK_BUDGET_EXCEEDED`, `202 pending_agent_gate`).
- **Tests & Coverage (`docs/qa/KAN-771/unit-test-results.txt`, `EXIT_CODE=0`):**
  - `kanban/tests/workflows/test_sec_sndbx_001.py` (`-W error`): **6 passed in 4.99s**.
  - Ticket DoD suite (`test_sec_sndbx_001.py` + `kanban/tests/sandbox/`): **98 passed in 9.98s**.
  - MCP agent workflow regression suite: **51 passed in 3.48s**.
  - Full workflow, issue & API regression suite: **204 passed in 165.56s** (`TOTAL: 1748 stmts, 408 branches -> 96%`).
  - Touched module coverage: `kanban/issues/workflow_service.py` **95%**, `kanban/workflows/async_gate.py` **95%**, `kanban/workflows/engine.py` **96%**, `kanban/tests/workflows/test_sec_sndbx_001.py` **100%**.
- **Static Gates (`docs/qa/KAN-771/build-check.txt`, `EXIT_CODE=0`):** `ruff check`, `ruff format --check` (`3623 files`), `mypy` (`1541 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `scripts.check_no_dashes --all`.

## Final Verdict

**APPROVED** - Commit `d366debe` completely closes all four `SEC-SNDBX-001` workflow gate bypasses with fail-closed semantics, zero partial state mutations, and `95%-96%` coverage across all touched modules.
