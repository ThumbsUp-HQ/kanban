# QA Verification Packet: KAN-860 (`[KB-PROJECT-SETTINGS-IN-APP-HELP]`)

## 1. Exact Non-QA Source & Test Files (`repo_read_file(path, start_line, end_line)`)

Note: `thumbs-up-kanban.wiki/` is `.gitignore`d in the main repository (`.gitignore` line 39); its 1:1 synchronized git-tracked mirror in this repository is `kanban/web/src/features/docs-center/wikiManifest.ts`, verified by `scripts/check_docs_taxonomy.py`.

| File Path | Line Range(s) | What Changed (KAN-860) |
| :--- | :--- | :--- |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `2060-2072` | Page header `StudioDocLink` updated to `/docs/enterprise-whitespace-and-kanban-board#project-settings-studio-3-groups-14-tabs-and-governance` |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `2148-2410` | `General` tab: `proj-general-overview-help` (`tabbable={true}`), `proj-icon-help`, `proj-default-modules-help`, `forControlId` on all 6 existing inputs, `#project-general-settings-and-icons` anchor on `proj-skip-seq-help` |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `2485-2565` | `Features` tab: `proj-features-overview-help`, `proj-feature-issues-help`, `proj-feature-group-project-layouts-help`, `proj-feature-group-project-planning-knowledge-help` |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `2635-2855` | `States & WIP` tab: `states-overview-help`, `state-group-help` (`forControlId`), `state-default-help` (`forControlId`), `forControlId` on `state-sort-order-help`, `state-wip-soft-help`, `state-wip-hard-help` |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `3165-3305` | `Priorities` tab: `priorities-overview-help`, `priority-slug-help`, `priority-sort-order-help`, `priority-default-help` |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `3498-3575` | `Labels` tab: `labels-overview-help` + `forControlId="label-exclusive-group-input"` on `proj-exclusive-group-help` |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `3725-3975` | `Members & Access` tab: `members-overview-help`, `members-inspect-access-help`, `member-role-help` (`forControlId`) |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `4028-4045` | `Roles` & `AI & Agents` tabs: `project-roles-overview-help` (`tabbable={true}`), `project-ai-agents-overview-help` (`tabbable={true}`) |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `4142-4225` | `Trash & Retention` + `Danger Zone`: `trash-overview-help`, `danger-trash-overview-help`, `danger-purge-overview-help` (`tabbable={true}`) |
| `kanban/web/src/features/settings/ProjectSettingsPage.css` | `444-545`, `819-852`, `994-1002` | `.kb-inline-control-help`, `.kb-danger-card-header`, `.kb-members-actions-bar`, `.kb-form-group .kb-settings-label-row > label { width: auto }`, mobile 390px label wrapping & `.kb-add-member-form` visually-hidden guard |
| `kanban/web/src/features/settings/AgentOnboardingPromptCard.tsx` | `135-305` | All 5 `AgentOnboardingPromptCard` controls wired with `<FieldHelpHint forControlId=... docHref="/docs/multi-provider-ai-engine-and-runners#agent-onboarding-prompt-axes">` |
| `kanban/web/src/features/settings/ProjectPublicSharePanel.tsx` | `520-535` | `public-share-overview-help` (`tabbable={true}`, `#public-project-sharing`) on header |
| `kanban/web/src/features/settings/CreatePublicShareModal.tsx` | `370-558` | `forControlId` on `public-share-name-help` & `public-share-default-view-help`, plus `public-share-views-help` & `public-share-policy-help` (`tabbable={true}`) |
| `kanban/web/src/features/custom-fields/CustomFieldDefinitionEditor.tsx` | `946-990`, `1175-1365`, `2358-2528` | `custom-fields-doc-link` + `custom-fields-overview-help` (`tabbable={true}`), `forControlId` across primary selects and metadata inputs |
| `kanban/web/src/features/custom-fields/custom-fields.css` | `534-542` | Added `flex-wrap: wrap; gap: 0.75rem;` on `.custom-fields-editor-main__header` for 390px mobile wrapping |
| `kanban/web/src/features/workflows/WorkflowStudioPage.tsx` | `424-445`, `550-615` | `workflow-timeout-overview-help`, `workflow-transition-rules-overview-help`, `workflow-repo-bindings-overview-help` (`tabbable={true}`) |
| `kanban/web/src/features/rbac/RbacPolicyBuilder.tsx` | `410-420` | `forControlId="rbac-tier-select"` on `rbac-tier-help` (`tabbable={false}`) |
| `kanban/web/src/features/settings/McpAccessStudio.tsx` | `1015-1035`, `1690-1700`, `1780-1792` | `mcp-scope-tiers-overview-help` (`tabbable={true}`, preserving `KAN-853` callouts) + `forControlId` on `mcp-expiry-help` and `mcp-capability-ceiling-help` |
| `kanban/web/src/features/settings/__tests__/ProjectSettingsPage.test.tsx` | `4885-5235` | 3 new test suites: 14-Tab `?` Coverage Matrix, In-App `HelpDrawer` Deep-Link Integration, Keyboard & Focus Accessibility |
| `kanban/web/src/features/a11y/formInputsA11y.test.tsx` | `722-732`, `959-969` | Updated `aria-describedby` assertions to check token presence (`wip-limit-error`) alongside `FieldHelpHint` `sr-only` descriptions |
| `kanban/tests/docs/test_check_docs_taxonomy.py` | `581-610` | `test_project_settings_14_tab_help_anchors_synced` asserting all Project Settings & onboarding `#header` anchors sync in `wikiManifest.ts` |
| `kanban/web/src/features/docs-center/wikiManifest.ts` | `816-939`, `1652-1805`, `2524-2867` | Synced chapters for `enterprise-whitespace-and-kanban-board`, `multi-provider-ai-engine-and-runners`, and `studio-configuration-reference` |

