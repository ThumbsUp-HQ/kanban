## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/notifications.py` | `L21-L36, L59-L65, L74-L80` | Primary Source |
| `kanban/api/v1/subscriptions.py` | `L12-L18, L22-L28, L50-L56, L67-L73, L83-L89` | Primary Source |
| `kanban/services/notifications.py` | `L14-L20, L51-L103, L213-L219, L248-L260, L266-L272` | Primary Source |
| `kanban/tests/realtime/test_sec_rltime_005.py` | `L1-L551` | Test |

---

# KAN-795 Reality-Checker Verification Packet (SEC-RLTIME-005)

- **Ticket:** `KAN-795` (`[SEC-RLTIME-005][HIGH] Missing Write-Scope Enforcement on Notifications/Subscriptions APIs and Workspace Mismatch in mark_all_read`, `CWE-863`)
- **Branch:** `fix/KAN-795-notifications-subscriptions-scope` (branched from `22393015`)
- **Visual Browser Screenshots:** `N/A - Non-UI Ticket (zero frontend component/style changes)`

## Summary of Implemented Controls

1. **Shared Write-Scope Enforcement (`kanban/services/notifications.py`, `kanban/api/v1/notifications.py`, `kanban/api/v1/subscriptions.py`):**
   - Defined `ALLOWED_MUTATION_SCOPES = frozenset({"session", "write", "agent:write", "admin:write", "admin:destructive"})` and `ensure_write_scope()` in `kanban/services/notifications.py`, rejecting `caller.read_only`, `caller.ephemeral_project_id is not None`, or callers lacking an allowed write scope with canonical `ProblemException(code="INSUFFICIENT_SCOPE", status=403)`.
   - Added FastAPI dependency `require_write_scope` (`WriteCaller = Annotated[PrincipalContext, Depends(require_write_scope)]`) in `kanban/api/v1/notifications.py` and wired it across all 5 mutating routes (`POST /notifications/{notification_id}/read`, `POST /notifications/read-all`, `PUT /issues/{issue_ref}/subscription`, `PATCH /issues/{issue_ref}/subscription`, `DELETE /issues/{issue_ref}/subscription`), while keeping `GET /notifications` and `GET /issues/{issue_ref}/subscription` open to read-only tokens.
   - Enforced `ensure_write_scope(caller)` directly inside `svc.mark_notification_read()` and `svc.mark_all_read()`.
2. **Active RLS Workspace Binding in `mark_all_read` (`kanban/services/notifications.py`):**
   - Added `_resolve_active_workspace_id(session, caller)` reading `session.info["rls_context"].workspace_id` (falling back to `current_setting('app.workspace_id', true)` then `caller.workspace_id`).
   - Scoped `mark_all_read()` `UPDATE notifications` (`Notification.workspace_id == active_ws_id`) and `INSERT INTO outbox_events` (`workspace_id=active_ws_id`) to the active RLS workspace instead of `caller.workspace_id`, preventing FORCE RLS failures and cross-workspace outbox routing under `x-kb-scope-workspace`.
3. **Tests (`kanban/tests/realtime/test_sec_rltime_005.py`):**
   - Added 4 self-contained `kanban_app` (`FORCE ROW LEVEL SECURITY`) ASGI + service tests covering happy-path write/read scope parity, negative `INSUFFICIENT_SCOPE` closure across 10 blocked caller variants and `x-kb-scope-workspace` outbox correctness, `standalone`/`production` parity + GUC fallbacks, and zero-count / ownership / mixed-scope boundaries.

## Verification Summary (Observed Locally)

- Targeted security suite: `pytest kanban/tests/realtime/test_sec_rltime_005.py -q -W error` -> `4 passed in 3.43s` (0 warnings).
- Full notifications, subscriptions & realtime regression suite: `109 passed in 88.73s` (`-q -W error`, 0 warnings).
- Branch+statement coverage (`docs/qa/KAN-795/unit-test-results.txt`): `kanban/api/v1/notifications.py` `100%`, `kanban/api/v1/subscriptions.py` `100%`, `kanban/services/notifications.py` `99%`, `kanban/tests/realtime/test_sec_rltime_005.py` `100%`, combined `99%`.
- Static gates (`docs/qa/KAN-795/build-check.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` all exit `0`.
