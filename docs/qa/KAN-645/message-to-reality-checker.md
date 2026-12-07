# Reality-Checker Forensic Orientation: KAN-645 (SEC-RLTIME-007)

## Summary of Additive Security Hardening (`CWE-613`)
- **Non-sliding read-only session recheck (`database/migrations/sql/p6_41_session_recheck_readonly.up.sql`, `kanban/auth/sessions/service.py`, `kanban/realtime/hub.py`):**
  - Added Alembic forward migration `p6_41_session_recheck_readonly` (linearly revising `p6_39_mcp_api_keys_personal_rls`, zero edits to historical `.up.sql` files) defining `kb_auth.session_check_readonly(p_token_sha256 BYTEA)` (`SECURITY DEFINER`, `OWNER TO kb_auth_owner`, `SET search_path = pg_catalog, public`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO kanban_app`).
  - `kb_auth.session_check_readonly` checks `sessions` + `principals.status = 'ACTIVE'` (`revoked_at IS NULL AND v_now < idle_expires_at AND v_now < absolute_expires_at AND p.status = 'ACTIVE'`) with zero `UPDATE` statements so background WS/SSE rechecks never slide `last_seen_at` or `idle_expires_at`.
  - Updated `kb_auth.session_resolve(p_token_sha256 BYTEA)` in the same migration to enforce `principals.status = 'ACTIVE'` while preserving its 60-second throttled sliding idle behavior for active HTTP/handshake calls.
  - Added `SessionService.check_session_readonly` sharing `_lookup_session` with `resolve_session`.
  - Updated `RealtimeHub.run_session_recheck_tick` / `_recheck_single_connection` / `_session_recheck_loop` to call `check_session_readonly`, isolate every connection recheck in its own `try/except` (re-raising `asyncio.CancelledError`), verify `principal_id`/`workspace_id` ownership parity, and unregister + close expired/mfa-pending/disabled-principal connections (`4401 SESSION_EXPIRED`).
- **Security event UUID & workspace-scoping hardening (`kanban/realtime/hub.py`):**
  - Hardened `_parse_optional_uuid` (rejecting `bool`, non-`str`/`UUID`, lone surrogates, and invalid UUID formats) and `handle_security_event` (handling non-dict payloads safely and scoping both `session_id` and `principal_id` matching strictly to `conn.workspace_id == envelope.workspace_id`).

## Proof Artifacts in `docs/qa/KAN-645/`
- `git-diff.patch`: Unified diff scoped strictly to `KAN-645` against `fix/KAN-644-ws-sse-input-validation`.
- `unit-test-results.txt`: Raw `-W error` pytest output (125 passed, 0 failed, 0 warnings; `service.py` 97%, `hub.py` 97%, `test_sec_rltime_007.py` 99%, total 97% statement+branch coverage).
- `build-check.txt` / `build-or-typecheck.txt`: Raw outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`, and `kanban-ctl db check-migrations --static-only` (all exit 0).
- `contract-sample.json`: Canonical authorized vs. hostile/expired wire contract examples. Screenshots: N/A - Non-UI Ticket.
- `changed-files-manifest.txt`: SHA-256 integrity manifest verified via `sha256sum -c`.
- Note: `api-specialist-review.md` and `ui-specialist-review.md` require coordinator-level `invoke_subagent` before final ticket closure.
