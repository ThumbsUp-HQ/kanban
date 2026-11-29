# Message to Reality Checker - KAN-568

## Ticket
- `KAN-568`: `[KB-TOPBAR-HIERARCHY-AND-CONTRACTED-ICON] Unify Active Workspace Identity (Fix DW vs KA kanban), Add [icon] / Contracted Toggle, Fix Workspace Home Breadcrumb & Add Project Switcher`

## Implemented Changes
1. **Single Authoritative Workspace & Project Context**:
   - Added `qk.workspaces()` to `kanban/web/src/api/queryKeys.ts`.
   - Created `kanban/web/src/app/useActiveWorkspace.ts` resolving the owning workspace from the active `ProjectResponse` (`workspace_id`, `workspace_name`, `workspace_slug`, `workspace_icon_type`, `workspace_icon_emoji`, `workspace_icon_url`) when inside `/projects/:projectKey` or `/w/:workspaceSlug/p/:projectKey`, falling back to `workspaces.find((w) => w.is_current) ?? workspaces[0]` or `DEFAULT_WORKSPACE_FALLBACK` (`General`, slug `default`, emoji `👍`), and invalidating live on `kb:workspace-switched`, `kb:workspace-updated`, and `kb:project-updated`.
   - Updated `kanban/web/src/app/routes.tsx` (`ProjectRouteContainer`) and `kanban/web/src/app/AppShell.tsx` to remove hardcoded `'kanban'` workspace overrides, support `/w/:workspaceSlug/p/:projectKey`, and fix `computeCurrentSection(pathname, fallback)` for `/`, `/w/:slug`, `/drafts`, `/your-work`, `/stickies`, `/workspaces/settings`, `/workspaces/settings/ai`, `/workspaces/settings/agents`, `/settings/profile`, and `/settings/mcp`.
2. **Contracted `[icon] /` Expand Trigger & Clickable Workspace Link**:
   - Removed the standalone desktop `.kb-topbar-expand-btn` (`<PanelLeftOpen />`) from `kanban/web/src/app/Topbar.tsx` and `kanban/web/src/app/Topbar.css` while preserving `.kb-topbar-hamburger` (`<= 1279px`) and all required coarse-pointer/mobile rules.
   - Updated `kanban/web/src/app/Breadcrumb.tsx` and `kanban/web/src/app/Breadcrumb.css` to render `[workspace-icon] /` (`data-testid="topbar-expand-sidebar-btn"`, `aria-expanded="false"`, `aria-label="Expand navigation sidebar"`) when contracted, and `<Link to="/">` (`data-testid="breadcrumb-workspace-link"`) wrapping `<EntityAvatar />` + workspace name when expanded.
   - Replaced default `'⚡'` project icon with `<EntityAvatar size="sm" />`.
3. **Topbar Project Switcher Split Control & Dropdown**:
   - Rendered the project breadcrumb segment as an accessible split control: sibling `<Link to="/projects/:key/issues?layout=board">` (`data-testid="breadcrumb-project-link"`) + sibling `<button data-testid="topbar-project-switcher-btn" aria-haspopup="menu" aria-expanded={open} aria-label="Switch project">`.
   - Implemented keyboard-navigable menu (`role="menu"`, `ArrowDown`, `ArrowUp`, `Home`, `End`, `Escape`, outside-click dismiss via `useOutsideClickDismiss`) listing all workspace projects with `<EntityAvatar size="sm" />`, active checkmark, and `+ Create Project` when admin capability or `onCreateProject` is present.

## Verification Artifacts
- Unit & coverage report (`>=95%`): `docs/qa/KAN-568/unit-test-results.txt`
- Static & production build output: `docs/qa/KAN-568/build-check.txt`
- Playwright Chromium DOM/viewport assertions: `docs/qa/KAN-568/test-results.json`
- 11 light/dark/contracted/switcher/tablet/mobile screenshots: `docs/qa/KAN-568/screenshots/`
- API specialist gate: `docs/qa/KAN-568/api-specialist-review.md`
- 3-dot git diff and changed files manifest: `docs/qa/KAN-568/git-diff.patch`, `docs/qa/KAN-568/changed-files-manifest.txt`
