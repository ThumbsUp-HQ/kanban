# API Specialist Review - KAN-742 (SEC-RBAC-009)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-742` (`[SEC-RBAC-009][HIGH] Admin Workspace Scope Synchronization and Drift Prevention Across workspace_settings and link_auditor`)
- **Commit Reviewed:** `bc4c7bf5` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/api/deps.py`
- `kanban/api/v1/admin/workspace_settings.py`
- `kanban/api/v1/admin/link_auditor.py`
- `docs/qa/KAN-742/git-diff.patch`
- `docs/qa/KAN-742/message-to-reality-checker.md`

## Evaluation
1. **Verified Workspace Scope Synchronization (`kanban/api/deps.py`):**
   - `get_rls_session()` records `session.info["scoped_workspace_id"] = target_ws_id` and cleans it up in `finally:`.
   - `require_verified_workspace_admin()`, `_resolve_session_rls_workspace_id()`, and `ensure_verified_workspace_id()` cross-check `session.info["scoped_workspace_id"]`, `session.info["rls_context"].workspace_id`, and PostgreSQL `app_current_workspace_id()`, failing closed with RFC 7807 `403 WORKSPACE_SCOPE_MISMATCH` on any metadata/GUC drift and returning `replace(caller, workspace_id=active_ws_id)` once admin role verification succeeds.
2. **Handler Alignment (`workspace_settings.py` & `link_auditor.py`):**
   - Both routers delegate admin checks to `require_verified_workspace_admin()` and resolve `ws_id = ensure_verified_workspace_id(caller, session)` for all settings, slug conflict, audit scan, list, purge, and activity recording queries.
3. **Verification & Quality Gates:**
   - `4 passed` (`test_sec_rbac_009.py -q -W error`), `136 passed` regression; coverage: `link_auditor.py` 100%, `workspace_settings.py` 97%, `test_sec_rbac_009.py` 97%, `deps.py` 81% (non-blocking advisory: `deps.py` uncovered lines are pre-existing helpers already covered at 99% in `KAN-822`). All 6 static gates clean.
