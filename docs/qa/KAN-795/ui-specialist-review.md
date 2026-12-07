# UI Specialist Review - KAN-795 (`SEC-RLTIME-005`)

- **Ticket:** KAN-795 (`SEC-RLTIME-005` - Write scope enforcement on notifications and issue subscriptions)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/api/v1/notifications.py`, `kanban/api/v1/subscriptions.py`, `kanban/services/notifications.py`, and `kanban/tests/realtime/test_sec_rltime_005.py`.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## Notification Inbox & Issue Watch Toggle UX Compatibility Verification
- Interactive browser sessions carry `"session"` in `token_scopes` (explicitly included in `ALLOWED_MUTATION_SCOPES`), so marking individual notifications read (`POST /notifications/{id}/read`), marking all read (`POST /notifications/read-all`), and subscribing/muting/unsubscribing issues (`PUT`/`PATCH`/`DELETE /issues/{ref}/subscription`) work identically in the notification bell popover and ticket drawer watch button.
- Scoping `mark_all_read` and its `notification.read_all` outbox event to `_resolve_active_workspace_id` keeps unread badge synchronization accurate across multi-workspace browser sessions.
- Read-only and ephemeral tokens continue to read notifications/subscriptions cleanly while failing closed on mutations with canonical RFC 7807 `403 INSUFFICIENT_SCOPE`.

## Verdict
**APPROVED** - Zero frontend regressions; preserves full notification inbox and issue subscription UX compatibility.
