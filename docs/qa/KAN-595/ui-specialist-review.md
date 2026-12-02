# UI Specialist Review: KAN-595

- **Ticket:** KAN-595 (`[KB-WORKSPACE-ADMIN-PROJECT-SETTINGS-RBAC] Fix Sidebar ?? Short-Circuit & Backend/RLS Gaps Blocking WORKSPACE_ADMIN from Project Settings, Workflows & Custom Fields`)
- **Commit Reviewed:** `df2eea2f` (feature commit `830dd450`)
- **Reviewer:** UI Designer Agent
- **Verdict:** **APPROVED**

---

## 1. RBAC & Boolean Short-Circuit Verification

1. **`kanban/web/src/app/Sidebar.tsx` (`#L633-L637`, `#L1544-L1609`):**
   - Replaces boolean `??` short-circuits with `||`, unlocking `Workflows`, `Custom Fields`, and `Project Settings` for `PROJECT_ADMIN`, `WORKSPACE_ADMIN`, and `SERVER_ADMIN`, while hiding links when an explicit ACL `DENY` sets `proj.is_project_admin === false`.
2. **`kanban/web/src/app/Topbar.tsx` (`#L265-L275`, `#L552-L624`):**
   - Evaluates `isWorkspaceAdmin` via strict boolean `||` (`user.is_workspace_admin || user.is_server_admin || workspace_capabilities.includes('ADMIN')`), keeping server-only studios gated behind `isServerAdmin`.
3. **`kanban/web/src/app/AppShell.tsx` (`#L289-L306`, `#L526-L533`):**
   - Resolves `effectiveProjectCaps` and `projectIsAdmin` from `ProjectRouteContext` and propagates them cleanly into `Sidebar` and `Topbar`.
4. **`kanban/web/src/app/routes.tsx` (`#L357-L359`, `#L491-L511`, `#L2002-L2005`, `#L2067-L2073`):**
   - Replaces boolean `??` short-circuits with `||` and renders direct `Settings` (`/projects/${proj.identifier}/settings`) alongside `Custom Fields` on Workspace Home project cards for project, workspace, and server admins (while respecting `proj.is_project_admin === false`).
5. **`kanban/web/src/features/settings/ProjectSettingsPage.tsx` (`#L693-L696`, `#L1600-L1652`):**
   - Replaces boolean `??` short-circuits with `||` on `canMutateProject` and `isProjectAdmin`, preserving the uniform `Not found or no access` restriction view for non-admin members.

---

## 2. Visual & Responsive Screenshot QA (5 Playwright Screenshots)

1. **`docs/qa/KAN-595/screenshots/workspace-admin-home-and-sidebar-light.png`** (`1440x900` Light): Workspace Home card for `Kanban Core [KAN]` renders `Work Items ->`, `Board`, `Stickies`, `Docs`, `Settings`, and `Custom Fields` with clean spacing alongside expanded Sidebar navigation.
2. **`docs/qa/KAN-595/screenshots/workspace-admin-project-settings-dark.png`** (`1440x900` Dark): Pure `WORKSPACE_ADMIN` sees `Workflows`, `Custom Fields`, and active `Project Settings` in Sidebar with unlocked General settings form in Dark mode.
3. **`docs/qa/KAN-595/screenshots/workspace-admin-workflows-and-custom-fields.png`** (`1440x900` Light): Pure `WORKSPACE_ADMIN` accesses Custom Fields Studio with unlocked `+ New Field` and starter presets.
4. **`docs/qa/KAN-595/screenshots/workspace-admin-mobile-390x844.png`** (`390x844` Mobile Light): Responsive `390px` viewport fits mobile Topbar and Project Settings controls cleanly without horizontal overflow.
5. **`docs/qa/KAN-595/screenshots/member-negative-restricted-light.png`** (`1440x900` Light): Plain `MEMBER` omits admin links in Sidebar and renders `Not found or no access` on direct navigation to `/projects/KAN/settings`.

---

## 3. Final Verdict

**APPROVED** - All UI RBAC gating fixes (`??` replaced with `||`), Workspace Home project card links, Desktop Light/Dark and Mobile `390x844` visual polish, and `MEMBER` negative restriction views meet design, accessibility, and security standards for **KAN-595** at commit `df2eea2f`.
