# UI Specialist Review: KAN-860

- **Ticket:** `KAN-860` (`[KB-PROJECT-SETTINGS-IN-APP-HELP] Add ? Help Popovers with Brief & Verified Built-In Docs #Header Links Across All 14 Project Settings Tabs`)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Audit Scope:** Modified source, stylesheet, wiki/manifest sync, and all 15 zero-mock Playwright visual proof screenshots (`ProjectSettingsPage.tsx`, `ProjectSettingsPage.css`, `AgentOnboardingPromptCard.tsx`, `McpAccessStudio.tsx`, `CustomFieldDefinitionEditor.tsx`, `custom-fields.css`, `WorkflowStudioPage.tsx`, `RbacPolicyBuilder.tsx`, `ProjectPublicSharePanel.tsx`, `CreatePublicShareModal.tsx`, `wikiManifest.ts`, `docs/qa/KAN-860/wiki-diff.patch`, and `docs/qa/KAN-860/screenshots/01..15`).

---

## 1. Architectural, WAI-ARIA & CSS Foundation Verification

### 1.1 HTML 4.10.4 Sibling-of-`<label>` Invariant Across All 14 Project Settings Tabs
- **Verified across every tab in all 3 settings groups:**
  - **Standard (5 tabs):** `General` (`proj-general-overview-help`, `proj-icon-help`, `proj-name-help`, `proj-desc-help`, `proj-modules-help`, `proj-default-modules-help`, `proj-skip-seq-help`, `proj-auto-archive-help`, `proj-default-gate-timeout-help`), `Features` (`proj-features-overview-help`, `proj-feature-issues-help`, `proj-feature-group-*-help`), `States & WIP` (`states-overview-help`, `state-group-help`, `state-default-help`, `state-sort-order-help`, `state-wip-soft-help`, `state-wip-hard-help`), `Priorities` (`priorities-overview-help`, `priority-slug-help`, `priority-sort-order-help`, `priority-default-help`), and `Labels` (`labels-overview-help`, `proj-exclusive-group-help`).
  - **Security (4 tabs):** `Members & Access` (`members-overview-help`, `member-role-help`), `Roles` (`project-roles-overview-help`, `rbac-tier-help`), `MCP & Agent Keys` (`mcp-scope-tiers-overview-help`, `mcp-expiry-help`, `mcp-capability-ceiling-help`, preserving all `KAN-853` onboarding callouts), and `Public Share` (`public-share-overview-help`, `public-share-name-help`, `public-share-views-help`, `public-share-default-view-help`, `public-share-policy-help`).
  - **Advanced (5 tabs):** `Workflows & Gates` (`workflow-timeout-overview-help`, `workflow-transition-rules-overview-help`, `workflow-repo-bindings-overview-help`), `Custom Fields` (`custom-fields-overview-help` plus primary `CustomFieldDefinitionEditor` field-definition controls), `AI & Agents` (`project-ai-agents-overview-help` plus all 5 `AgentOnboardingPromptCard` controls `pref-scope-help`..`pref-custom-notes-help`), `Trash & Retention` (`trash-overview-help`), and `Danger Zone` (`danger-trash-overview-help`, `danger-purge-overview-help`).
- **Zero nested interactive elements inside `<label>`:** Every `<FieldHelpHint>` (`<button type="button" class="field-help-hint">`) is rendered as a sibling of `<label>`, `<span class="kb-label">`, `<h2>`, or `<h3>` inside `.kb-settings-label-row`, `.kb-state-label-row`, `.kb-settings-title-row`, `.kb-inline-control-help`, or `.kb-public-share-modal__label-row`. Clicking `?` never accidentally toggles checkboxes, focuses text inputs, or opens native `<select>` menus.

### 1.2 Keyboard & Screen-Reader Contract (`tabbable={true}` vs `forControlId`)
- **Section, Tab & Fieldset Overviews (`tabbable={true}`):** Every standalone heading/section/fieldset `?` trigger without a 1:1 focusable input explicitly sets `tabbable={true}` (`tabIndex={0}`), making it directly reachable via `Tab` and operable with `Enter`, `Space`, and `Escape` dismissal.
- **Form-Control Hints (`forControlId`):** Every input/select/textarea `?` trigger passes an exact `forControlId` matching the adjacent DOM control `id` (`tabbable={false}`), keeping Tab traversal fast across dense settings forms while wiring `aria-describedby` onto the control and supporting `F1` and `Alt+/` keyboard invocation from the focused field.

