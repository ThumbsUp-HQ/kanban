# KAN-576 Forensic Verification Packet

## Summary
- **Ticket:** `KAN-576` - `[KB-WS-CREATE-CAPABILITY-DEDUPE] Align Workspace Creation Permission Gating (CREATE_WORKSPACE), Fail-Closed Sidebar UI, and Deduplicate /api/v1/workspaces Rows`
- **Branch:** `feat/KAN-576-ws-create-dedupe` (branched cleanly from `583623cf` / `p6_27_workflow_gate_transcripts`)
- **API Specialist Gate:** `APPROVED` (verbatim report in `docs/qa/KAN-576/api-specialist-review.md`)
- **UI Specialist Gate:** `APPROVED` (verbatim report in `docs/qa/KAN-576/ui-specialist-review.md`)

## Implemented Deliverables
1. **Linear Forward Migration `p6_28_dedupe_list_user_workspaces` (`database/migrations/`):**
   - Generated via `uv run kanban-ctl db new-migration p6_28_dedupe_list_user_workspaces` right after `p6_27_workflow_gate_transcripts` (verified via `uv run kanban-ctl db check-migrations --static-only` - 90 valid migrations, single head).
   - Updated `kb_auth_list_user_workspaces(UUID)` with `DISTINCT ON (w.id)` ordered by explicit role precedence (`SERVER_ADMIN` > `WORKSPACE_ADMIN` > `PROJECT_ADMIN` > `WORKSPACE_MEMBER`/`MEMBER` > `VIEWER` > `WORKSPACE_GUEST`) and deterministic outer `ORDER BY ranked.name ASC, ranked.slug ASC, ranked.id ASC`.
   - Paired with clean `.down.sql` rollback and `database/tests/migrations/test_p6_28_dedupe_list_user_workspaces_migration.py`.
2. **Backend `/api/v1/auth/me` & `/api/v1/workspaces` (`kanban/api/v1/user_settings.py`, `kanban/api/v1/auth_session.py`, `kanban/api/v1/workspaces.py`, `kanban/security/ratelimit/__init__.py`):**
   - Preserved `GranularPermission.WORKSPACE_CREATE.value` (`"workspace:create"`) excluded from `DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_ADMIN"]`.
   - Updated `build_me_response` (`kanban/api/v1/user_settings.py`) and declared typed `UserProfileResponse` on `/api/v1/auth/me` (`GET`/`PATCH`) and `/api/v1/auth/me/avatar` (`PUT`/`DELETE`), emitting `"CREATE_WORKSPACE"` in `workspace_capabilities` and evaluated `workspace_permissions: list[str]` only when `evaluate_granular_permissions(session, caller, caller.workspace_id)` contains `"workspace:create"` (honoring custom RBAC roles, OBO agent intersection, `token_scopes`, and `CredentialBoundary`, failing closed on errors).
   - Synchronized `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` (`npm --prefix kanban/web run check:api` exit `0`), and updated `README.md` + `kanban/tests/test_feature_comparison_parity.py` (`90` migrations, `399` OpenAPI schemas).
   - Updated `list_workspaces_endpoint` (`kanban/api/v1/workspaces.py`) to always apply `ORDER BY name ASC, slug ASC, id ASC` in SQL and deduplicate rows via `_dedupe_workspace_responses` by `workspace.id` keeping the highest-precedence role before slicing `[:limit]`.
   - Hardened `create_workspace_endpoint` (`POST /api/v1/workspaces`) with `require_permissions(..., {GranularPermission.WORKSPACE_CREATE.value})`, `_require_workspace_create_aal2` (`require_admin_aal2` for admin principals + `require_aal2(max_age_seconds=900)` and verified admin-provenance check for custom RBAC / credential-bounded principals), and `WORKSPACE_CREATE_PRINCIPAL` principal rate limiting (`5` requests per `3600s`, fail-closed).
