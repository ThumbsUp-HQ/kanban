# Message to Reality-Checker: KAN-623

## Scope Classification
- **Ticket Type:** Full-Stack Database + REST API + Frontend UI Feature (`KAN-623`: Drag-Handle Reordering of Projects on Workspace Home with Per-User Persistence and Live Sidebar/Switcher Sync).
- **UI Screenshots:** 8 zero-mock live-backend Playwright screenshots captured in `docs/qa/KAN-623/screenshots/` across `1440x900` Light Mode, `1440x900` Dark Mode, and `390x844` Mobile/Coarse-Pointer viewports against real FastAPI + PostgreSQL 16 (FORCE RLS) + built Vite bundle (zero mocks).
- **Zero New Dependencies:** Implemented using existing `@atlaskit/pragmatic-drag-and-drop/element/adapter` (`draggable`, `dropTargetForElements`, `monitorForElements`).
- **Zero JSX `style={{}}` Violations:** All styling uses semantic CSS classes and canonical tokens in `kanban/web/src/app/AppShell.css`, verified by `src/styles/__tests__/cssTokensAudit.test.ts`.

## Definition of Done to Forensic Proof Mapping

1. **Per-User Project Order Persistence and Unified API Sorting (`database/` + `kanban/`)**
   - Linear reversible Alembic migration `p6_36_user_project_order` scaffolded via `uv run kanban-ctl db new-migration` revising single head `p6_35_project_public_shares` (`database/migrations/versions/p6_36_user_project_order.py`, `.up.sql`, `.down.sql`).
   - Adds `project_order_json JSONB NOT NULL DEFAULT '[]'::jsonb` with `CHECK (jsonb_typeof(project_order_json) = 'array' AND jsonb_array_length(project_order_json) <= 500)` to `public.user_preferences` and matching ORM column on `UserPreference` (`database/models/principals.py`).
   - Added `PUT /api/v1/users/me/project-order` in `kanban/api/v1/user_settings.py`: accessible to any authenticated workspace user at standard `AAL1`, validates every key against `IDENTIFIER_PATTERN`, deduplicates preserving order, caps at `<= 500`, upserts `(caller.principal_id, caller.workspace_id)` under FORCE RLS, and returns normalized `{"project_keys": [...]}`.
   - Updated `kanban/services/projects.py` (`list_projects` and `autocomplete_projects`): applies caller's `user_preferences.project_order_json` rank via a single-query `user_project_order` CTE (`NULLS LAST` for unranked/new projects), falling back to `Project.identifier ASC` on `list_projects` (preserving backward-compatible identifier keyset cursor pagination via `(COALESCE(sort_rank, MAX_BIGINT), identifier)` tuple comparison) and `Project.name ASC, Project.identifier ASC, Project.id ASC` on `autocomplete_projects` in 1 SQL query.
   - Synchronized `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts`.
   - Verified in `docs/qa/KAN-623/unit-test-results.txt` (`test_p6_36_user_project_order_migration_lifecycle`, `test_p1_17_models.py`, `test_projects.py`, `test_user_project_order.py` covering User A vs User B RLS isolation, fallback ordering, newly created projects `NULLS LAST`, cursor pagination, and autocomplete filtering).

