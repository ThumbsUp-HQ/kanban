# API Specialist Review - KAN-829 (SEC-DOMAIN-010)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-829` (`[SEC-DOMAIN-010][HIGH] Workspace-Wide Principal Enumeration in View Assignee Buckets and Hardcoded Default Cursor HMAC Secrets`)
- **Commit Reviewed:** `bc4c7bf5` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/services/query_engine.py` (verified live at `bc4c7bf5`)
- `kanban/services/search.py`
- `kanban/services/activity_feed.py`
- `docs/qa/KAN-829/git-diff.patch`
- `docs/qa/KAN-829/message-to-reality-checker.md`

## Evaluation
1. **Project-Scoped Assignee Buckets Harmonized with `KAN-790` RLS (`query_engine.py`):**
   - `_fetch_assignee_buckets(session, workspace_id, project_id)` restricts candidate principals to `ACTIVE` `USER`/`AGENT` rows in `workspace_id` and filters them through `SELECT filter_principals_with_object_view(:proj_id, CAST(:pids AS uuid[]))` (harmonized at `bc4c7bf5` with `KAN-790`'s restricted `effective_resource_access_select_rls`). This prevents single-project viewers from enumerating workspace-wide principals, private-project members, disabled accounts, or groups while remaining fully compatible with non-admin RLS sessions.
2. **HKDF-Derived Cursor HMAC Keys & Removal of Hardcoded Secrets (`query_engine.py`, `search.py`, `activity_feed.py`):**
   - Removes `_DEFAULT_SIGNING_KEY`, `_DEFAULT_CURSOR_KEY`, and `_DEFAULT_CURSOR_SECRET`.
   - `resolve_cursor_hmac_key()` loads `SESSION_HMAC_KEY` from `load_key_material()` or canonical env vars, fails closed outside pytest with RFC 7807 HTTP `500 KEY_MATERIAL_UNAVAILABLE` (and uses a per-process 32-byte CSPRNG root under `PYTEST_CURRENT_TEST`), and derives purpose-separated 32-byte HKDF subkeys (`cursor/query-engine-v1`, `cursor/search-v1`, `cursor/activity-feed-v1`).
3. **Verification & Quality Gates:**
   - `4 passed` (`test_sec_domain_010.py -q -W error`), `12 passed` predicate compiler, `55 passed` combined regression (`-W error`); coverage: `activity_feed.py` 97%, `query_engine.py` 97%, `search.py` 95%, `test_sec_domain_010.py` 100% (combined 97%); all static gates clean.