### 1.3 Mobile (`390x844`) Wrapping, Flex Containment & Coarse-Pointer Ergonomics
- **`ProjectSettingsPage.css` overrides:**
  - `.kb-form-group .kb-settings-label-row > label, .kb-form-group .kb-settings-label-row > .kb-label { width: auto; margin-bottom: 0; }` cleanly overrides block-level `width: 100%` form-group label rules so the `?` glyph sits inline beside its label text instead of wrapping onto an orphan line.
  - `@media (max-width: 767px)` sets `flex-wrap: wrap; min-width: 0; white-space: normal;` on `.kb-settings-label-row` and `.kb-state-label-row` so multi-word labels wrap cleanly at `390px` with zero horizontal clipping.
  - `.kb-inline-control-help` (`display: inline-flex; align-items: center; gap: 0.375rem; flex: 1 1 0%; min-width: 0;`) keeps inline inputs/selects paired cleanly with their `?` button (`Priorities` and `Members & Access` rows), while `.kb-add-member-form .kb-form-row > *:not(.kb-visually-hidden)` prevents visually hidden screen-reader labels from stretching into layout columns.
- **`custom-fields.css` mobile header fix:** `.custom-fields-editor-main__header` (`L534-540`) declares `flex-wrap: wrap; gap: 0.75rem;`, eliminating cramped button collision on `390px` viewports.
- **Touch targets:** `FieldHelpHint.css::before` expands coarse-pointer (`pointer: coarse`) hit geometry to `>=44x44px` (`--tap-min`) without bloating visual badge density, and mobile group/sub-tab pills + sticky action bars enforce `min-height: 44px`.

### 1.4 Built-In Docs `#Header` Deep-Link Resolution, CSP & Typography Hygiene
- **100% Verified `#header` Anchor Parity:** Every `docsHref="/docs/<slug>#<anchor>"` across all 14 tabs resolves to a real heading slug in `thumbs-up-kanban.wiki` and synced `wikiManifest.ts` (`check_docs_taxonomy` passes with `0` violations).
- **CSP `style-src 'self'` & Zero-Dash Compliance:** `0` inline `style={{}}` attributes exist across all touched `.tsx` components, and `0` Unicode em-dashes or en-dashes exist anywhere in the diff (`scripts.check_no_dashes --all` passes cleanly).

---

## 2. Multi-Viewport Visual Proof Inspection (All 15 Zero-Mock Screenshots)

Every screenshot in `docs/qa/KAN-860/screenshots/` (`01` through `15`) was visually inspected at full resolution across `1440x900` Light/Dark, `1024x768` Tablet, and `390x844` Mobile:
- `01`..`05` (`Standard`: `General`, `Features`, `States & WIP`, `Priorities`): Inline `?` placement beside labels, crisp Light/Dark popover contrast, `F1 / Alt+/` keyboard hint footer, and zero `390px` mobile horizontal overflow.
- `06`..`08` (`Security`: `Public Share`, `MCP & Agent Keys`, `Members & Access`): Clean anonymous-portal/scope-tier guidance, zero regression to `KAN-853` onboarding surfaces, and stacked mobile member role form alignment.
- `09`..`12` (`Advanced`: `Workflows & Gates`, `AI & Agents`, `Danger Zone`, `Custom Fields`): All 5 `AgentOnboardingPromptCard` controls, soft-delete/purge cards, and wrapped mobile `Custom Fields` header render cleanly with clamped popovers.
- `13`..`15` (`HelpDrawer` Deep-Link Verification): Clicking `Read full docs ->` opens `HelpDrawer` directly scrolled to the blue-accent-highlighted `#project-feature-toggles`, `#agent-onboarding-prompt-axes`, and `#project-danger-zone-and-deletion` sections on both `1440x900` desktop and `390x844` mobile.

---

Verdict: APPROVED
