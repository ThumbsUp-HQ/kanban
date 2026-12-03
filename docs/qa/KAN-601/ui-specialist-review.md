# UI / UX Architecture Specialist Review - KAN-601

- **Ticket:** `KAN-601` (`[KB-NAVIGATION-AND-SETTINGS-IA-OVERHAUL] Declutter Sidebar & Admin Footer, Fix Workspace Settings Tab Shift & Overhaul Project Settings into In-Place 3-Group IA`)
- **Commit Audited:** `024063acff80f6ee66854e20ff7a63cee19a43f7`
- **Specialist Persona:** `ArchitectUX` (`ux-architect`)
- **Artifacts & Implementation Files Inspected:**
  - QA Packet: `docs/qa/KAN-601/git-diff.patch`, `docs/qa/KAN-601/unit-test-results.txt` (35/35 Pytest passed at 97% coverage, `workflow_hooks.py` 100%; 37/37 Vitest files / 808 tests passed at 99.14% Stmts, 96.26% Branch, 99.71% Lines, with every modified TSX file `>= 95.12%` branch coverage), `docs/qa/KAN-601/build-check.txt` (`ruff`, `mypy --strict`, `lint-imports`, `tsc -b --noEmit`, `eslint --max-warnings 0`, `vite build`, and `check_no_dashes` all exit `0`), `docs/qa/KAN-601/playwright-zero-jump.txt`
  - All 20 Playwright Screenshots (`docs/qa/KAN-601/screenshots/01-sidebar-admin-desktop-light.png` through `20-project-settings-advanced-custom-fields-desktop-dark.png`)
  - Frontend & API Source: `Sidebar.tsx`, `Sidebar.css`, `AppShell.css`, `WorkspaceSettingsPage.tsx`, `WorkspaceSettingsPage.css`, `RbacPolicyBuilder.css`, `ProjectSettingsPage.tsx`, `ProjectSettingsPage.css`, `WorkflowStudioPage.tsx`, `workflows.css`, `CustomFieldDefinitionEditor.tsx`, `custom-fields.css`, `Callout.css`, `McpAccessStudio.tsx`, `McpAccessStudio.css`, `ThemeProvider.tsx`, `styles/theme.css`, `routes.tsx`, `kanban/api/v1/workflow_hooks.py`

---

## 1. Information Architecture & Navigation Clarity

### 1.1 Decluttered Left Sidebar & Admin-Only Pinned Footer (`01`, `02`, `03`, `14`, `15`, `Sidebar.tsx`, `Sidebar.css`)
- **Project Sub-Tree Consolidation:** Standalone `Workflows` and `Custom Fields` links are removed from expanded project trees across both desktop (`01`, `02`, `03`) and `390x844` open mobile overlay drawers (`14-sidebar-mobile-drawer-admin.png`, `15-sidebar-mobile-drawer-member-no-footer.png`); only `Project Settings` remains beneath project views (`Work Items`, `Cycles`, `Docs`, `Analytics`).
- **Workspace Section & Footer Cleanup:** The standalone `Access` (`🛡️`) modal trigger and mid-tree `Workspace Settings` link are removed from the `Workspace` navigation list (`Home`, `Drafts`, `Your work`, `Stickies`, `Wiki`), and redundant `Docs` and `v{systemVersion}` items are removed from `.kb-sidebar-footer` (living cleanly in the topbar help control and `/about`).
- **Strict Role Gate & Zero Empty Container:** `canUserManageWorkspaceSettings` renders `.kb-sidebar-footer` (`QA Workspace Settings` -> `/settings/workspace`, plus the workspace switcher dropdown shortcut) strictly for `WORKSPACE_ADMIN` / `SERVER_ADMIN` (`01`, `02`, `14`) and returns `null` for non-admin members (`03`, `15`), leaving zero empty footer `div` or orphan border.

