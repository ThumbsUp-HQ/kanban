# KAN-567 Verification Packet for reality-checker

## Scope Implemented
- Wired `EntityIconPicker` into `CreateWorkspaceModal` (`kanban/web/src/features/workspaces/CreateWorkspaceModal.tsx`, `CreateWorkspaceModal.css`) and `CreateProjectModal` (`kanban/web/src/features/projects/CreateProjectModal.tsx`, `CreateProjectModal.css`) at the top of each form, defaulting to `letters` with live monogram updates (`General` -> `GE`, `KAN` -> `KA`).
- Implemented single-step `letters` and `emoji` creation (`icon_type` and `icon_emoji` in `POST /api/v1/workspaces` and `POST /api/v1/projects`).
- Implemented atomic two-step `image` creation: `POST` with `icon_type: 'letters'`, storing the created entity in state, then `PUT /api/v1/workspaces/{id}/icon` or `PUT /api/v1/projects/{identifier}/icon` via `apiFetch` (`FormData` + CSRF token).
- Implemented partial-failure recovery (`413` / `415` / network failure on `PUT .../icon`): surfaces an accessible `role="alert"` banner with `Retry Icon Upload` and `Continue with Letters`, preventing duplicate `POST` calls on retry or submit.
- Wired `EntityIconPicker` (admin-gated) and read-only `EntityAvatar size="xl"` fallback (non-admin viewers) into the General tab / settings view of `WorkspaceSettingsPage.tsx` and `ProjectSettingsPage.tsx` (plus `ProjectSettingsPage.css`), supporting `PATCH` (`letters`/`emoji`), `PUT .../icon` (`FormData`), `DELETE .../icon` (reset from `image` to `letters`), React Query cache invalidation, and `kb:workspace-updated` / `kb:project-updated` events.
- Preserved `KAN-560` invariants: `useFocusTrap` initial focus on first text input (`#create-project-name` / `#kb-workspace-name`), `Primary Submit -> Cancel` button order, zero `<FieldHelpHint>` nested inside `<label>`, zero inline `style={{` attributes, and updated `form-tab-order.spec.ts` / unit Tab-order tests to include the single active roving `role="tab"` stop (`entity-icon-picker-tab-letters`).

## Forbidden-File Audit
- Untouched: `kanban/web/package.json`, `:root` in `kanban/web/src/styles/tokens.css`, `AppShell.tsx`, `Topbar.tsx`, `Breadcrumb.tsx`, `Sidebar.tsx`, `queryKeys.ts`.

## Verification Evidence
- Unit & Coverage (`docs/qa/KAN-567/unit-test-results.txt`): 137 / 137 tests passed (`CreateWorkspaceModal.test.tsx`, `CreateProjectModal.test.tsx`, `WorkspaceSettingsPage.test.tsx`, `ProjectSettingsPage.test.tsx`); `CreateWorkspaceModal.tsx` 100% Stmts / 95.29% Branch / 100% Funcs / 100% Lines; `CreateProjectModal.tsx` 100% Stmts / 95.14% Branch / 100% Funcs / 100% Lines; combined 100% Stmts / 95.21% Branch / 100% Funcs / 100% Lines.
- Static & Build Gate (`docs/qa/KAN-567/build-check.txt`): `scripts.check_no_dashes --all`, `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, and `pnpm --dir kanban/web build` all passed with 0 errors and 0 warnings.
- CSS Token Audit & Regression Tests: `tokens.test.ts`, `cssTokensAudit.test.ts` (11/11), and `hubsCoverageBooster.test.tsx`, `phase5CoverageBooster.test.tsx`, `Sidebar.test.tsx`, `routes.test.tsx` (170/170) all passed.
- Playwright Chromium E2E (`kanban/web/e2e/entity-icon-modals-settings.spec.ts` + `kanban/web/e2e/form-tab-order.spec.ts`): 3/3 passed; all 11 required screenshots captured in `docs/qa/KAN-567/screenshots/` and network/event assertions logged in `docs/qa/KAN-567/test-results.json`.
