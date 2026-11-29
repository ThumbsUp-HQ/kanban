# Message to Reality Checker - KAN-573

## Ticket
- `KAN-573`: `[KB-SHELL-CLEANUP-AND-TOPBAR-NEW-ISSUE] Remove Sidebar Gear & Idle "Select a project", Replace "/ Work Items {buttons}" with "/ {buttons}" & Move "+ New Issue" to Topbar`

## Implemented Changes
1. **Left Sidebar Cleanup (`kanban/web/src/app/Sidebar.tsx`, `kanban/web/src/app/Sidebar.css`)**:
   - Removed `sidebar-workspace-settings-gear` from `.kb-sidebar-workspace-bar` so the 52px workspace header cleanly renders `[Workspace Avatar collapse button] + Workspace Name + [Workspace Switcher]`.
   - Fixed the admin gate boolean logic (`isWorkspaceOrServerAdmin = user?.is_workspace_admin === true || user?.is_server_admin === true || Boolean(user?.workspace_capabilities?.includes('ADMIN'))`), preserved `Workspace Settings` at the bottom of `.kb-workspace-dropdown`, and added `Workspace Settings` (`data-testid="sidebar-workspace-settings-link"`, `/workspaces/settings`) at the bottom of the `WORKSPACE` nav list right after `Access`.
   - Omitted `.kb-sidebar-project-bar` (and `"Select a project"`) completely from the DOM whenever `!activeProject` (e.g. `/`, `/workspaces/settings`, `/drafts`, `/your-work`, `/stickies`), while keeping the 52px pinned project header active when a project is selected.
   - Removed `.kb-sidebar-action-bar` (`sidebar-new-item-btn`, `+ New work item`) from the Sidebar and cleaned up unused CSS rules in `Sidebar.css`.

2. **Topbar `/ {LayoutSwitcher}` & `+ New Issue` (`Breadcrumb.tsx`, `Topbar.tsx`, `Topbar.css`, `AppShell.tsx`)**:
   - Added `hideCurrentSection?: boolean` to `BreadcrumbProps` (`Breadcrumb.tsx`) and passed `hideCurrentSection={Boolean(isIssuesRoute && projectKey)}` from `Topbar.tsx`.
   - On project issues routes (`/projects/:key/issues`), both desktop (`.kb-breadcrumb-desktop`) and mobile (`.kb-breadcrumb-mobile`) omit `"Work Items"` (`breadcrumb-current-section`) while keeping the trailing `/` separator on desktop right before `.kb-topbar-views`. Non-issues routes and standalone `<Breadcrumb />` uses preserve the existing `/ {currentSection}` behavior.
   - Added `+ New Issue` (`data-testid="topbar-new-issue-btn"`) to `Topbar.tsx` immediately after `.kb-topbar-views` (on issues routes) or `.kb-topbar-left` (on non-issues routes), right before `.kb-topbar-spacer`.
   - Enforced capability gating (`VIEWER`, `WORKSPACE_GUEST`, read-only `workspace_capabilities`, and `canCreateIssue` passed from `AppShell` when project-level capabilities restrict to `['VIEW']`).
   - Clicking `+ New Issue` dispatches `kb:create-issue` and navigates safely via React Router to `/projects/<targetKey>/issues?create=1` when outside the target project's issues route (enabling `projectsQuery` in `AppShell.tsx` across all authenticated routes so Workspace Home `/` and `/workspaces/settings` resolve the first valid project key).
   - Styled `.kb-topbar-new-issue-btn` with verified design tokens (`theme.css`, `spacing.css`), collapsing to a 44x44px circular `+` button on mobile (`<= 767px` / `<= 640px` / coarse pointer) with zero horizontal overflow at `390x844`.

## Verification Artifacts
- Unit & Coverage Results (`30 files / 441 tests passed`; `98.47%` Stmts, `95.14%` Branch, `98.87%` Funcs, `99.46%` Lines across `AppShell.tsx`, `Breadcrumb.tsx`, `Sidebar.tsx`, `Topbar.tsx`): `docs/qa/KAN-573/unit-test-results.txt`
- Static & Production Build Log (`check_no_dashes --all`, `typecheck`, `lint`, `build`): `docs/qa/KAN-573/build-check.txt`
- Playwright E2E Assertions & Metrics (`14/14` passed across `e2e/shell-cleanup-topbar-new-issue.spec.ts`, `e2e/workspace-project-nav-shell.spec.ts`, `e2e/topbar-rearrange-search-shield-docs.spec.ts`, `e2e/topbar-hierarchy-contracted.spec.ts`, `e2e/app/shell.spec.ts`, `e2e/qa/kan-564-epic-walkthrough.spec.ts`): `docs/qa/KAN-573/test-results.json`
- 9 Desktop/Collapsed/Dark/Modal/Tablet/Mobile Screenshots: `docs/qa/KAN-573/screenshots/`
- API Specialist Gate: `docs/qa/KAN-573/api-specialist-review.md`
- 3-dot Git Diff & Manifest: `docs/qa/KAN-573/git-diff.patch`, `docs/qa/KAN-573/changed-files-manifest.txt`
