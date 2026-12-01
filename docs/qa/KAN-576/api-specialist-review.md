# API & Security Specialist Review - KAN-576

- **Ticket:** `KAN-576` (`[KB-WS-CREATE-CAPABILITY-DEDUPE] Align Workspace Creation Permission Gating (CREATE_WORKSPACE), Fail-Closed Sidebar UI, and Deduplicate /api/v1/workspaces Rows`)
- **Reviewer:** `api-spec-2` (API & Security Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan576-b8a31c04`
- **Branch:** `feat/KAN-576-ws-create-dedupe`
- **Commit SHA:** `5265feec2269ebbe5d90cbafcf643411817554fd`
- **Verdict:** **APPROVED**

## Scope Audited

1. **Linear Database Migration `p6_28_dedupe_list_user_workspaces` (`database/migrations/`):**
   - Verified linear single-head migration `p6_28_dedupe_list_user_workspaces` (`Revises: p6_27_workflow_gate_transcripts`, `OK: All 90 migrations valid`).
   - Replaces `kb_auth_list_user_workspaces(UUID)` (`SECURITY DEFINER`, `SET search_path = pg_catalog, public`, `OWNER TO kb_auth_owner`, `REVOKE ALL ... FROM PUBLIC`, `GRANT EXECUTE ... TO kanban_app`) with `DISTINCT ON (w.id)` ordered by role precedence (`SERVER_ADMIN` > `WORKSPACE_ADMIN` > `PROJECT_ADMIN` > `WORKSPACE_MEMBER`/`MEMBER` > `VIEWER` > `WORKSPACE_GUEST`) and `ORDER BY name ASC, slug ASC, id ASC` across both `SERVER_ADMIN` and standard branches, preserving icon columns (`icon_type`, `icon_emoji`, `icon_sha256`) and reversible `.down.sql`.
   - Verified `database/tests/migrations/test_p6_28_dedupe_list_user_workspaces_migration.py` (`1 passed`).

2. **`/api/v1/auth/me` Explicit `CREATE_WORKSPACE` Capability & `workspace_permissions` (`kanban/api/v1/user_settings.py`, `kanban/api/v1/auth_session.py`):**
   - Confirmed `GranularPermission.WORKSPACE_CREATE.value` (`"workspace:create"`) remains excluded from `DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_ADMIN"]`.
   - Added strict `UserProfileResponse` (`ConfigDict(extra="forbid")`) exposing `workspace_permissions: list[str]` and emitting `"CREATE_WORKSPACE"` in `workspace_capabilities` only when `evaluate_granular_permissions(async_session, principal, principal.workspace_id)` contains `"workspace:create"` (honoring custom RBAC roles, OBO agent intersection, `token_scopes`, and `CredentialBoundary`, and failing closed to `set()` on errors).
   - Synchronized `kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`, `README.md`, and `kanban/tests/test_feature_comparison_parity.py` (`90` migrations, `399` schemas; `npm run check:api` exit `0`).

3. **`GET /api/v1/workspaces` Deduplication & `POST /api/v1/workspaces` Hardening (`kanban/api/v1/workspaces.py`, `kanban/security/ratelimit/__init__.py`):**
   - `list_workspaces_endpoint`: orders SQL results by `name ASC, slug ASC, id ASC`, enforces `boundary.allows_workspace`, and collapses duplicate workspace IDs via `_dedupe_workspace_responses` keeping the highest-precedence role before slicing `[:limit]`.
   - `create_workspace_endpoint`: enforces `require_permissions(..., {GranularPermission.WORKSPACE_CREATE.value})`, `_require_workspace_create_aal2` (`require_admin_aal2` for admin roles; verified `surface == "admin"` + `has_aal2_provenance` boundary check and `require_aal2(max_age_seconds=900)` for custom RBAC principals), and `WORKSPACE_CREATE_PRINCIPAL` rate limiting (`limit=5`, `window_seconds=3600`, `fail_mode="closed"`).

4. **Frontend Alignment (`Sidebar.tsx`, `Topbar.tsx`):**
   - `canUserCreateWorkspace(user)` fails closed (`false`) when `user` is `null`/`undefined` and never grants creation from `is_workspace_admin` alone; `dedupeWorkspaces(items)` merges duplicates cleanly across switcher surfaces.

## Verification Results

- **Backend & DB Pytest + Coverage:** `131 passed` (`kanban/api/v1/workspaces.py`: `95%`, `kanban/api/v1/user_settings.py`: `96%`, `kanban/api/v1/auth_session.py`: `97%`, `kanban/security/ratelimit/__init__.py`: `100%`, combined `96%`) plus migration lifecycle test (`1 passed`).
- **Static & Architecture Gates:** `uv run kanban-ctl db check-migrations --static-only` (`OK: All 90 migrations valid`), `uv run lint-imports` (`Contracts: 2 kept, 0 broken`), `uv run ruff check .` (`All checks passed!`), `uv run ruff format --check` (`9 files already formatted`), `uv run mypy` (`Success: no issues found`), and `python3 scripts/check_no_dashes.py --all` (`0`).
