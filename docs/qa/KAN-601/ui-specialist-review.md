# UI / UX Architecture Specialist Review - KAN-601

- **Ticket:** `KAN-601` (`[KB-NAVIGATION-AND-SETTINGS-IA-OVERHAUL] Declutter Sidebar & Admin Footer, Fix Workspace Settings Tab Shift & Overhaul Project Settings into In-Place 3-Group IA`)
- **Commit Audited:** `d0d2b5c7f99ece15564eb940c3da63de2fee5f74`
- **Specialist Persona:** `ArchitectUX` (`ux-architect`)
- **Artifacts & Implementation Files Inspected:**
  - QA Packet: `docs/qa/KAN-601/git-diff.patch`, `docs/qa/KAN-601/unit-test-results.txt` (35/35 Pytest passed at 97% coverage; 37/37 Vitest files / 807 tests passed at 99.01% Stmts, 95.26% Branch, 99.65% Lines), `docs/qa/KAN-601/build-check.txt` (`ruff`, `mypy --strict`, `lint-imports`, `tsc -b --noEmit`, `eslint --max-warnings 0`, `vite build`, and `check_no_dashes` all exit `0`)
  - All 13 Refreshed Playwright Screenshots (`docs/qa/KAN-601/screenshots/01-sidebar-admin-desktop-light.png` through `13-project-settings-mobile.png`)
  - Frontend & API Source: `Sidebar.tsx`, `Sidebar.css`, `AppShell.css`, `WorkspaceSettingsPage.tsx`, `WorkspaceSettingsPage.css`, `RbacPolicyBuilder.css`, `ProjectSettingsPage.tsx`, `ProjectSettingsPage.css`, `WorkflowStudioPage.tsx`, `workflows.css`, `CustomFieldDefinitionEditor.tsx`, `custom-fields.css`, `McpAccessStudio.tsx`, `McpAccessStudio.css`, `ThemeProvider.tsx`, `styles/theme.css`, `routes.tsx`, `kanban/api/v1/workflow_hooks.py`

---

## 1. Information Architecture & Navigation Clarity

### 1.1 Decluttered Left Sidebar & Admin-Only Pinned Footer (`01`, `02`, `03`, `Sidebar.tsx`, `Sidebar.css`)
- **Project Sub-Tree Consolidation:** Standalone `Workflows` and `Custom Fields` links are removed from expanded project trees in `Sidebar.tsx`; only `Project Settings` remains beneath project views (`Work Items`, `Cycles`, `Docs`, `Analytics`), eliminating duplicate entry points now consolidated inside `Project Settings -> Advanced`.
- **Workspace Section & Footer Cleanup:** The standalone `Access` (`🛡️`) modal trigger and mid-tree `Workspace Settings` link are removed from the `Workspace` navigation list (`Home`, `Drafts`, `Your work`, `Stickies`, `Wiki`), and redundant `Docs` and `v{systemVersion}` items are removed from `.kb-sidebar-footer` (living cleanly in the topbar help control and `/about`).
- **Role-Aware Footer Visibility:** `canUserManageWorkspaceSettings` renders `.kb-sidebar-footer` (`QA Workspace Settings` -> `/settings/workspace`, plus the workspace switcher dropdown shortcut) strictly for `WORKSPACE_ADMIN` / `SERVER_ADMIN` (`01-sidebar-admin-desktop-light.png`, `02-sidebar-admin-desktop-dark.png`) and returns `null` for non-admin members (`03-sidebar-member-no-footer-desktop-light.png`), leaving zero empty container `div` or stray top border.