## 2. Exact Visual Proof Paths (`repo_view_image(path)`)

Representative Light/Dark Desktop + Mobile screenshots first, followed by remaining state captures:

| # | Viewport & Theme | Repo-Relative Screenshot Path |
| :-: | :--- | :--- |
| 1 | `1440x900` Light | `docs/qa/KAN-860/screenshots/01-standard-general-popover-desktop-light-1440x900.png` |
| 2 | `1440x900` Dark | `docs/qa/KAN-860/screenshots/02-standard-features-popover-desktop-dark-1440x900.png` |
| 3 | `390x844` Mobile Light | `docs/qa/KAN-860/screenshots/04-standard-general-popover-mobile-light-390x844.png` |
| 4 | `1440x900` Dark | `docs/qa/KAN-860/screenshots/14-helpdrawer-ai-agents-deeplink-desktop-dark-1440x900.png` |
| 5 | `390x844` Mobile Light | `docs/qa/KAN-860/screenshots/15-helpdrawer-danger-deeplink-mobile-light-390x844.png` |
| 6 | `1024x768` Light | `docs/qa/KAN-860/screenshots/03-standard-states-popover-tablet-light-1024x768.png` |
| 7 | `390x844` Mobile Dark | `docs/qa/KAN-860/screenshots/05-standard-priorities-popover-mobile-dark-390x844.png` |
| 8 | `1440x900` Light | `docs/qa/KAN-860/screenshots/06-security-public-share-popover-desktop-light-1440x900.png` |
| 9 | `1440x900` Dark | `docs/qa/KAN-860/screenshots/07-security-mcp-popover-desktop-dark-1440x900.png` |
| 10 | `390x844` Mobile Light | `docs/qa/KAN-860/screenshots/08-security-members-popover-mobile-light-390x844.png` |
| 11 | `1440x900` Light | `docs/qa/KAN-860/screenshots/09-advanced-workflows-popover-desktop-light-1440x900.png` |
| 12 | `1440x900` Dark | `docs/qa/KAN-860/screenshots/10-advanced-ai-agents-popover-desktop-dark-1440x900.png` |
| 13 | `1024x768` Dark | `docs/qa/KAN-860/screenshots/11-advanced-danger-popover-tablet-dark-1024x768.png` |
| 14 | `390x844` Mobile Light | `docs/qa/KAN-860/screenshots/12-advanced-custom-fields-popover-mobile-light-390x844.png` |
| 15 | `1440x900` Light | `docs/qa/KAN-860/screenshots/13-helpdrawer-features-deeplink-desktop-light-1440x900.png` |

---

## Summary of Implemented Changes (KAN-860)

1. **Built-In Wiki Documentation & Anchor Sync (`wiki-diff.patch` -> `wikiManifest.ts`):**
   - Updated `Enterprise-Whitespace-and-Kanban-Board.md` from outdated 10-tab inventory to the live **3 Groups, 14 Tabs** Project Settings Studio (`Standard`, `Security`, `Advanced`), preserving `### Workflow States and WIP Limits`.
   - Authored dedicated `###` sub-headings in `Studio-Configuration-Reference.md` (`#project-general-settings-and-icons`, `#project-feature-toggles`, `#project-workflow-states-and-wip-limits`, `#project-priorities`, `#project-labels`, `#project-members-and-access`, `#project-trash-and-retention`, `#project-danger-zone-and-deletion`) and `#agent-onboarding-prompt-axes` in `Multi-Provider-AI-Engine-and-Runners.md`.
   - Verified `python -m scripts.sync_wiki_bundle` and `python -m scripts.check_docs_taxonomy` (0 violations).

