## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/issue_workflow.py` | `L11-L26, L30-L36, L465-L471, L475-L533` | Primary Source |
| `kanban/tests/workflows/test_rework_circuit_breaker.py` | `L94-L106` | Test |
| `kanban/tests/workflows/test_sec_sndbx_008.py` | `L1-L815` | Test |
| `kanban/workflows/hooks_service.py` | `L8-L1083` | Primary Source |

---

# KAN-791 (SEC-SNDBX-008) Verification Guide for Reality-Checker

## Summary of Additive Security Hardening
KAN-791 closes `SEC-SNDBX-008` (`CWE-862`) in `api_reset_rework_breaker` and `WorkflowHookService` while preserving authorized `PROJECT_ADMIN`, `SERVER_ADMIN`, workspace-inherited hook, and non-agentic detach workflows:

1. **Rework Circuit Breaker Authorization, State Guards & Audit Trail (`kanban/api/v1/issue_workflow.py`):**
   - Updated `api_reset_rework_breaker` to require `Capability.ADMIN | Capability.EDIT | Capability.TRANSITION` (blocking non-admin human `MEMBER` callers with `403 INSUFFICIENT_CAPABILITY` and non-viewers with `404`).
   - Locked the target `Issue` row with `SELECT ... FOR UPDATE`, rejected archived issues (`ObjectRecord.archived_at is not None` -> `409 ISSUE_ARCHIVED`) and issues with a pending async transition execution (`pending_transition_exec_id is not None` -> `409 TRANSITION_HELD`), and emitted an immutable `ISSUE_FIELD_CHANGED` activity entry (`action="rework_breaker_reset"`) via `record_activity(...)`.
   - Aligned `kanban/tests/workflows/test_rework_circuit_breaker.py` step 4 so non-admin `dev` receives `403` and `PROJECT_ADMIN` receives `200`.
2. **AAL2 Freshness Window (`<= 900s`) (`kanban/workflows/hooks_service.py`):**
   - Updated `WorkflowHookService.require_aal2` with `AAL2_MAX_AGE_SECONDS = 900`, failing closed with `403 AAL2_STALE` when `caller.aal2_verified_at` is `None` or older than `900s` (normalizing naive UTC datetimes safely) while keeping `403 AAL2_REQUIRED` for `aal_level < 2`.
3. **Row Locking (`FOR UPDATE`) & Mandatory System-Inherited Done Gate Protection (`kanban/workflows/hooks_service.py`):**
   - Added `.with_for_update()` to hook mutations in `update_hook`, `set_enabled`, `delete_hook`, and `reorder_hooks`.
   - Added `_enforce_system_done_gate_protection` preventing non-`SERVER_ADMIN` admins (`PROJECT_ADMIN`, `WORKSPACE_ADMIN`) from disabling (`set_enabled(..., is_enabled=False)`), deleting (`delete_hook`), or weakening (`failure_policy != "fail_closed"`, swapping `wasm_module_sha256` or `agent`) mandatory system-inherited Done gates (`scope_kind == "system"`, `fail_closed`, targeting `completed`/`Done`), returning `403 SYSTEM_HOOK_PROTECTED` while preserving `SERVER_ADMIN` non-agentic detach and `PROJECT_ADMIN` workspace/non-Done hook management.

## Test Coverage & Verification Scope
- **New Test Suite:** `kanban/tests/workflows/test_sec_sndbx_008.py` (5 tests covering Positive, Exploit Breaker Reset, Exploit Stale AAL2 & System Done Gate, Mode/Helper Parity, and Concurrent `FOR UPDATE` Serialization).
  - `uv run pytest kanban/tests/workflows/test_sec_sndbx_008.py -q -W error`: `5 passed in 4.73s` (`0` warnings).
- **Combined Regression Suites (`-q -W error`):** `86 passed in 79.66s (0:01:19)` (`0` warnings) across `test_sec_sndbx_008.py`, `test_rework_circuit_breaker.py`, `test_default_workflow_hooks.py`, `test_workflow_hooks_api.py`, `test_dry_run.py`, `test_sec_sndbx_007.py`, `test_issue_workflow.py`, `test_gate_hold_response.py`, `test_workflow_complete_work.py`, `test_per_project_gate_timeout.py`, and `test_ci_and_slsa_attestation_gates.py`.
- **Sandbox Non-Regression (`kanban/tests/sandbox/ -q`):** `92 passed in 7.97s`.
- **Branch + Statement Coverage (`uv run coverage report -m`):**
  - `kanban/api/v1/issue_workflow.py`: `96%` (`208` stmts, `4` miss, `32` branch, `6` brpart)
  - `kanban/workflows/hooks_service.py`: `95%` (`461` stmts, `17` miss, `144` branch, `13` brpart)
  - `kanban/tests/workflows/test_rework_circuit_breaker.py`: `100%` (`81` stmts, `0` miss)
  - `kanban/tests/workflows/test_sec_sndbx_008.py`: `97%` (`284` stmts, `5` miss, `20` branch, `3` brpart)
  - `TOTAL`: `96%` (`1034` stmts, `26` miss, `196` branch, `22` brpart)
- **Static Gates (`docs/qa/KAN-791/build-check.txt`):** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` all exited `0`.

## Notes on Proof Artifacts
- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
