# API Specialist Review - KAN-795

- **Ticket:** `KAN-795` - `[SEC-RLTIME-005][HIGH] Missing Write-Scope Enforcement on Notifications/Subscriptions APIs and Workspace Mismatch in mark_all_read`
- **Commit:** Merged on `main` (`2bb29ef2`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

This change closes `SEC-RLTIME-005` (`CWE-863`) across `kanban/api/v1/notifications.py`, `kanban/api/v1/subscriptions.py`, and `kanban/services/notifications.py`. All mutating notification and subscription routes now reject read-only, ephemeral, and non-write-scoped tokens with `403 INSUFFICIENT_SCOPE`, and `mark_all_read` resolves the active RLS `workspace_id` (honoring `x-kb-scope-workspace`) for both the `Notification` update and the emitted `OutboxEvent`.

## Technical Audit

### 1. Write-Scope Enforcement on Mutating Notification & Subscription Routes
- **Files:** `kanban/api/v1/notifications.py`, `kanban/api/v1/subscriptions.py`, `kanban/services/notifications.py`
- **Verified Implementation:**
  - `ensure_write_scope(caller)` (`kanban/services/notifications.py`) rejects `caller.read_only`, `caller.ephemeral_project_id is not None`, or callers lacking an intersection with `ALLOWED_MUTATION_SCOPES = frozenset({"session", "write", "agent:write", "admin:write", "admin:destructive"})` using `403 INSUFFICIENT_SCOPE`.
  - Wired at the FastAPI dependency layer via `WriteCaller = Annotated[PrincipalContext, Depends(require_write_scope)]` across `POST /notifications/{notification_id}/read`, `POST /notifications/read-all`, `PUT /issues/{issue_ref}/subscription`, `PATCH /issues/{issue_ref}/subscription`, and `DELETE /issues/{issue_ref}/subscription`, plus defense-in-depth calls inside `mark_notification_read` and `mark_all_read`.
  - Read endpoints (`GET /notifications`, `GET /issues/{issue_ref}/subscription`) continue to use `Caller` so read-only tokens remain unaffected.

### 2. Active RLS Workspace Resolution in `mark_all_read`
- **File:** `kanban/services/notifications.py` (`_resolve_active_workspace_id`, `mark_all_read`)
- **Verified Implementation:**
  - `_resolve_active_workspace_id` inspects `session.info.get("rls_context").workspace_id` first, falls back to `SELECT NULLIF(current_setting('app.workspace_id', true), '')` (filtering out zero/invalid UUIDs), and defaults to `caller.workspace_id`.
  - `mark_all_read` scopes both `UPDATE notifications WHERE workspace_id = active_ws_id` and `INSERT INTO outbox_events (workspace_id=active_ws_id, ...)` to `active_ws_id`, eliminating RLS insert failures and cross-workspace outbox misrouting under `x-kb-scope-workspace`.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-795/unit-test-results.txt`):**
  - `kanban/tests/realtime/test_sec_rltime_005.py`: **4 passed in 3.43s**.
  - Full notifications, subscriptions & realtime regression suite: **109 passed in 88.73s**.
- **Code Coverage (`docs/qa/KAN-795/unit-test-results.txt`):**
  - `kanban/api/v1/notifications.py`: `28` stmts -> **100%**.
  - `kanban/api/v1/subscriptions.py`: `29` stmts -> **100%**.
  - `kanban/services/notifications.py`: `181` stmts (`0` miss), `68` branches (`2` partial) -> **99%**.
  - `kanban/tests/realtime/test_sec_rltime_005.py`: `203` stmts, `8` branches -> **100%**.
  - Combined total: `441` stmts, `76` branches -> **99%**.
- **Static & Quality Gates (`docs/qa/KAN-795/build-check.txt`):**
  - `ruff check .`, `ruff format --check .` (`3791` files), `mypy` (`1583` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`: all clean.

## Final Verdict

**APPROVED** - `SEC-RLTIME-005` (`KAN-795`) is cleanly closed with `99%-100%` coverage, zero wire regressions, and clean static gates.
