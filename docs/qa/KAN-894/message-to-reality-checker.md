## Turn-1 Primary Source Files

- `kanban/web/src/features/settings/ProjectSettingsPage.tsx`
- `kanban/web/src/features/settings/ProjectSettingsPage.css`
- `kanban/web/src/features/workflows/WorkflowStudioPage.tsx`
- `kanban/web/src/features/workflows/workflows.css`
- `kanban/web/src/features/workflows/AttachHookDialog.tsx`
- `kanban/web/src/features/workflows/AttachHookDialog.css`
- `kanban/web/src/features/workflows/DefaultWorkflowHooksStudio.tsx`
- `kanban/web/src/features/admin-agents/AgentDefinitionEditorDrawer.tsx`
- `kanban/web/src/features/admin-agents/agentStudio.css`
- `kanban/web/src/features/admin-ai/AiProviderEditorDrawer.tsx`
- `kanban/web/src/features/admin-ai/aiStudio.css`
- `kanban/web/src/features/docs-center/wikiManifest.ts`
- `kanban/web/src/features/workflows/__tests__/WorkflowStudioPage.test.tsx`
- `kanban/web/src/features/workflows/__tests__/AttachHookDialog.test.tsx`
- `kanban/web/src/features/workflows/__tests__/DefaultWorkflowHooksStudio.test.tsx`
- `kanban/web/src/features/settings/__tests__/ProjectSettingsPage.test.tsx`
- `kanban/web/src/features/admin-ai/__tests__/AiProviderEditorDrawer.test.tsx`
- `kanban/web/src/features/admin-agents/__tests__/AgentDefinitionEditorDrawer.test.tsx`

## Summary of Changes (KAN-894)

1. Raised timeout UI input bounds (`max="3600000"`), client-side validation (`1000..3600000` ms), and helper text ("Max 60 minutes (3,600,000 ms).") across all 6 timeout components:
   - `ProjectSettingsPage.tsx`
   - `WorkflowStudioPage.tsx`
   - `AttachHookDialog.tsx`
   - `DefaultWorkflowHooksStudio.tsx`
   - `AgentDefinitionEditorDrawer.tsx`
   - `AiProviderEditorDrawer.tsx`
2. Standardized quick timeout presets across all 6 components: `1m` (`60000`), `5m` (`300000`), `10m` (`600000`), `20m` (`1200000`), `30m` (`1800000`), `60m` (`3600000`), plus `Inherit` (`""` / `null`) on optional/inherited controls.
3. Raised `AiProviderEditorDrawer.tsx` new-provider default from `30000` to `1800000` across all 4 locations: `initialTimeoutMs`, `isDirty` baseline (`timeoutMs !== 1800000`), `onChange` NaN fallback, and `placeholder="1800000"`.
4. Added `@media (max-width: 767px), (pointer: coarse)` CSS rules enforcing `min-height: var(--tap-min, 44px); min-width: var(--tap-min, 44px);` and `flex-wrap: wrap` on preset rows with zero inline styles.
5. Updated the 4 post-cutover wiki chapters (`Using-AI-Agents-and-Runners.md`, `Automating-Workflows-and-QA-Gates.md`, `Workspace-Project-and-Admin-Settings.md`, `MCP-Tools-and-Commands.md`), regenerated `wikiManifest.ts` via `uv run python -m scripts.sync_wiki_bundle`, and verified `check_docs_taxonomy` (0 violations), `test_wiki_bundle_sync.py` + `test_check_docs_taxonomy.py` (37 passed), and `check_no_dashes --all` (0 violations).

## Verification Evidence

- Unit tests: `docs/qa/KAN-894/unit-test-results.txt` (6 test files, 202 tests passed)
- Typecheck, lint, build: `docs/qa/KAN-894/build-check.txt`
- Desktop & Mobile Playwright screenshots:
  - `docs/qa/KAN-894/screenshots/workflow-studio-desktop-light.png`
  - `docs/qa/KAN-894/screenshots/workflow-studio-desktop-dark.png`
  - `docs/qa/KAN-894/screenshots/workflow-studio-mobile.png` (verified `scrollWidth === 390 === innerWidth` and all preset buttons >= 44x44px)
- Diffs & Manifest: `docs/qa/KAN-894/git-diff.patch`, `docs/qa/KAN-894/wiki-diff.patch`, `docs/qa/KAN-894/changed-files-manifest.txt`
