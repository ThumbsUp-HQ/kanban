# API Specialist Review - KAN-645 (`[SEC-RLTIME-007][HIGH]`)

- **Ticket:** `KAN-645` - Periodic Session Recheck Slides Idle Timeout Indefinitely and Omits Principal Status and Error Isolation
- **Commit Reviewed:** `a2928725` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `a2928725` closes all three `CWE-613` session-lifecycle and realtime-revocation defects via a clean forward-only database migration (`p6_41_session_recheck_readonly`) and additive hardening in `kanban/auth/sessions/service.py` and `kanban/realtime/hub.py`, while preserving active HTTP sliding idle timeouts and sub-second WS/SSE updates:

1. **Non-Sliding Read-Only Session Recheck & `principals.status = 'ACTIVE'` Enforcement (`database/migrations/sql/p6_41_session_recheck_readonly.up.sql`, `kanban/auth/sessions/service.py`):**
   - Adds `kb_auth.session_check_readonly(p_token_sha256 BYTEA)` (`SECURITY DEFINER`, `SET search_path = pg_catalog, public`, owned by `kb_auth_owner`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO kanban_app`), joining `sessions` with `principals` and requiring `s.revoked_at IS NULL`, `v_now < s.idle_expires_at`, `v_now < s.absolute_expires_at`, and `p.status = 'ACTIVE'` without ever updating `last_seen_at` or `idle_expires_at`.
   - Updates `kb_auth.session_resolve(p_token_sha256 BYTEA)` to enforce `p.status = 'ACTIVE'` (and guard `NULL` input) while retaining 60-second throttled sliding idle updates for active HTTP requests.
   - Adds `SessionService.check_session_readonly` alongside `SessionService.resolve_session` via shared `_lookup_session(..., readonly=...)`.
2. **Per-Connection Error Isolation & Principal/Workspace Parity (`kanban/realtime/hub.py`):**
   - Extracts `_recheck_single_connection` and `run_session_recheck_tick`, invoking `check_session_readonly`, checking `user_session is None or user_session.mfa_pending or user_session.principal_id != conn.principal_id or user_session.workspace_id != conn.workspace_id`, unregistering before closing with `WS_CLOSE_UNAUTHENTICATED` (`SESSION_EXPIRED`), and isolating per-connection exceptions so a single transient failure never aborts rechecks for other tenants.
3. **Safe UUID Parsing & Workspace-Scoped Security Events (`kanban/realtime/hub.py`):**
   - Hardens `_parse_optional_uuid` to reject `bool`, non-string/non-UUID values, and lone surrogates without raising.
   - Updates `handle_security_event` to guard non-dict payloads, short-circuit when both target IDs are `None`, and scope both `session_id` and `principal_id` revocations strictly to `conn.workspace_id == envelope.workspace_id`.

---

## API Contract, Migration Hygiene & Verification Evidence

- **Migration Integrity:** Forward-only revision `p6_41_session_recheck_readonly` (revising `p6_40_harden_security_definer_rpcs`, zero edits to historical `.up.sql` files), verified reversible with `p6_41_session_recheck_readonly.down.sql` and dedicated lifecycle + `kanban_app` RPC tests in `database/tests/migrations/test_p6_41_session_recheck_readonly_migration.py`.
- **Tests & Coverage (`docs/qa/KAN-645/unit-test-results.txt`, `EXIT_CODE=0`):**
  - **125 passed in 79.81s** (`TOTAL: 1234 stmts, 352 branches -> 97%`).
  - Touched module coverage: `kanban/auth/sessions/service.py` **97%**, `kanban/realtime/hub.py` **97%**, `kanban/tests/realtime/test_sec_rltime_007.py` **99%**.
- **Static & Migration Gates (`docs/qa/KAN-645/build-check.txt`, `EXIT_CODE=0`):** `ruff check`, `ruff format --check` (`3629 files`), `mypy` (`1546 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), `check_no_dashes`, and `kanban-ctl db check-migrations --static-only` (`OK: All 103 migrations valid. Single head: p6_41_session_recheck_readonly`).

---

## Final Verdict

**APPROVED** - Commit `a2928725` cleanly closes `SEC-RLTIME-007` with non-sliding background session rechecks, `principals.status = 'ACTIVE'` enforcement, per-connection error isolation, workspace-scoped security events, clean single-head migration hygiene, and `97%` coverage across touched modules. Ready for `docs/qa/KAN-645/api-specialist-review.md` and Dual-Gate closure.