3. **Fail-Closed Frontend Sidebar & Deduplication (`kanban/web/src/app/Sidebar.tsx`, `kanban/web/src/app/Topbar.tsx`, `kanban/web/src/features/settings/personalSettingsApi.ts`):**
   - Added `workspace_permissions?: string[] | null | undefined` to `TopbarUser`, `SidebarProps['user']`, and `UserProfileResponse`.
   - Exported pure `canUserCreateWorkspace(user)` in `Sidebar.tsx` returning `false` when `user` is null/undefined (loading/anonymous), checking `workspace_permissions?.includes('workspace:create') || workspace_capabilities?.includes('CREATE_WORKSPACE') || user.is_server_admin === true`, and never granting creation on `is_workspace_admin` alone while keeping `Workspace Settings` gated on `isWorkspaceOrServerAdmin`.
   - Exported pure `dedupeWorkspaces(items)` in `Sidebar.tsx` merging duplicates by `id` / `slug` while preserving `is_current: true` and non-`'letters'` icon metadata across `deduplicatedWorkspaces`, `effectiveWorkspacesForCombobox` / `remoteWorkspaces`, and `handleWorkspaceCreated`.
   - Zero JSX `style={{...}}` attributes and `tokens.css` untouched; surgical edits in `Sidebar.tsx` leave `Workspace navigation` clean for `KAN-578`.

## Verification & Proof Summary
- **Static & Contract Gates (`docs/qa/KAN-576/build-check.txt`):**
  - `uv run ruff check` & `uv run ruff format --check`: Exit `0`
  - `uv run mypy`: Exit `0` (`Success: no issues found`)
  - `uv run lint-imports`: Exit `0` (`2 kept, 0 broken`)
  - `uv run kanban-ctl db check-migrations --static-only`: Exit `0` (`OK: All 90 migrations valid. Single head: p6_28_dedupe_list_user_workspaces`)
  - `eslint --max-warnings 0`: Exit `0` (0 errors, 0 warnings)
  - `npm --prefix kanban/web run check:api`: Exit `0`
  - `npm --prefix kanban/web run build`: Exit `0`
  - `.venv/bin/python scripts/check_no_dashes.py --all`: Exit `0` (zero em-dashes or en-dashes)
- **Unit, Integration & Migration Coverage (`docs/qa/KAN-576/unit-test-results.txt`):**
  - Migration lifecycle test (`test_p6_28_dedupe_list_user_workspaces_migration.py`): Passed (upgrade -> multi-role dedupe assertion -> downgrade -> upgrade).
  - Backend API & security suite (`test_workspaces_api.py`, `test_user_personal_settings.py`, `test_granular_rbac_api.py`, etc.): All passed; `kanban/api/v1/workspaces.py` `>=95%`, `kanban/api/v1/user_settings.py` `>=96%`, `kanban/api/v1/auth_session.py` `>=97%`, `kanban/security/ratelimit/__init__.py` `100%`.
  - Frontend Vitest suite (`Sidebar.test.tsx`, `Topbar.test.tsx`, `personalSettingsApi.test.ts`, etc.): All passed; `Sidebar.tsx` `98.87%` stmts / `95.16%` branch / `99.40%` lines, `Topbar.tsx` `98.57%` stmts / `95.97%` branch / `100%` lines, `personalSettingsApi.ts` `100%` across all metrics.
- **Zero-Mock Live ASGI + PostgreSQL Playwright Screenshots (`docs/qa/KAN-576/screenshots/`):**
  - `workspace-admin-1440x900-light.png` - Multi-role `WORKSPACE_ADMIN` (`WORKSPACE_ADMIN` + `WORKSPACE_MEMBER` + `WORKSPACE_GUEST` bindings on `Engineering`): single deduplicated `Engineering` row, `Workspace Settings` present, `+ Create New Workspace` absent.
  - `workspace-admin-1440x900-dark.png` - Same `WORKSPACE_ADMIN` verification in Dark theme (`1440x900`).
  - `workspace-admin-390x844-mobile.png` - Same `WORKSPACE_ADMIN` verification in Mobile drawer (`390x844`).
  - `server-admin-1440x900-light.png` - `SERVER_ADMIN` (`workspace:create` / `CREATE_WORKSPACE` granted): deduplicated `Design` + `Engineering` rows, `Workspace Settings` and `+ Create New Workspace` visible (`1440x900` Light).
  - `server-admin-1440x900-dark.png` - Same `SERVER_ADMIN` verification in Dark theme (`1440x900`).
  - `server-admin-390x844-mobile.png` - Same `SERVER_ADMIN` verification in Mobile drawer (`390x844`).
