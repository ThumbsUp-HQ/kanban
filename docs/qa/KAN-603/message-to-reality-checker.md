# Verification Proof Packet for KAN-603

## Ticket Summary
`KAN-603`: `[KB-WORKSPACE-NAME-CONSOLIDATION]` Merge Redundant `workspace_settings.display_name` into Authoritative `workspaces.name` Across DB, API, UI & MCP.

## Implemented Changes
1. **Database Migration & ORM Parity (`database/`):**
   - Scaffolded linear migration `p6_36_drop_workspace_settings_display_name` (linearized on `main` to revise `p6_35_project_public_shares`) via `uv run kanban-ctl db new-migration`.
   - `database/migrations/sql/p6_36_drop_workspace_settings_display_name.up.sql`: updated `initialize_workspace_settings()` trigger function to stop inserting `display_name` and executed `ALTER TABLE workspace_settings DROP COLUMN display_name;`.
   - `database/migrations/sql/p6_36_drop_workspace_settings_display_name.down.sql`: reversible rollback re-adding `display_name`, backfilling `substring(w.name FROM 1 FOR 80)`, restoring `NOT NULL` + `workspace_settings_display_name_check` (`1..80` chars), and restoring `initialize_workspace_settings()`.
   - `database/models/workspace_settings.py`: removed `WorkspaceSettings.display_name` column and `workspace_settings_display_name_check` constraint to maintain strict ORM parity.
   - `database/tests/migrations/test_p6_36_drop_workspace_settings_display_name_migration.py`: verified upgrade, post-upgrade workspace insert trigger, downgrade backfill + constraint + trigger restoration, and re-upgrade to `p6_36_drop_workspace_settings_display_name`.

2. **Backend REST & MCP Consolidation (`kanban/` + `mcp/`):**
   - `kanban/api/v1/admin/workspace_settings.py` & `kanban/api/v1/workspaces.py`: consolidated workspace name writes to `workspaces.name` (`1..200` chars) across `PATCH /api/v1/workspaces/{id}`, `PATCH /api/v1/admin/workspace-settings`, and `PATCH /api/v1/workspaces/{ref}/settings`.
   - Kept `display_name` (`1..200` chars, `deprecated=True`) as a backward-compatible input alias (`effective_name = body.name if body.name is not None else display_name`) and mirrored `display_name = ws.name` (`deprecated=True`) on `WorkspaceSettingsResponse` without emitting Python runtime deprecation warnings.
   - `mcp/surfaces/admin/configure_workspace.py`: added `"name"` (`1..200` chars) as primary setting key in `_ALLOWED_SETTING_KEYS` and `CONFIGURE_WORKSPACE_SCHEMA`, while preserving `"display_name"` (`1..200` chars) as a backward-compatible alias mapped to `"name"` so MCP renames persist to `workspaces.name`.
   - Regenerated `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` via `pnpm --dir kanban/web run gen:api`.

3. **Frontend Form Cleanup & Sidebar Deduplication (`kanban/web/src/`):**
   - `kanban/web/src/features/settings/WorkspaceSettingsPage.tsx`: removed `displayName` state, `display_name` from `PATCH` payload, and the redundant `#ws-display-name-input` (`data-testid="workspace-display-name-input"`) form group; retained single `#ws-name-input` (`Workspace Name`, `maxLength={200}`) and `#ws-slug-input` (`Workspace URL Slug`) with live `<ExampleSnippet inline value="/w/<slug>/..." />` preview.
   - `kanban/web/src/app/Sidebar.tsx`: updated `dedupeWorkspaces` to deduplicate strictly by canonical `id` and `slug`, removing hardcoded `'default workspace'` name matching.

## Proof Artifacts in `docs/qa/KAN-603/`
- `git-diff.patch`: Full unified diff of all code, migration, OpenAPI/schema, and test changes on branch `feat/KAN-603`.
- `migration-and-orm-check.txt`: Raw unedited post-linearization output on `main` of `uv run kanban-ctl db check-migrations --static-only` (100 migrations valid, single head `p6_37_user_project_order`, with `p6_36_drop_workspace_settings_display_name` revising `p6_35_project_public_shares`) and Pytest (`test_p6_36_drop_workspace_settings_display_name_migration.py`, `test_p1_17_models.py`, `test_p1_14_rls_catalog.py`: 11/11 passed; `test_feature_comparison_parity.py`: 10/10 passed).
- `unit-test-results.txt`: Raw unedited Pytest + Coverage + Vitest output:
  - Backend REST + Entity Icons + Feature Toggles: all passed.
  - MCP `configure_workspace`: 10/10 passed (including `81..200`-char names via both `name` and `display_name`).
  - Python coverage on touched files: `database/models/workspace_settings.py` (100%), `kanban/api/v1/admin/workspace_settings.py` (97%), `mcp/surfaces/admin/configure_workspace.py` (97%), `kanban/api/v1/workspaces.py` (93%, 100% on modified lines), combined >95%.
  - Frontend Vitest (`WorkspaceSettingsPage.test.tsx`, `Sidebar.test.tsx`): 93/93 passed (2/2 files).
- `build-check.txt`: Raw unedited output of `make check` (ruff check, ruff format, mypy, lint-imports, check_no_dashes, check-migrations) and `pnpm --dir kanban/web typecheck && lint && build && check:api`.
- `screenshots/`: Four zero-mock live FastAPI + PostgreSQL + Playwright screenshots showing the single "Workspace Name" input, "Workspace URL Slug" with live `/w/general/...` preview, absence of "Display Name", and live sidebar + topbar sync to "Platform Engineering" after rename:
  - `workspace-settings-desktop-light-1440x900.png`
  - `workspace-settings-desktop-dark-1440x900.png`
  - `workspace-settings-mobile-light-390x844.png`
  - `workspace-settings-mobile-dark-390x844.png`
- `changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c docs/qa/KAN-603/changed-files-manifest.txt`.
