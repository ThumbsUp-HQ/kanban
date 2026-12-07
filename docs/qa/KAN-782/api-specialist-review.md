# API Specialist Review - KAN-782 (SEC-RBAC-014)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-782` (`[SEC-RBAC-014][HIGH] Private Project Identifier Existence Oracle, Plan-Apply TOCTOU, and Unreset Transition Bypass in blueprint_service.py`)
- **Commit Reviewed:** `bc4c7bf5` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/projects/blueprint_service.py`
- `docs/qa/KAN-782/git-diff.patch`
- `docs/qa/KAN-782/message-to-reality-checker.md`

## Evaluation
1. **Closure of Private Project Identifier Existence Oracle:**
   - `compute_plan()` pre-evaluates `_require_project_creator()` into `can_create_project` and raises uniform RFC 7807 `403 INSUFFICIENT_CAPABILITY` (`_raise_uniform_blueprint_forbidden()`) whenever a non-creator targets a non-existent, unreadable, or `VIEW`-only project, eliminating status/message divergence across project identifiers.
2. **Savepoint + `FOR UPDATE` Locking Across Plan-Apply (`apply_blueprint`):**
   - Moves `compute_plan(..., for_update=True)` (locking `Project` or `Workspace.id` with `.with_for_update()`) and the `plan_sha256 != current_sha256` (`409 PLAN_STALE`) verification inside `async with session.begin_nested():`, closing the TOCTOU window between plan verification and mutation.
3. **Immediate `app.transition_exec_id` Reset:**
   - Captures `prev_exec_id` before setting `app.transition_exec_id = 'bypass'` for state migrations and restores it inside `finally:` immediately after `UPDATE issues SET state_id = ...`.
4. **Verification & Quality Gates:**
   - `22 passed in 30.92s` (`-q -W error`); coverage: `blueprint_service.py` 96%, `test_sec_rbac_014.py` 99% (combined 96%); all static gates clean.