2. **All 14 Project Settings Tabs Covered with `<FieldHelpHint>` (`?` + Summary + Verified `#header` Link):**
   - **Standard (`general`, `features`, `states`, `priorities`, `labels`)**, **Security (`members`, `roles`, `mcp`, `public-share`)**, and **Advanced (`workflows`, `custom-fields`, `ai-agents`, `trash`, `danger`)** all include header/section overview `tabbable={true}` `?` triggers and form-control `forControlId` (`tabbable={false}`, `aria-describedby` + `F1`/`Alt+/`) triggers with HTML 4.10.4 non-nested `<label>` siblings.
   - Preserved all `KAN-853` onboarding callouts and header button topology in `McpAccessStudio.tsx`.
   - Fixed mobile (`390x844`) CSS wrapping in `ProjectSettingsPage.css` and `custom-fields.css` so `?` triggers stay inline and `scrollWidth <= innerWidth` across every view.
   - Zero inline `style={{}}` (`CSP style-src 'self'`), zero Unicode em-dashes (`U+2014`) or en-dashes (`U+2013`).

---

## Verification Evidence & Test Results

- **Unit Tests & Coverage (`docs/qa/KAN-860/unit-test-results.txt`):**
  - Touched Vitest suites: **11 files passed (11), 269 tests passed (269)**.
  - Scoped Vitest Coverage across all 8 owned source files (`95%+` threshold):
    - `All files`: **98.88% Stmts / 95.60% Branch / 98.98% Funcs / 99.29% Lines**
    - `ProjectSettingsPage.tsx`: 98.49% Stmts / 95.08% Branch / 98.95% Funcs / 98.92% Lines
    - `AgentOnboardingPromptCard.tsx`: 100% Stmts / 100% Branch / 100% Funcs / 100% Lines
    - `ProjectPublicSharePanel.tsx`: 100% Stmts / 98.37% Branch / 100% Funcs / 100% Lines
    - `CreatePublicShareModal.tsx`: 99.13% Stmts / 91.22% Branch / 96.29% Funcs / 99.09% Lines
    - `CustomFieldDefinitionEditor.tsx`: 98.39% Stmts / 96.39% Branch / 98.21% Funcs / 98.88% Lines
    - `WorkflowStudioPage.tsx`: 100% Stmts / 96.94% Branch / 100% Funcs / 100% Lines
    - `RbacPolicyBuilder.tsx`: 100% Stmts / 97.59% Branch / 100% Funcs / 100% Lines
    - `McpAccessStudio.tsx`: 98.67% Stmts / 95.34% Branch / 99.05% Funcs / 99.58% Lines
  - Python Docs Taxonomy & Wiki Bundle Sync Tests (`pytest -W error --noconftest`): **35 passed in 1.53s**.
- **Build, Lint, Typecheck & Taxonomy (`docs/qa/KAN-860/build-check.txt`):**
  - `check_docs_taxonomy` (0 violations), `check_no_dashes --all` (0 violations), `ruff check` + `mypy` on `test_check_docs_taxonomy.py` (0 issues), `tsc -b --noEmit` (0 errors), `eslint --max-warnings 0` on all owned feature directories (0 errors, 0 warnings), `vite build` (succeeded in 1.41s).
- **Zero-Mock Live Playwright Screenshots (`docs/qa/KAN-860/screenshots/`):**
  - 15 PNGs (`01` through `15`) across `1440x900` Light/Dark, `1024x768` Light/Dark, and `390x844` Mobile Light/Dark covering open `?` popovers in `Standard`, `Security`, and `Advanced` tabs plus live `HelpDrawer` deep-link opens (`#project-feature-toggles`, `#agent-onboarding-prompt-axes`, `#project-danger-zone-and-deletion`).
- **Specialist Audits:**
  - UI Specialist (`ui-reviewer-860`): **Verdict: APPROVED** (`docs/qa/KAN-860/ui-specialist-review.md`).
  - API Specialist (`docs/qa/KAN-860/api-specialist-review.md`): `N/A - Non-API Frontend UX & Documentation Ticket`.
