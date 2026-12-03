# API & Backend Specialist Forensic Audit: `KAN-601` (`[KB-NAVIGATION-AND-SETTINGS-IA-OVERHAUL] Declutter Sidebar & Admin Footer, Fix Workspace Settings Tab Shift & Overhaul Project Settings into In-Place 3-Group IA`)

- **Ticket:** `KAN-601`
- **Audited Commit (`main`):** `024063acff80f6ee66854e20ff7a63cee19a43f7`
- **Reviewer:** `backend-architect` (Read-Only Specialist Subagent)
- **Scope:** Read-only `AAL1` vs mutating `AAL2` security boundary on `GET /api/v1/projects/{project}/approved-wasm-modules` (`workflow_hooks.py`, `builtins.py`), backwards-compatible route redirects (`routes.tsx`), `WorkspaceSettingsPage` `Access` tab API/RBAC invariants, and `ProjectSettingsPage` 3-group IA embedded studio contracts (`McpAccessStudio`, `WorkflowStudioPage`, `CustomFieldDefinitionEditor`).

---

## 1. Evidence & Artifact Verification

1. **QA Proof Packet (`docs/qa/KAN-601/`):**
   - Verified `docs/qa/KAN-601/git-diff.patch`, `docs/qa/KAN-601/unit-test-results.txt` (Backend Pytest: `35 passed` with `97%` aggregate branch coverage - `workflow_hooks.py` at `100%` and `builtins.py` at `95%`; Frontend Vitest: `806 passed` across `37` files with `99.01%` statement and `95.26%` branch coverage), and `docs/qa/KAN-601/build-check.txt` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `tsc -b --noEmit`, `eslint --max-warnings 0`, `vite build`, and `check_no_dashes` all `exit_code=0`).

2. **Backend API & `AAL1`/`AAL2` Security Boundary (`workflow_hooks.py` & `builtins.py`):**
   - **`GET /api/v1/projects/{project}/approved-wasm-modules` (`kanban/api/v1/workflow_hooks.py:183-207`):**
     - Preserves the `25.0ms` anti-enumeration timing floor (`timing_floor(floor_ms=25.0)`), `get_project_or_404(session, caller, project)`, and `WorkflowHookService.require_admin(session, caller, project_obj.id)` (`404 NOT_FOUND` for non-admin principals).
     - Computes `can_seed = caller.aal_level >= AAL2_MIN_LEVEL`, passing `allow_seed=can_seed` to `ensure_approved_wasm_modules` and committing (`await session.commit()`) strictly when `can_seed` is `True`.
   - **Read-Only Built-In Wasm Summary Projection (`kanban/workflows/builtins.py:171-287`):**
     - Extracted `_seed_missing_or_outdated_builtins` and gated its execution on `if allow_seed:`.
     - When `allow_seed=False` (`AAL1` project/workspace/server admin browsing embedded `WorkflowStudioPage`), zero `INSERT` or `UPDATE` statements are issued against `approved_wasm_modules` (avoiding `FORCE ROW LEVEL SECURITY` `AAL2` `WITH CHECK` violations and keeping `GET` side-effect-free), while still returning canonical SHA-256 summaries for all verified built-in formulas (`qa-proof-validator`, `security-invariant-validator`, `auto-label-mutator`) alongside existing workspace-approved rows.
   - **Strict `AAL2` Enforcement Preserved on All Mutations (`hooks_service.py`, `workflow_hooks.py`):**
     - Every state-changing workflow-hook endpoint (`POST /projects/{project}/workflow-hooks`, `PATCH /workflow-hooks/{hook_id}`, `POST /workflow-hooks/{hook_id}/enable`, `POST /workflow-hooks/{hook_id}/disable`, `DELETE /workflow-hooks/{hook_id}`, `POST /projects/{project}/workflow-hooks/reorder`, and `POST /projects/{project}/workflow-hooks/sync-defaults`) continues to enforce `WorkflowHookService.require_aal2(caller)` (`403 AAL2_REQUIRED` at `AAL1`).
     - When an admin steps up to `AAL2` to attach or update a sync hook referencing a built-in Wasm SHA-256 on a previously unseeded workspace, `create_hook` and `update_hook` atomically materialize the row via `seed_builtin_wasm` inside the `AAL2`-authorized transaction.
     - Forensically verified by `test_approved_wasm_modules_aal1_project_admin_read_and_aal2_mutation_gate` (`test_workflow_hooks_api.py:1131-1175`) and `test_ensure_approved_wasm_modules` (`test_qa_proof_validator_wasm.py:180-255`).