### 1.2 Workspace Settings `Access` Tab & Zero Vertical Shift (`04`, `05`, `06`, `WorkspaceSettingsPage.tsx`, `WorkspaceSettingsPage.css`, `AppShell.css`)
- **Workspace `Access` Tab (`04`):** `WorkspaceSettingsPage.tsx` adds a dedicated `Access` tab (`tab-ws-access`) displaying the zero-trust policy callout, 3 structured summary cards (`Default Project Visibility`, `Registered Principals`, `Session & Network Boundary`), and direct action links (`Manage Workspace Members`, `Manage Groups`, `Configure Role Permissions`, `Workspace MCP Keys`).
- **Zero Tab-Switch Layout Jump (`04` vs `05`):**
  1. `window.history.replaceState(null, '', nextUrl)` replaces direct `window.location.hash = ...` assignments so switching tabs updates URL hashes (`#access`, `#roles`, etc.) without triggering browser anchor-scroll jumps.
  2. `AppShell.css` enforces `scrollbar-gutter: stable` on `.kb-main-canvas`, and `.kb-settings-panel` zeroes out nested top margins/padding on embedded studios (`.rbac-builder-container`, `.kb-ai-studio`, `.kb-agent-studio`, `.workflow-studio`, `.kb-mcp-studio-container`), keeping the `Workspace Settings` header and `.kb-settings-tabs` bar at identical vertical coordinates (`0px` shift) across `04`, `05`, and `06`.

### 1.3 Project Settings 3-Group In-Place IA & Balanced `General` Form (`07`..`13`, `ProjectSettingsPage.tsx`, `routes.tsx`, `workflow_hooks.py`)
- **Balanced `General` Tab (`07`, `12`):** `.kb-settings-form` expands from `640px` to `max-width: 960px` (`width: 100%`) with `.kb-settings-card` containers and a 2-column `.kb-general-identity-grid` (`minmax(220px, 280px) minmax(0, 1fr)` on desktop/tablet, `1fr` on mobile `<= 767px`), giving `EntityIconPicker`, `Project Name`, `Description (Markdown)`, `Enable Modules`, and `Advanced Project Options` balanced proportions and breathing room.
- **Relocated Agent Onboarding Prompt (`07`, `11`):** `AgentOnboardingPromptCard` is removed from `General` and placed at the top of `Advanced -> AI & Agents` (`11-project-settings-advanced-ai-agents-desktop-light.png`).
- **2-Tier `Standard | Security | Advanced` IA & Embedded Studios (`07`..`11`):**
  - `Standard`: `General`, `States & WIP`, `Priorities`, `Labels`
  - `Security`: `Members & Access`, `Roles & Permissions` (`08`), `MCP Keys` (`<McpAccessStudio embedded />`)
  - `Advanced`: `Workflow Automation` (`<WorkflowStudioPage embedded />`, `09`, `10`), `Custom Fields` (`<CustomFieldDefinitionEditor embedded />`), `AI & Agents` (`11`), `Trash & Retention`, `Danger Zone`
  - Embedded modes suppress duplicate `<h1>` titles and `Back to Project Settings` links while retaining contextual `<StudioDocLink />` buttons.
  - Legacy `/w/:workspaceSlug/p/:projectKey/settings/{workflows,custom-fields,mcp}` routes redirect cleanly via `<Navigate replace>` to `?tab={workflows|custom-fields|mcp}` in `routes.tsx`.
  - `GET /api/v1/projects/{project_ref}/approved-wasm-modules` runs at `AAL1` (`allow_seed=False` in `workflow_hooks.py`), allowing `Advanced -> Workflow Automation` and `Custom Fields` to load cleanly without premature `AAL2` step-up prompts (`09`, `10`).

---

## 2. Design Tokens, Theme Contrast (WCAG 2.2 AA), Accessibility & Responsive Ergonomics

