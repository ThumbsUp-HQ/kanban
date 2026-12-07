# API Specialist Review - KAN-792 (SEC-SNDBX-009)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-792` (`[SEC-SNDBX-009][HIGH] Deferred & SAVEPOINT-Atomic sync_mutator Application and Canonical Gate Rejection Commit Semantics`)
- **Commit Reviewed:** `34424534` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/workflows/engine.py`
- `kanban/api/v1/transitions.py`
- `kanban/api/v1/issue_workflow.py`
- `docs/qa/KAN-792/git-diff.patch`
- `docs/qa/KAN-792/message-to-reality-checker.md`

## Evaluation
1. **Deferred & SAVEPOINT-Atomic `sync_mutator` Application (`kanban/workflows/engine.py`):**
   - Buffers validated `sync_mutator` `field_updates` in `pending_mutator_updates` during the synchronous hook loop instead of applying them directly to the outer transaction, ensuring subsequent sync validator rejections or held/vetoed/cancelled async agent gates never persist partial field mutations.
   - Strips unsolicited `"field_updates"` keys from non-mutator (`sync_validator`) outputs before persisting `WorkflowHookInvocation.output_json`.
   - Applies buffered `pending_mutator_updates` atomically inside `async with session.begin_nested():` right before committing approved synchronous transitions and returns `field_updates=applied_field_updates` on `TransitionOutcome`.
2. **Canonical Gate Rejection Commit/Rollback Semantics (`engine.py`, `transitions.py`, `issue_workflow.py`):**
   - Exports `COMMITTABLE_GATE_REJECTION_CODES` from `kanban/workflows/engine.py` and unifies `post_issue_transition`, `api_transition_ticket`, and `api_complete_work` (`_handle_workflow_problem`) so only canonical gate rejections commit rejection telemetry/rework streak state (with zero mutator mutations applied), while all other `ProblemException`s strictly roll back.
3. **Verification & Quality Gates:**
   - `5 passed` (`test_sec_sndbx_009.py -q -W error`), `119 passed` combined workflow regression (`-q -W error`), `92 passed` sandbox suite; coverage: `engine.py` 97%, `transitions.py` 96%, `issue_workflow.py` 98%, `test_sec_sndbx_009.py` 100% (combined 98%); all static gates clean.