2. **Workspace Home Drag Handles, Keyboard/Touch Reorder, and Live Sidebar/Switcher Sync (`kanban/web/src/`)**
   - Added `kanban/web/src/app/workspaceProjectOrder.ts` and `kanban/web/src/app/WorkspaceProjectCard.tsx`, wired into `WorkspaceHomeInner` (`kanban/web/src/app/routes.tsx`), `Sidebar.tsx`, `AppShell.tsx`, and `AppShell.css`.
   - Accessible 6-dot SVG grip handle (`<button type="button" className="kb-project-card-drag-handle" data-testid="project-card-drag-handle-<KEY>">`) uses `--fg-muted` -> `--fg-primary`, `cursor: grab` / `:active { cursor: grabbing }`, `44x44px` hit target under `@media (max-width: 767px), (pointer: coarse)`, `position: relative; z-index: 2`, and stops click/pointer propagation so dragging or clicking the grip handle never triggers `.kb-project-card-stretched-link` navigation.
   - Wired `@atlaskit/pragmatic-drag-and-drop/element/adapter` (`draggable` with `dragHandle`, `dropTargetForElements`, `monitorForElements`) with `.kb-project-card--dragging`, `.kb-project-card--drop-before`, and `.kb-project-card--drop-after`.
   - Keyboard accessibility: `ArrowLeft`/`ArrowUp` (move earlier), `ArrowRight`/`ArrowDown` (move later), `Home` (move to #1), `End` (move to last), announcing via `announce(...)` (`RealtimeStatus.tsx`) and preserving focus on the moved handle.
   - Coarse-pointer / mobile accessibility: 1-tap `Move to top`, `Move earlier`, `Move later` buttons (44px min-height) visible under `@media (max-width: 767px), (pointer: coarse)`.
   - Optimistic cross-surface sync with error rollback: immediately updates Workspace Home grid, dispatches `kb:projects-reordered` (reordering `Sidebar.tsx` `PROJECTS` tree, ensuring newly promoted top project is expanded, updating `Shift+P` switcher and `AppShell` `qk.projects()` cache, and updating `+ New Work Item` primary project), persists via `PUT /api/v1/users/me/project-order`, invalidates `qk.projects()` + dispatches `kb:project-updated` on success, and rolls back all surfaces + announces error on failure.
   - Removed leftover `Custom Fields` link from `.kb-project-card-links` to match `KAN-601`.

3. **Screenshots Inventory (`docs/qa/KAN-623/screenshots/`)**
   - `01-desktop-light-before-reorder.png` (1440x900 light: Gate Lab #1, Kanban Platform #2, Platform Operations #3, grip handles visible, no Custom Fields link)
   - `02-desktop-light-active-drag-drop-indicator.png` (1440x900 light: active drag handle, dimmed dragging card, blue drop-before indicator on Gate Lab)
   - `03-desktop-light-after-reorder-reloaded.png` (1440x900 light: Kanban Platform #1 in both Workspace Home grid and left Sidebar PROJECTS tree surviving full reload without navigating)
   - `01-desktop-dark-before-reorder.png` (1440x900 dark: before reorder)
   - `02-desktop-dark-active-drag-drop-indicator.png` (1440x900 dark: active drag handle and drop-before indicator)
   - `03-desktop-dark-after-reorder-reloaded.png` (1440x900 dark: Kanban Platform #1 surviving reload across grid and Sidebar)
   - `04-mobile-390x844-before-reorder.png` (390x844 mobile/coarse-pointer: 44x44px drag handles and 1-tap Move to top/earlier/later buttons)
   - `05-mobile-390x844-after-reorder-reloaded.png` (390x844 mobile/coarse-pointer: Kanban Platform #1 after 1-tap Move to top surviving reload)

4. **Tests, Coverage, and Build Verification**
   - `docs/qa/KAN-623/unit-test-results.txt`: 10/10 database migration + ORM parity tests, 44/44 backend API/RLS tests (100% coverage on `database/models/principals.py` and 100% line/branch coverage on all KAN-623 additions in `kanban/services/projects.py` and `kanban/api/v1/user_settings.py`), 105/105 Vitest tests (100% stmts / 97.91% branches / 100% funcs / 100% lines on `WorkspaceProjectCard.tsx` and `workspaceProjectOrder.ts`), and zero-mock Playwright live capture assertions passed.
   - `docs/qa/KAN-623/build-check.txt`: `make check` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only` with 99 migrations and single head `p6_36_user_project_order`) and `pnpm --dir kanban/web typecheck && lint && build` all exited 0.
   - `docs/qa/KAN-623/changed-files-manifest.txt`: SHA-256 manifest verified with `sha256sum -c`.
