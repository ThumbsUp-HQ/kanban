# API Specialist Review - KAN-780 (SEC-RBAC-012)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-780` (`[SEC-RBAC-012][HIGH] Missing Stage-2 Capability.DELETE Re-Check, permanent_purge Scope Bypass, and Incomplete Project Soft-Trash`)
- **Commit Reviewed:** `b702338f` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/services/destructive_lifecycle.py](file:///home/adamoutler/kanban/kanban/services/destructive_lifecycle.py)
- [kanban/api/v1/admin/destructive.py](file:///home/adamoutler/kanban/kanban/api/v1/admin/destructive.py)
- [docs/qa/KAN-780/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-780/git-diff.patch)
- [docs/qa/KAN-780/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-780/unit-test-results.txt)
- [docs/qa/KAN-780/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-780/build-check.txt)

## Architecture & Security Evaluation

1. **Stage-1 & Stage-2 `Capability.DELETE` Enforcement Across Both Modes (`destructive_lifecycle.py`):**
   - `request_delete()` now unconditionally invokes `await require_capability(session, caller, obj.id, Capability.DELETE)` for both `trash` and `permanent_purge`, preventing read-only, project-bounded, or explicitly denied `SERVER_ADMIN` credentials from bypassing `token_scopes`, `CredentialBoundary`, or `DENY` ACLs.
   - `execute_delete()` re-verifies live `_is_server_admin(session)` (for `permanent_purge`) and `await require_capability(session, caller, target_obj.id, Capability.DELETE)` (for both `trash` and `permanent_purge`) after claiming the confirmation token, committing token consumption on failure so revoked tokens cannot be replayed across the 300-second TTL window.

2. **Post-Authorization `kanban.allow_project_delete` Guard:**
   - Moves `SET LOCAL kanban.allow_project_delete = 'on'` strictly after `require_capability(..., Capability.DELETE)` in `_resolve_target_entity()` (resolving modules via `objects` spine first), `compute_object_blast_radius()`, `request_delete()`, `execute_delete()`, and `restore_object()`.

3. **Complete Project Soft-Trash & Symmetric Restore Cascade:**
   - Extracts `_collect_project_descendant_ids()` collecting issues, docs, pages, stickies, cycles, modules, and views for a project.
   - `execute_delete()` soft-trashes all `live_blast.descendant_ids` via `UPDATE objects SET deleted_at = :now WHERE id = ANY(:descendant_ids) AND deleted_at IS NULL`, and `restore_object()` symmetrically restores all collected descendant objects matching `deleted_at = :del_ts`.

4. **Group-Inherited `PROJECT_ADMIN` Parity in `/admin/trash` (`kanban/api/v1/admin/destructive.py`):**
   - `api_admin_list_trash()` now joins `PrincipalGroupClosure` (`RoleBinding.principal_id == caller.principal_id | RoleBinding.principal_id.in_(ancestor_subq)`) when resolving `PROJECT_ADMIN` project scopes, eliminating missing trash visibility for group-inherited project admins.

## Verification & Quality Gates
- **Standalone Security Gate (`test_sec_rbac_012.py -q -W error`):** `5 passed in 2.73s`
- **Combined Destructive Lifecycle, Admin Trash & Security Regression (`-q -W error`):** `43 passed in 41.37s`
- **Coverage:** `kanban/api/v1/admin/destructive.py` **95%**, `kanban/services/destructive_lifecycle.py` **95%**, `test_sec_rbac_012.py` **99%** (combined **96%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`4014` files), `mypy` (`1655` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all clean with exit code `0`.