### 2.1 Settled Tab Specificity & Keyboard Roving Tablist (`04`, `05`, `06`, `08`, `11`, `ProjectSettingsPage.css`)
- **Hover & Active Specificity:** `.kb-settings-tab:not(.kb-settings-tab-active):hover` and `.kb-settings-group-btn:not(.kb-settings-group-btn-active):hover` (`ProjectSettingsPage.css:111, 178`) paired with `.kb-settings-tab.kb-settings-tab-active` (`line 182`) and `transition: color 0.12s ease` guarantee that only the selected sub-tab displays the active brand-blue text and `2px` underline (`#2563eb` Light / `#60a5fa` Dark), with zero hover color inversion or transition ghosting across `04`, `05`, `06`, `08`, `09`, `10`, and `11`.
- **ARIA & Keyboard Navigation:** Both `.kb-settings-group-bar` (`aria-label="Project Settings Categories"`) and `.kb-settings-tabs` (`aria-label="Project Settings Tabs"`) implement WAI-ARIA `role="tablist"` / `role="tab"` with `aria-selected`, roving `tabIndex={isActive ? 0 : -1}`, and `handleRovingTablistKeyDown` (`ArrowLeft`, `ArrowRight`, `Home`, `End`).

### 2.2 Light, Dark & System-Dark (`prefers-color-scheme: dark`) Contrast Parity (`02`, `06`, `10`)
- **Dual-Mechanism Dark Theme Coverage:** Every dark-theme override across `ProjectSettingsPage.css`, `WorkspaceSettingsPage.css`, `Sidebar.css`, `workflows.css`, and `custom-fields.css` defines both `[data-theme="dark"]` and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) ... }`, matching `ThemeProvider.tsx` when `theme === 'system'`.
- **Verified Dark-Mode Contrast Ratios (`>= 4.5:1` WCAG 2.2 AA):**
  - Active sub-tabs (`Roles & Permissions` in `06`, `Workflow Automation` in `10`): `#60a5fa` on `#0d0f13` (`~8.2:1` contrast).
  - Active category pill (`Advanced` in `10`): `#f8fafc` on `#151820` (`~15.8:1` contrast).
  - Secondary workflow action & timeout preset buttons (`Sync Default Hooks`, `60s`, `3m`, `5m`, `10m`, `Inherit` in `10`): `#f9fafb` on `#1f232b` with `#4b5563` border (`~14.2:1` contrast).
  - Active sidebar & footer navigation pills (`QA Workspace Settings` in `06`, `Project Settings` in `10`): `#f9fafb` on `#262b35` (`~12.6:1` contrast).
- **Zero Inline Styles:** Confirmed zero `style={{...}}` props introduced across all modified TSX components (strict `Content-Security-Policy` compliance).

### 2.3 Desktop (`1440x900`), Tablet (`768x1024`) & Mobile (`390x844`) Breakpoint Geometry (`01`..`13`)
- **Tablet (`768x1024`, `12-project-settings-tablet.png`):** Sidebar collapses cleanly behind the topbar hamburger trigger (`<= 1279px`), while `.kb-general-identity-grid` preserves a clean 2-column card layout with generous margins and zero horizontal overflow.
- **Mobile (`390x844`, `13-project-settings-mobile.png`):**
  - `.kb-settings-container` uses compact mobile padding (`12px 4px` inside `.kb-main-canvas`'s `12px` gutter), reclaiming horizontal width for form cards.
  - `.kb-settings-group-bar` renders `Standard | Security | Advanced` on a **single balanced 3-column row** (`grid-template-columns: repeat(3, minmax(0, 1fr))`) with `min-height: 44px` touch targets.
  - `.kb-settings-tabs` scrolls horizontally (`flex-wrap: nowrap; overflow-x: auto; min-height: 44px`), `.kb-general-identity-grid` stacks cleanly into `1fr`, inputs enforce `font-size: 16px; min-height: 44px` (preventing mobile browser auto-zoom), and the sticky `Save Settings` action button (`min-height: 44px`) anchors cleanly at the bottom of the viewport with zero horizontal overflow.

---

## 3. Conclusion

All 3 blockers identified in the initial pass (sub-tab hover/transition specificity, `data-theme="dark"` + `prefers-color-scheme: dark` contrast parity, and `390x844` mobile single-row category bar & padding geometry) are cleanly resolved and visually proven across all 13 Playwright screenshots.

Verdict: APPROVED
