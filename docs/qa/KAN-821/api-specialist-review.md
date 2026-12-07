# API Specialist Review - KAN-821 (SEC-DBRLS-011)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-821` (`[SEC-DBRLS-011][HIGH] Read-Only Transaction Ordering, Managed RLS Session Guard Disarm, and Startup Non-Bypass Role Verification`)
- **Commit Reviewed:** `bc4c7bf5` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `database/rls/context.py`
- `database/session.py`
- `database/repositories.py`
- `kanban/app.py`
- `docs/qa/KAN-821/git-diff.patch`
- `docs/qa/KAN-821/message-to-reality-checker.md`

## Evaluation
1. **Read-Only Transaction Ordering & Single-Bind Enforcement (`context.py` & `session.py`):**
   - Executes `SET LOCAL TRANSACTION READ ONLY` strictly before `SELECT set_config(...)` in both `bind_rls_context_sync` and `bind_rls_context` (preventing PostgreSQL `25001` errors on read-only/ephemeral sessions).
   - Removes the duplicate `bind_rls_context()` call in `RLSSessionFactory.session()` and the fail-open `rls_managed_session` short-circuit in `_do_orm_execute()`, setting `rls_bound = True` solely inside `_rebind_on_begin` after successful GUC binding when `conn is not None`.
   - Strengthens `BaseRepository.__init__()` to require `rls_bound`, an `RLSContext` instance, and `session.in_transaction()`.
2. **Recursive Non-Bypass Role Verification at Startup (`session.py` & `app.py`):**
   - Hardens `RLSSessionFactory.verify_non_bypass_role()` to fail closed on empty `pg_roles`, inspect `rolcreaterole`, and recursively traverse `pg_auth_members` blocking inherited bypass privileges or forbidden roles (`agent-runtime`, `kb_auth_owner`, `kb_infra_owner`, `kanban_migrator`, `kanban_relay`), and invokes it automatically in `kanban/app.py:_run_startup_checks()`.
3. **Verification & Quality Gates:**
   - `5 passed` (`-q -W error`), `79 passed` regression; coverage: `repositories.py` 100%, `test_sec_dbrls_011.py` 99%, `session.py` 97%, `context.py` 96%, `app.py` 88% (non-blocking advisory: 100% on the added startup call). All 6 static gates clean.
