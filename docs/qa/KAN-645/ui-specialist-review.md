# UI Specialist Review - KAN-645 (`SEC-RLTIME-007`)

- **Ticket:** KAN-645 (`[SEC-RLTIME-007][HIGH] Periodic Session Recheck Slides Idle Timeout Indefinitely and Omits Principal Status and Error Isolation`)
- **Commit Reviewed:** `a2928725` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend & DB files modified:** `database/migrations/versions/p6_41_session_recheck_readonly.py`, `database/migrations/sql/p6_41_session_recheck_readonly.{up,down}.sql`, `kanban/auth/sessions/service.py`, `kanban/realtime/hub.py`, plus tests (`database/tests/migrations/test_p6_41_session_recheck_readonly_migration.py`, `kanban/tests/realtime/test_sec_rltime_007.py`, `kanban/tests/realtime/test_hub_unit.py`, `kanban/tests/realtime/test_sec_rltime_001.py`).
- Zero visual, CSS, component layout, or WCAG AA accessibility regressions.

## Frontend Session Persistence & Realtime Client Compatibility Verification
1. **Active Interactive Sessions Preserve Sliding Idle Timeout (`SessionService.resolve_session`):**
   - `kb_auth.session_resolve` retains its exact 60-second throttled sliding update of `last_seen_at` and `idle_expires_at` for active HTTP/REST requests while adding the `principals.status = 'ACTIVE'` check.
   - Users actively interacting with the Kanban board, ticket drawers, docs, or stickies experience zero unexpected session drops or re-login interruptions.
2. **Idle Expiry & `4401` Handling (`kanban/web/src/api/realtime.ts` & `RealtimeStatus.tsx`):**
   - `RealtimeHub._recheck_single_connection` uses the new non-sliding `check_session_readonly` RPC (`kb_auth.session_check_readonly`), verifies `mfa_pending`, `principal_id`, `workspace_id`, and `principals.status = 'ACTIVE'`, and closes expired/deactivated sockets with `WS_CLOSE_UNAUTHENTICATED = 4401` (`reason="SESSION_EXPIRED"`).
   - `kanban/web/src/api/realtime.ts` already recognizes `4401` as a terminal authentication close code, halting automatic WebSocket reconnect loops and avoiding futile SSE fallback storms while `RealtimeStatus.tsx` cleanly reflects the disconnected state until the user re-authenticates.
3. **Workspace-Scoped Security Revocation & Per-Connection Isolation (`hub.py`):**
   - `handle_security_event` safely guards optional UUID parsing (`_parse_optional_uuid`) and scopes session/principal closures strictly to `conn.workspace_id == envelope.workspace_id`, preventing cross-workspace disconnects for multi-workspace users.
   - Per-connection `try/except` isolation in `_recheck_single_connection` ensures a transient error on one connection never stalls or disrupts live realtime updates for healthy browser sessions.

## Verdict
**APPROVED** - Commit `a2928725` introduces zero frontend regressions and maintains full compatibility with `kanban/web/src/api/realtime.ts`, `RealtimeStatus.tsx`, and interactive browser session persistence.
