## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/deps.py` | `L420-L485` | `resolve_active_workspace_id` + `session.info["workspace_id"]` exposure |
| `kanban/api/v1/admin/webhooks.py` | `L109-L124, L196-L429` | Scoped `Project` 404 check + `active_ws_id` sync |
| `kanban/api/v1/repo_bindings.py` | `L191-L449` | `active_ws_id` sync for `WorkspaceSettings` and row stamping |
| `kanban/api/v1/attachments.py` | `L226-L377` | `active_ws_id` sync for permissions, `Issue`, and `Attachment` stamping |
| `kanban/tests/api/test_sec_cntweb_016.py` | `L1-L1169` | Feature & Security Test Suite |

---

# Message to Reality-Checker - KAN-672 (SEC-CNTWEB-016)

## Scope and Security Closure
`SEC-CNTWEB-016` (`CWE-284`) closes two related cross-workspace authorization and RLS desynchronization gaps:

1. **Session Workspace Propagation (`kanban/api/deps.py`)**:
   - `get_rls_session` exposes the resolved `target_ws_id` on `session.info["workspace_id"]` alongside `session.info["scoped_workspace_id"]`, and cleans up both keys in `finally:`.
   - Added `resolve_active_workspace_id(session, caller)` returning `session.info.get("workspace_id")` (or `scoped_workspace_id`), falling back to `caller.workspace_id` when unset or non-UUID.

2. **Cross-Workspace `project_id` Validation in Admin Webhooks (`kanban/api/v1/admin/webhooks.py`)**:
   - Added `_verify_project_in_workspace(session, project_id, workspace_id)` querying `Project.id` scoped to `Project.workspace_id == workspace_id` and failing closed with uniform RFC 7807 `404 PROJECT_NOT_FOUND` (`detail="Project was not found in the active workspace."`) when absent or in a foreign workspace.
   - Enforced in both `create_subscription` and `update_subscription` whenever `body.project_id is not None`, eliminating FK error oracles and cross-tenant project bindings (including for `SERVER_ADMIN`).
   - Replaced all `caller.workspace_id` references across `list_subscriptions`, `create_subscription`, `get_subscription`, `update_subscription`, `delete_subscription`, and `list_deliveries` (including `WorkspaceSettings.air_gap_mode` lookup, row `workspace_id` stamping, and `CRYP-04` AES-GCM AAD binding) with `active_ws_id = resolve_active_workspace_id(session, caller)`.
   - Kept KAN-671's `_get_kek = get_kek_provider` 100% intact.

3. **Consistent `X-KB-Scope-Workspace` Sync (`kanban/api/v1/repo_bindings.py`, `kanban/api/v1/attachments.py`)**:
   - `repo_bindings.py`: resolves `active_ws_id = resolve_active_workspace_id(session, caller)` and `scoped_caller` (`replace(caller, workspace_id=active_ws_id)` when shifted) across `list_repo_bindings`, `create_repo_binding`, `refresh_repo_binding`, and `delete_repo_binding` so `get_project_or_404`, `WorkspaceSettings.air_gap_mode`, `ProjectRepoBinding.workspace_id`, and `record_repo_binding_metric` all align with PostgreSQL RLS `target_ws_id`, while keeping KAN-671's `_get_kek = get_kek_provider` intact.
   - `attachments.py`: resolves `active_ws_id = resolve_active_workspace_id(session, caller)` across `_verify_project_upload_precheck`, `_verify_upload_permissions`, and `upload_attachment` so `get_project_or_404`, `evaluate_granular_permissions`, `require_permissions`, `Issue.workspace_id`, `Attachment.workspace_id`, and `ActivityRecord.workspace_id` all align with PostgreSQL RLS `target_ws_id`.

4. **Zero Out-of-Scope Modifications**:
   - Only `kanban/api/deps.py`, `kanban/api/v1/admin/webhooks.py`, `kanban/api/v1/repo_bindings.py`, `kanban/api/v1/attachments.py`, `kanban/tests/api/test_sec_cntweb_016.py`, and `docs/qa/KAN-672/` were modified/added (`kanban/attachments/pdf.py` untouched).
   - Note for database follow-up: `workspace_settings_select_rls` (`p4_09a_workspace_settings.up.sql:L25-L29`) requires `cardinality(app_effective_principal_set()) > 0`, which hides `workspace_settings` rows from cross-workspace `SERVER_ADMIN` principals whose `principals.workspace_id` differs from `app_current_workspace_id()` (not modified here as `database/` is out of scope). Multi-workspace users whose `principals.workspace_id` matches the target workspace evaluate `WorkspaceSettings.air_gap_mode` under RLS without issue.

## Forensic Proof Inventory (`docs/qa/KAN-672/`)
- `unit-test-results.txt` - Verbatim pytest and branch-coverage outputs: `268 passed` (`-W error`) across `test_sec_cntweb_016.py` + `test_sec_cntweb_015.py` + `kanban/tests/content/`, and `314 passed` (`-W error`) across the extended API/attachment/webhook regression suite (`deps.py` 99%, `admin/webhooks.py` 99%, `repo_bindings.py` 99%, `attachments.py` 95%, total 98%).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy` (1710 files), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all`.
- `contract-sample.json` - Sample authorized `X-KB-Scope-Workspace` requests/responses and fail-closed `404 PROJECT_NOT_FOUND` / `400 AIR_GAP_RESTRICTION` contracts.
- `git-diff.patch` - Scoped unified diff strictly from the KAN-672 code/test commit (`git show --format="" <CODE_COMMIT> -- kanban/`).
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