3. **Frontend Route & API Consumption Contracts (`routes.tsx`, `WorkspaceSettingsPage.tsx`, `ProjectSettingsPage.tsx`):**
   - **Canonical `/settings/workspace` & Legacy Route Compatibility (`routes.tsx`):**
     - `/settings/workspace`, `/settings/workspace/mcp` (`WorkspaceMcpRedirect`), `/settings/workspace/ai` (`AdminRouteGuard`), and `/settings/workspace/agents` (`AdminRouteGuard`) coexist cleanly with legacy `/workspaces/settings*` routes.
     - Legacy project sub-routes `/projects/:projectKey/settings/{mcp,custom-fields,workflows}` (and `/w/:workspaceSlug/p/:projectKey/settings/...`) redirect seamlessly via `ProjectSettingsTabRedirect` while preserving existing query parameters.
   - **`WorkspaceSettingsPage` `Access` Tab (`WorkspaceSettingsPage.tsx`):**
     - Restricted strictly to `WORKSPACE_ADMIN` / `SERVER_ADMIN` (`isWsOrServerAdmin`); project-only admins remain locked to `activeTab = 'trash'` and non-admins receive the read-only non-enumerating fallback without calling `/api/v1/admin/*` principal or workspace-settings endpoints.
     - Summarizes transparent workspace sharing posture (`default_project_visibility`, `Users` / `Groups` / `Agents` counts, administrative role grant count, `air_gap_mode`, `session_idle_timeout_min`, and `mcp_key_max_ttl_days`) directly from already-loaded `/api/v1/admin/workspace-settings` and `/api/v1/admin/principals?limit=100` responses without extra round-trips or cross-tenant exposure, paired with `scrollbar-gutter: stable` (`AppShell.css`) to prevent horizontal tab shift.
   - **`ProjectSettingsPage` 3-Group IA & Embedded Studios (`ProjectSettingsPage.tsx`):**
     - Enforces `isProjectAdmin` at the page gate before mounting any category group (`Standard`, `Security`, `Advanced`) or embedded studio.
     - `McpAccessStudio` (`tier="project"`, `embedded`, `projectKeyOverride={projectKey}`), `WorkflowStudioPage` (`projectKeyOverride={projectKey}`, `isAdmin={true}`, `embedded`), and `CustomFieldDefinitionEditor` (`projectKey={projectKey}`, `isAdmin={true}`, `embedded`, with `ensureSessionCsrfToken()` pre-hydration on tab activation) align cleanly with backend `/api/v1/projects/{project}/workflow-hooks` and `/api/v1/projects/{project}/custom-fields` REST contracts, CSRF checks, and `AAL2` step-up prompts.

---

## 2. Security, Backwards Compatibility & Performance Assessment

- **Least Privilege & `AAL2` Defense-in-Depth:** `AAL1` project admins can inspect workflow automation rules and approved Wasm modules without triggering database write side effects or RLS failures, while all script/hook/custom-field mutations remain gated behind `AAL2` and CSRF validation.
- **Zero Broken Deep Links:** All historical `/workspaces/settings*` and `/projects/:projectKey/settings/{mcp,workflows,custom-fields}` URLs resolve deterministically to the updated in-place settings tabs with query parameters intact.
- **Zero New Dependencies:** Pure application-layer refactor with `100%` coverage on `workflow_hooks.py` and `95%+` branch coverage across modified backend and frontend modules.

Verdict: APPROVED
