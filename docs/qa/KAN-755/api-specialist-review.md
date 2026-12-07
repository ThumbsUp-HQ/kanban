# API Specialist Review - KAN-755 (SEC-SNDBX-004)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Commit Reviewed:** `923cd5d4` (`main`)
- **Ticket:** `KAN-755` (`SEC-SNDBX-004` - Permanent Unrevoked Project MEMBER Role and Issue ACL Grants via `_ensure_agent_acl_and_role`)
- **Verdict:** **APPROVED**

## Scope & Contract Verification

1. **Elimination of Permanent Escalated Grants (`kanban/workflows/async_gate.py`):**
   - `_ensure_agent_acl_and_role` and `_ensure_agent_acl_and_role_best_effort` have been completely removed from `kanban/workflows/async_gate.py`, eliminating all 5 call sites (`_open_next_agent_invocation`, `AgentGateDispatcher`, and `GateCoordinator` veto, approval, and failure/timeout paths).
   - No gate dispatch, chaining, decision, or failure path can insert permanent project-wide `MEMBER` rows into `role_bindings` or permanent `capability_mask = 15` rows into `resource_acl_entries`.

2. **Atomic Ephemeral Least-Privilege Write Scope (`_ephemeral_agent_write_scope` at `923cd5d4`):**
   - The post-merge unification extracts the transient ACL and `app.principal_id` switching logic into `@asynccontextmanager async def _ephemeral_agent_write_scope(...)` (lines 277-333), consumed by `_post_agent_gate_comment` (lines 361-369).
   - `_GATE_COMMENT_ACL_MASK` is strictly pinned to `3` (`READ | COMMENT` only, sufficient for `issue_comments_workspace_biu` and `issue_comments_insert_rls` without granting write/edit/delete or project-wide capabilities).
   - `_resolve_ephemeral_acl_target` inspects `effective_resource_access` (`(allow_mask & 3) = 3 AND (deny_mask & 3) = 0`) before mutating anything and captures any pre-existing `ALLOW` row in `resource_acl_entries` so prior masks are restored intact rather than deleted or escalated.
   - When an ephemeral grant is needed, the entire grant -> `set_config('app.principal_id', ..., true)` -> `yield` (flush) -> principal restore -> ACL delete/restore sequence executes inside `async with session.begin_nested():` (PostgreSQL `SAVEPOINT`). If the yielded write raises, PostgreSQL rolls back the subtransaction, atomically reverting both the transient `resource_acl_entries` mutation and the transaction-local `app.principal_id` GUC with zero orphaned rows or leaked principal context. When no ephemeral ACL is needed, a `try / finally` block guarantees `app.principal_id` restoration.

3. **API / Workflow Compatibility & Regression Coverage:**
   - Gate veto, approval, and timeout/failure comments continue to be authored by the agent principal (or invoking principal fallback on approval when `agent_def.principal_id` is absent) with unchanged transcript links and activity logging (`GATE_REJECTED`, `GATE_TIMED_OUT`, `COMMENT_ADDED`).
   - Verification proof in `docs/qa/KAN-755/`:
     - `pytest kanban/tests/workflows/test_sec_sndbx_004.py -W error -q`: `4 passed in 4.29s` (`0` warnings), asserting `(0, 0, 0)` persistent `role_bindings` / `resource_acl_entries` grants across dispatch, chaining, approve, veto, and timeout/cancel paths, plus rollback cleanup on failure.
     - `pytest kanban/tests/sandbox/ -q`: `92 passed in 4.98s`.
     - Coverage: `kanban/workflows/async_gate.py` at `95%`, `test_sec_sndbx_004.py` at `100%` (`96%` combined).
     - Static gates (`build-check.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `check_no_dashes --all` all pass with exit code `0`.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-755/api-specialist-review.md`.
