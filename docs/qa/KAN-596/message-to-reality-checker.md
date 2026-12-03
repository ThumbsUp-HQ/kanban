# Verification Packet: KAN-596

- **Commit SHA:** `3f0e64fb` (`test(KAN-596): reach 100% coverage on Callout, ExampleSnippet, and gfmAlerts`)
- **Base Range:** `98173828..3f0e64fb`
- **Verification Environment:** Local FastAPI (`uvicorn` on `127.0.0.1:18922`) + built Vite frontend (`kanban/web/dist`) + PostgreSQL `kanban-pg-test-1` (`kanban_qa_596`, head `p6_32_workspace_admin_rls_parity`, `role=kanban_app`, `FORCE ROW LEVEL SECURITY`), zero mocks, strict CSP enabled (`bypassCSP` disabled).

## Requirement-to-Artifact Traceability

1. **4-Tier Surface Hierarchy (`--surface-canvas`, `--surface-card`, `--surface-well`, `--surface-overlay`):**
   - Verified via `getComputedStyle` in Light (`#f4f6f9`, `#ffffff`, `#f1f5f9`, `#ffffff`) and Dark (`#0d0f13`, `#151820`, `#0f1218`, `#1e232e`) modes in `docs/qa/KAN-596/live-fullstack-proof.txt`.
   - Visual proof in `docs/qa/KAN-596/screenshots/gfm-alerts-dark-and-tokenstory.png`, `docs/qa/KAN-596/screenshots/settings-mcp-callouts-wells-light.png`, and `docs/qa/KAN-596/screenshots/settings-mcp-callouts-wells-dark.png`.

2. **Semantic `<Callout>` & `--surface-well` Adoption Across All Settings & Studios (Zero Inline `style={{...}}`):**
   - Upgraded `McpAccessStudio`, `WorkspaceSettingsPage` (`workspace-webhook-restrictions`), `ProjectSettingsPage` (`danger-header-callout`), `PersonalSettingsPage`, `AgentOnboardingPromptCard`, `AuthStudioPage`, `WorkflowStudioPage`, `DefaultWorkflowHooksStudio`, `AiStudioPage`, `AgentStudioPage` (`agent-studio-governance-callout`), `RunnerStudioPage`, `CustomFieldDefinitionEditor`, and `StandaloneStatusPanel`.
   - Removed all inline `style={{...}}` props across `AuthStudioPage.tsx`, `DefaultWorkflowHooksStudio.tsx`, `StandaloneStatusPanel.tsx`, and `TokenStory.tsx` (enforced statically in `cssTokensAudit.test.ts`).
   - Visual proof in `docs/qa/KAN-596/screenshots/settings-mcp-callouts-wells-light.png`, `docs/qa/KAN-596/screenshots/settings-mcp-callouts-wells-dark.png`, `docs/qa/KAN-596/screenshots/studios-workflows-agents-light.png`, and `docs/qa/KAN-596/screenshots/studios-workspace-auth-mobile-390x844.png`.

3. **Menu & Popover Examples (`FieldHelpHint`, `EmojiHint`, `CommandPalette`, `Topbar`, Switchers):**
   - Visual proof across all 4 open interactive surfaces in:
     - `docs/qa/KAN-596/screenshots/open-popovers-fieldhelp-emojihint-light.png` (`FieldHelpHint` popover on Tier 3 `--surface-overlay`)
     - `docs/qa/KAN-596/screenshots/open-emojihint-popover-light.png` (`EmojiHint` popover with `ACCESS TRANSPARENCY (#1)` domain overline + `<kbd>Esc</kbd>` chip)
     - `docs/qa/KAN-596/screenshots/open-menus-commandpalette-topbar-dark.png` (`CommandPalette` with category overline headers, `meta`, and footer `<ExampleSnippet inline label="Try:" value="KAN-42" />`)
     - `docs/qa/KAN-596/screenshots/open-topbar-grouped-menu-dark.png` (`Topbar` avatar menu with `Theme`, `Account`, `Workspace`, `Server Studios` grouped sections and `.kb-menu-divider` separators)

4. **GFM Alerts (`[!NOTE]`, `[!TIP]`, `[!IMPORTANT]`, `[!WARNING]`, `[!CAUTION]`), Standard Blockquote & Design Spec:**
   - Visual proof on live issue `KAN-1` in `docs/qa/KAN-596/screenshots/gfm-alerts-issue-and-docs-light.png` and `docs/qa/KAN-596/screenshots/open-emojihint-popover-light.png`, plus `docs/DESIGN_LANGUAGE.md` referenced from `kanban/GEMINI.md`.

5. **Tests, `100%` Primitive Coverage, Static Checks & Dash Guard:**
   - Full untruncated Vitest suite: `318/318` test files passed (`4,953/4,953` tests) + targeted V8 coverage (`components/ui` at `100%` Stmts / `95.91%` Branch / `100%` Funcs / `100%` Lines; overall slice `98.82%` Stmts / `99.19%` Lines) in `docs/qa/KAN-596/unit-test-results.txt`.
   - Static checks (`eslint --max-warnings 0`, `tsc -b --noEmit`, `vite build`, `ruff check .`, `check_no_dashes.py --all`) all exit `0` in `docs/qa/KAN-596/build-or-typecheck.txt`.
