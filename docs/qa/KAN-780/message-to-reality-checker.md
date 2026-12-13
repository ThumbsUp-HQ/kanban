## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/admin/destructive.py` | `L13-L19, L272-L294` | Primary Source |
| `kanban/services/destructive_lifecycle.py` | `L315-L1321` | Primary Source |
| `kanban/tests/api/test_sec_rbac_012.py` | `L1-L729` | Test |

---

# Verification Packet for KAN-780 (SEC-RBAC-012)

## Summary of Changes

Closed `SEC-RBAC-012` (`CWE-367`, `A01:2021`) across [destructive_lifecycle.py](../../kanban/services/destructive_lifecycle.py) and [destructive.py](../../kanban/api/v1/admin/destructive.py), branched cleanly from `e0efb1f0` onto `fix/KAN-780-destructive-lifecycle-toctou`.

## Requirement-to-Proof Matrix

1. **Re-verify `require_capability(session, caller, target_obj.id, Capability.DELETE)` in `execute_delete` (both `trash` and `permanent_purge`) and enforce scope/boundary/DENY in `request_delete`:**
   - Updated `request_delete` (`kanban/services/destructive_lifecycle.py#L708-L722`) to call `await require_capability(session, caller, obj.id, Capability.DELETE)` unconditionally for both `trash` and `permanent_purge`, blocking read/bounded/ACL-denied `SERVER_ADMIN` callers at Stage 1.
   - Updated `execute_delete` (`kanban/services/destructive_lifecycle.py#L850-L867`) to re-verify `_is_server_admin(session)` (for `permanent_purge`) and `await require_capability(session, caller, target_obj.id, Capability.DELETE)` (for both `trash` and `permanent_purge`) after claiming the single-use confirmation token and checking caller/target/phrase, committing the token burn before re-raising on authorization failure (`#L851-L864`).
   - Proven by `test_case_2a_stage2_trash_toctou_and_burned_token` and `test_case_2b_permanent_purge_scope_boundary_and_acl_deny` in `kanban/tests/api/test_sec_rbac_012.py`.

2. **Set `kanban.allow_project_delete='on'` strictly after authorization:**
   - Removed pre-authorization `SET LOCAL kanban.allow_project_delete = 'on'` from `_resolve_target_entity`, `compute_object_blast_radius`, `request_delete`, and `execute_delete`.
   - In `_resolve_target_entity` (`target_kind == "module"`, `#L317-L336`), resolved `ObjectRecord` first and enforced `require_capability(..., Capability.DELETE)` prior to setting `kanban.allow_project_delete = 'on'`; in `compute_object_blast_radius` (`#L462-L463`), `request_delete` (`#L722`), `execute_delete` (`#L866`), and `restore_object` (`#L1308`), `kanban.allow_project_delete = 'on'` is set only after `require_capability` passes.
   - Proven by `test_case_3_direct_service_allow_project_delete_and_trash_parity` in `kanban/tests/api/test_sec_rbac_012.py`.

3. **Cascade project soft-trash (and symmetric restore) to all descendant IDs in `live_blast`:**
   - Extracted shared `_collect_project_descendant_ids` helper (`kanban/services/destructive_lifecycle.py#L379-L420`) reused in both `compute_object_blast_radius` (`#L526-L534`) and `restore_object` (`#L1308-L1319`).
   - Updated `execute_delete` (`#L925-L932`) when `mode == "trash"` and `target_kind == "project"` to soft-delete all `live_blast.descendant_ids` (`issues`, `docs`, `pages`, `stickies`, `cycles`, `modules`, `views`) and updated `restore_object` (`#L1308-L1319`) symmetrically for objects soft-deleted at the same timestamp.
   - Proven by `test_case_1_authorized_cascade_trash_restore_purge_and_group_list` in `kanban/tests/api/test_sec_rbac_012.py`.

4. **Include `PrincipalGroupClosure` in `api_admin_list_trash`:**
   - Updated `api_admin_list_trash` (`kanban/api/v1/admin/destructive.py#L274-L290`) to resolve project IDs where the caller holds `PROJECT_ADMIN` either directly or via `PrincipalGroupClosure.ancestor_group_id`.
   - Proven by `test_case_1_authorized_cascade_trash_restore_purge_and_group_list` (`GET /api/v1/admin/trash`) and `test_case_3_direct_service_allow_project_delete_and_trash_parity` (`api_admin_list_trash` direct call) in `kanban/tests/api/test_sec_rbac_012.py`.

## Verification Artifacts

- `docs/qa/KAN-780/unit-test-results.txt`: `5 passed in 2.73s` standalone (`test_sec_rbac_012.py`, `-q -W error`) and `43 passed in 41.37s` across 6 destructive lifecycle, admin trash, crypto-shred, and redteam regression suites (`-q -W error`, `95%` coverage on `kanban/api/v1/admin/destructive.py`, `95%` on `kanban/services/destructive_lifecycle.py`, `99%` on `kanban/tests/api/test_sec_rbac_012.py`, `96%` combined branch+statement coverage).
- `docs/qa/KAN-780/build-check.txt`: All 5 static gates passed (`ruff check .`, `ruff format --check .` 4014 files, `mypy` 1655 files, `lint-imports` 1466 files / 2 kept / 0 broken, `python -m scripts.check_no_dashes --all`).
- `docs/qa/KAN-780/contract-sample.json`: Authorized happy-path and rejected Stage-2 TOCTOU / bounded `permanent_purge` contracts (`Visual browser screenshots: N/A - Non-UI Ticket`).
- `docs/qa/KAN-780/git-diff.patch`: Clean unified diff generated via `git diff --cached e0efb1f0`.
- `docs/qa/KAN-780/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