### 1.2 Workspace Settings `Access` Tab & Proven `0px` Vertical Tab Shift (`04`, `05`, `06`, `16`, `playwright-zero-jump.txt`, `WorkspaceSettingsPage.tsx`, `AppShell.css`)
- **Workspace `Access` Tab (`04`):** `WorkspaceSettingsPage.tsx` adds a dedicated `Access` tab (`tab-ws-access`) displaying the zero-trust policy callout, 3 structured summary cards (`Default Project Visibility`, `Registered Principals`, `Session & Network Boundary`), and direct action links (`Manage Workspace Members`, `Manage Groups`, `Configure Role Permissions`, `Workspace MCP Keys`).
- **Mathematically Proven Zero Tab-Switch Jump (`playwright-zero-jump.txt`, `04`, `05`, `06`, `16`):**
  1. `window.history.replaceState(null, '', nextUrl)` replaces direct `window.location.hash = ...` mutations so switching tabs updates deep-link hashes without browser anchor-scroll jumps.
  2. `AppShell.css` enforces `scrollbar-gutter: stable` on `.kb-main-canvas`, and `.kb-settings-panel` zeroes out nested top margins/padding on embedded studios (`.rbac-builder-container`, `.kb-ai-studio`, `.kb-agent-studio`, `.workflow-studio`, `.kb-mcp-studio-container`).
  3. `playwright-zero-jump.txt` verifies `headerTop = 100px (delta = 0px)` and `tabsTop = 221.09375px (delta = 0px)` across `General & Policy` (`16`) -> `Access` (`04`) -> `Roles & Permissions` (`05`, `06`) -> `Workspace Members`.

### 1.3 Project Settings 3-Group In-Place IA, Balanced `General` Form & Embedded Studios (`07`..`13`, `17`..`20`, `ProjectSettingsPage.tsx`, `routes.tsx`, `workflow_hooks.py`)
- **Balanced `General` Tab (`07`, `12`, `13`):** `.kb-settings-form` expands from `640px` to `max-width: 960px` (`width: 100%`) with `.kb-settings-card` containers and a 2-column `.kb-general-identity-grid` (`minmax(220px, 280px) minmax(0, 1fr)` on desktop/tablet, `1fr` on mobile `<= 767px`), giving `EntityIconPicker`, `Project Name`, `Description (Markdown)`, `Enable Modules`, and `Advanced Project Options` balanced proportions and breathing room.
- **Relocated Agent Onboarding Prompt (`07`, `11`):** `AgentOnboardingPromptCard` is removed from `General` and placed at the top of `Advanced -> AI & Agents` (`11-project-settings-advanced-ai-agents-desktop-light.png`).
- **2-Tier `Standard | Security | Advanced` IA & Embedded Studios (`07`..`11`, `17`..`20`):**
  - `Standard`: `General` (`07`), `States & WIP`, `Priorities`, `Labels`
  - `Security`: `Members & Access`, `Roles & Permissions` (`08`), `MCP Keys` (`<McpAccessStudio embedded />`, `17`, `18`)
  - `Advanced`: `Workflow Automation` (`<WorkflowStudioPage embedded />`, `09`, `10`), `Custom Fields` (`<CustomFieldDefinitionEditor embedded />`, `19`, `20`), `AI & Agents` (`11`), `Trash & Retention`, `Danger Zone`
  - Embedded modes suppress duplicate `<h1>` titles and `Back to Project Settings` links while retaining contextual `<StudioDocLink />` controls.
  - Legacy `/w/:workspaceSlug/p/:projectKey/settings/{workflows,custom-fields,mcp}` routes redirect cleanly via `<Navigate replace>` to `?tab={workflows|custom-fields|mcp}` in `routes.tsx`.
  - `GET /api/v1/projects/{project_ref}/approved-wasm-modules` runs at `AAL1` (`allow_seed=False` in `workflow_hooks.py`), allowing `Advanced -> Workflow Automation` and `Custom Fields` to load cleanly without premature `AAL2` step-up prompts (`09`, `10`, `19`, `20`).

---

## 2. Design Tokens, Theme Contrast (WCAG 2.2 AA), Accessibility & Responsive Ergonomics

### 2.1 Settled Tab Specificity & Keyboard Roving Tablist (`04`..`11`, `16`..`20`, `ProjectSettingsPage.css`)
- **Hover & Active Specificity:** `.kb-settings-tab:not(.kb-settings-tab-active):hover` and `.kb-settings-group-btn:not(.kb-settings-group-btn-active):hover` (`ProjectSettingsPage.css:111, 178`) paired with `.kb-settings-tab.kb-settings-tab-active` (`line 182`) and `transition: color 0.12s ease` guarantee that only the selected sub-tab displays the active brand-blue text and `2px` underline (`#2563eb` Light / `#60a5fa` Dark), with zero hover color inversion or transition ghosting across all 20 screenshots.
- **ARIA & Keyboard Navigation:** Both `.kb-settings-group-bar` (`aria-label="Project Settings Categories"`) and `.kb-settings-tabs` (`aria-label="Project Settings Tabs"`) implement WAI-ARIA `role="tablist"` / `role="tab"` with `aria-selected`, roving `tabIndex={isActive ? 0 : -1}`, and `handleRovingTablistKeyDown` (`ArrowLeft`, `ArrowRight`, `Home`, `End`).

