## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/issue_workflow.py` | `L32-L38, L52-L69, L274-L280, L349-L355` | Primary Source |
| `kanban/api/v1/transitions.py` | `L17-L23, L120-L132` | Primary Source |
| `kanban/tests/workflows/test_sec_sndbx_009.py` | `L1-L946` | Test |
| `kanban/workflows/engine.py` | `L52-L759` | Primary Source |

---

# KAN-792 (SEC-SNDBX-009) Verification Guide for Reality-Checker

## Summary of Additive Security Hardening
KAN-792 closes `SEC-SNDBX-009` (`CWE-841`) across `TransitionEngine`, `transitions.py`, and `issue_workflow.py` so `sync_mutator` field updates are never persisted when a subsequent sync validator rejects, an async agent gate is cancelled/vetoed/held, or a mid-apply error occurs:

1. **Deferred & SAVEPOINT-Atomic `sync_mutator` Application (`kanban/workflows/engine.py`):**
   - Buffered validated `sync_mutator` `field_updates` into `pending_mutator_updates` during the `sync_hooks` loop instead of calling `apply_field_updates(...)` directly on the outer transaction.
   - Kept `WorkflowHookInvocation` recording `status="mutated"` and `output_json` for valid `sync_mutator` runs (so `async_gate.py` applies accumulated `field_updates` only on async gate approval), while stripping unsolicited `"field_updates"` keys from non-mutator invocations (`sync_validator`) before persisting telemetry.
   - When no `agent_hooks` exist and all sync hooks succeed (Section 7), applied `pending_mutator_updates` atomically inside `async with session.begin_nested():` SAVEPOINT right before committing the approved state change, returning `field_updates=applied_field_updates` on `TransitionOutcome`.
2. **Canonical Gate Rejection Commit Semantics (`kanban/workflows/engine.py`, `kanban/api/v1/transitions.py`, `kanban/api/v1/issue_workflow.py`):**
   - Exported `COMMITTABLE_GATE_REJECTION_CODES` from `kanban/workflows/engine.py` (including `TRANSITION_REJECTED_BY_HOOK`, `PROVENANCE_ATTESTATION_FAILED`, `AIR_GAP_EGRESS_BLOCKED`, `HOOK_MANIFEST_MISMATCH`, `SYNC_HOOK_BUDGET_EXCEEDED`, `SYNC_HOOK_OUTPUT_INVALID`, `HOOK_MUTATION_FORBIDDEN_FIELD`, `HOOK_MUTATION_NOT_ALLOWED`, and `AGENT_GATE_NOT_CONFIGURED`).
   - Updated `post_issue_transition` (`kanban/api/v1/transitions.py`) and unified `api_transition_ticket` / `api_complete_work` via `_handle_workflow_problem` (`kanban/api/v1/issue_workflow.py`) so only `COMMITTABLE_GATE_REJECTION_CODES` persist rejection telemetry/streak state (with zero mutator changes applied), while all other `ProblemException`s strictly roll back.

## Test Coverage & Verification Scope
- **New Test Suite:** `kanban/tests/workflows/test_sec_sndbx_009.py` (5 tests covering Positive sync/async approval, Exploit sync rejection via `/transitions`/`/transition`/`/complete-work`, Exploit async cancel/veto + validator field strip, Mode parity hookless + chained mutator rollback, and SAVEPOINT + SQLAlchemyError + concurrency safety).
  - `uv run pytest kanban/tests/workflows/test_sec_sndbx_009.py -q -W error`: `5 passed in 3.40s` (`0` warnings).
- **Combined Regression Suites (`-q -W error`):** `119 passed in 120.27s (0:02:00)` (`0` warnings) across 17 workflow, TransitionEngine, AsyncGate, mutation, dry-run, provenance, and composite issue workflow suites.
- **Sandbox Non-Regression (`kanban/tests/sandbox/ -q`):** `92 passed in 5.05s`.
- **Branch + Statement Coverage (`docs/qa/KAN-792/coverage-report.txt`):**
  - `kanban/workflows/engine.py`: `97%` (`444` stmts, `5` miss, `122` branch, `14` brpart)
  - `kanban/api/v1/transitions.py`: `96%` (`98` stmts, `0` miss, `16` branch, `4` brpart)
  - `kanban/api/v1/issue_workflow.py`: `98%` (`204` stmts, `0` miss, `28` branch, `5` brpart)
  - `kanban/tests/workflows/test_sec_sndbx_009.py`: `100%` (`271` stmts, `0` miss, `4` branch, `0` brpart)
  - `TOTAL`: `98%` (`1017` stmts, `5` miss, `170` branch, `23` brpart)
- **Static Gates (`docs/qa/KAN-792/static-gates.txt` & `build-check.txt`):** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python3 -m scripts.check_no_dashes --all` all exited `0`.

## Notes on Proof Artifacts
- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