### 2.2 Light, Dark & System-Dark (`prefers-color-scheme: dark`) Contrast Parity (`02`, `06`, `10`, `18`, `20`)
- **Dual-Mechanism Dark Theme Coverage:** Every dark-theme override across `ProjectSettingsPage.css`, `WorkspaceSettingsPage.css`, `Sidebar.css`, `workflows.css`, and `custom-fields.css` defines both `[data-theme="dark"]` and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) ... }`, matching `ThemeProvider.tsx` when `theme === 'system'`.
- **Verified Dark-Mode Contrast Ratios (`>= 4.5:1` WCAG 2.2 AA):**
  - Active sub-tabs (`Roles & Permissions` in `06`, `Workflow Automation` in `10`, `MCP Keys` in `18`, `Custom Fields` in `20`): `#60a5fa` on `#0d0f13` (`~8.2:1` contrast).
  - Active category pills (`Security` in `18`, `Advanced` in `10` & `20`): `#f8fafc` on `#151820` (`~15.8:1` contrast).
  - Secondary workflow action & timeout preset buttons (`Sync Default Hooks`, `60s`, `3m`, `5m`, `10m`, `Inherit` in `10`): `#f9fafb` on `#1f232b` with `#4b5563` border (`~14.2:1` contrast).
  - Callout links in embedded studios (`/llms.txt` in `18`, `[Guide] How to Use Custom Fields ->` and `Promote to Multi-Container ->` via `.custom-field-callout-link` `#93c5fd` in `20`, `custom-fields.css:1631-1639`): `~6.8:1` to `8.8:1` contrast against `#1a2740`.
  - Active sidebar & footer navigation pills (`QA Workspace Settings` in `06`, `Project Settings` in `10`, `18`, `20`): `#f9fafb` on `#262b35` (`~12.6:1` contrast).
- **Zero Inline Styles:** Confirmed zero `style={{...}}` props introduced across all modified TSX components (strict `Content-Security-Policy` compliance).

### 2.3 Desktop (`1440x900`), Tablet (`768x1024`) & Mobile (`390x844`) Breakpoint Geometry (`01`..`20`)
- **Tablet (`768x1024`, `12-project-settings-tablet.png`):** Sidebar collapses cleanly behind the topbar hamburger trigger (`<= 1279px`), while `.kb-general-identity-grid` preserves a clean 2-column card layout with generous margins and zero horizontal overflow.
- **Mobile (`390x844`, `13`, `14`, `15`):**
  - Open overlay drawers (`14`, `15`) enforce `min-height: 44px` touch targets across all project, workspace, and admin-only footer navigation controls over a modal scrim.
  - `.kb-settings-container` (`13`) uses compact mobile padding (`12px 4px` inside `.kb-main-canvas`'s `12px` gutter), `.kb-settings-group-bar` renders `Standard | Security | Advanced` on a single balanced 3-column row (`min-height: 44px`), `.kb-settings-tabs` scrolls horizontally (`min-height: 44px`), inputs enforce `font-size: 16px; min-height: 44px`, and the sticky `Save Settings` action button (`min-height: 44px`) anchors cleanly at the bottom of the viewport with zero horizontal overflow.

---

## 3. Conclusion

All navigation decluttering, role-aware sidebar footer visibility, zero-jump Workspace Settings tab transitions (`0px` delta), 3-Group in-place Project Settings IA, embedded `MCP Keys` / `Workflow Automation` / `Custom Fields` studios, WCAG 2.2 AA Light/Dark/System-Dark contrast, and Desktop/Tablet/Mobile responsive ergonomics are verified and visually proven across all 20 Playwright screenshots (`01`..`20`) at commit `024063acff80f6ee66854e20ff7a63cee19a43f7`.

Verdict: APPROVED
