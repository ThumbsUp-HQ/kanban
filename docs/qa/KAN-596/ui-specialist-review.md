# UI Specialist Review: KAN-596

**Ticket:** KAN-596 (`[KB-DESIGN-LANGUAGE-SYSTEM] Establish Cohesive Design Language: 4-Tier Surfaces, Semantic Callouts, Menu/Popover Examples & GFM Alerts`)
**Commit:** `3f0e64fb` (incorporating `489dc17a` / `fad2ba8c` plus `test(KAN-596): reach 100% coverage on Callout, ExampleSnippet, and gfmAlerts`)
**Reviewer:** UI Designer (`ui-designer`)
**Verdict:** **APPROVED**

---

## 1. Design Tokens, 4-Tier Surfaces & Typography Audit

### 4-Tier Surface Hierarchy (`kanban/web/src/styles/theme.css`)
- **Light Theme (`:root`, lines 1-9):**
  - Tier 0 `--surface-canvas`: `#f4f6f9`
  - Tier 1 `--surface-card`: `#ffffff`
  - Tier 2 `--surface-well`: `#f1f5f9` (eliminates Light-Mode white-on-white flattening on inset panels, code chips, radiogroups, and table headers)
  - Tier 3 `--surface-overlay`: `#ffffff`, paired with `--border-overlay: rgba(15, 23, 42, 0.14)` and `--shadow-overlay: 0 12px 32px -4px rgba(15, 23, 42, 0.14), 0 4px 12px -2px rgba(15, 23, 42, 0.08)`
- **Dark Theme (`[data-theme="dark"]`, lines 150-158; `@media (prefers-color-scheme: dark)` `:root:not([data-theme="light"])`, lines 302-310):**
  - Tier 0 `--surface-canvas`: `#0d0f13`
  - Tier 1 `--surface-card`: `#151820`
  - Tier 2 `--surface-well`: `#0f1218`
  - Tier 3 `--surface-overlay`: `#1e232e`, paired with `--border-overlay: #333b4d` and `--shadow-overlay`
- **Legacy Alias Parity:** `--bg-canvas`, `--bg-surface`, `--bg-surface-raised`, `--bg-card`, and `--kb-color-bg-*` map directly to `--surface-*` tokens across Light, explicit Dark, and System Dark rules.

### Typography Hierarchy (`kanban/web/src/styles/tokens.css`, lines 58-73)
- Verified canonical scale tokens: `--type-page-title` (`1.5rem`, `700`, `1.25`), `--type-section-title` (`1.125rem`, `600`, `1.35`), `--type-overline` (`0.75rem`, `700`, `0.06em`), `--type-field-label` (`0.875rem`, `600`), `--type-helper` (`0.75rem`, `1.45`), and `--type-code-chip` (`0.75rem`).
- Documented in `docs/DESIGN_LANGUAGE.md` (lines 18-26) and `kanban/GEMINI.md` (line 9).

### WCAG 2.2 AA Contrast (`>= 4.5:1`) & CSP Static Audit
- `--fg-muted` (`#525866` Light on `#f1f5f9`, `#94a3b8` Dark on `#0f1218`) and `--badge-fg` (`#1d4ed8` Light on `#ffffff`, `#93c5fd` Dark on `#151820`) meet `>= 4.5:1` (`docs/DESIGN_LANGUAGE.md`, lines 45-53).
- All 5 semantic Callout token groups (`--callout-info-*`, `--callout-tip-*`, `--callout-important-*`, `--callout-warning-*`, `--callout-danger-*`) are defined for Light (`theme.css`, lines 66-90), Dark (lines 218-242), and System Dark (lines 381-405).
- `kanban/web/src/styles/__tests__/cssTokensAudit.test.ts` confirms 100% of `var(--*)` references resolve to canonical tokens (lines 46-67) and zero CSP-violating `style={{` attributes across 11 key TSX files (lines 242-260).

---

## 2. Primitives, Menus, Popovers & GFM Alerts Audit

- **`<Callout>` (`kanban/web/src/components/ui/Callout.tsx`, `Callout.css`):** Renders `<aside role="note" data-callout-variant={variant}>` in all 3 layout branches (lines 114-177) with zero `role="alert"` and zero inline `style={{...}}`. Supports `info`, `tip`, `important`, `warning`, `danger`, `compact`, `collapsible`, `defaultOpen`, and `actions`, with `44px` coarse-pointer summary height (`Callout.css`, lines 189-193).
- **`<ExampleSnippet>` (`kanban/web/src/components/ui/ExampleSnippet.tsx`, `ExampleSnippet.css`):** Renders on `--surface-well` (`ExampleSnippet.css`, line 7), supports `inline`, `label`, and `copyable` with `44px` coarse-pointer hit area (`ExampleSnippet.css`, lines 71-76) and zero inline styles.
- **`<FieldHelpHint>` (`kanban/web/src/components/help/FieldHelpHint.tsx`, `FieldHelpHint.css`):** Popover renders on `--surface-overlay` with `--border-overlay` and `--shadow-overlay`. Supports `string[]` `validValues` as `<ul className="field-help-hint-ul">` (lines 401-402, 502-507), object/record values as `<dl>` (lines 508-517), `example` via `<ExampleSnippet>` (line 524), and `isSafeDocHref` URL allowlisting (`/` excluding `//` and `/\`, or `https://`, lines 19-26).
- **`<EmojiHint>` (`kanban/web/src/components/emoji/EmojiHint.tsx`, `EmojiHint.css`):** Renders on `--surface-overlay` with `--border-overlay` and `--shadow-overlay`, displaying `.emoji-hint-domain` (`--type-overline`) and `<kbd className="emoji-hint-kbd">Esc</kbd>` on `--surface-well` (`EmojiHint.tsx`, lines 316-319; `EmojiHint.css`, lines 88-117).
- **`<CommandPalette>` (`kanban/web/src/app/CommandPalette.tsx`, `CommandPalette.css`):** Dialog renders on `--surface-overlay` with sticky `.kb-palette-category-header` overlines, `opt.meta` subtitles, and footer `<ExampleSnippet inline label="Try:" value="KAN-42" />`.
- **`<Topbar>` (`kanban/web/src/app/Topbar.tsx`, `Topbar.css`):** `.kb-avatar-menu` renders on `--surface-overlay` with `--border-overlay` and `--shadow-overlay`, grouped sections (`Theme`, `Account`, `Workspace`, `Server Studios`, `Help & Docs`) separated by `.kb-menu-divider`, and `44px` coarse-pointer `.kb-menu-item` targets.
- **GFM Alerts (`gfmAlerts.ts`, `SafeMarkdownPreview.tsx`, `DocMarkdownViewer.tsx`):** `parseGfmAlertMarker` strips invisible Unicode, rejects `[!NOTE](javascript:...)` link spoofing, and maps all 5 GFM alert markers to `<Callout>` (`role="note"`), while regular blockquotes render on `--surface-well` and `DocMarkdownViewer.tsx` enforces HTML comment stripping plus CommonMark fence char/length matching.
- **Settings, Studios & TokenStory Upgrades (`docs/qa/KAN-596/git-diff.patch`):** Verified `<Callout>`, `<ExampleSnippet>`, `--surface-well`, and zero inline `style={{...}}` across `TokenStory.tsx`, `McpAccessStudio`, `AgentStudioPage`, `AiStudioPage`, `AuthStudioPage`, `RunnerStudioPage`, `CustomFieldDefinitionEditor`, `PersonalSettingsPage`, `ProjectSettingsPage`, `WorkspaceSettingsPage`, `DefaultWorkflowHooksStudio`, `WorkflowStudioPage`, and `StandaloneStatusPanel`.

---

## 3. Playwright Visual Inspection (All 10 Screenshots)

1. `docs/qa/KAN-596/screenshots/settings-mcp-callouts-wells-light.png` (1440x900 Light): Crisp 3-tier Light separation (`#f4f6f9` canvas, `#ffffff` cards, `#f1f5f9` `--surface-well` explainer box and filter pill track) plus `info` `<Callout>` with `Copy Agent Skill Prompt` action button.
2. `docs/qa/KAN-596/screenshots/settings-mcp-callouts-wells-dark.png` (1440x900 Dark): Distinct `#0d0f13` canvas, `#151820` cards, `#0f1218` recessed wells, and accessible Dark `info` `<Callout>`.
3. `docs/qa/KAN-596/screenshots/studios-workspace-auth-mobile-390x844.png` (390x844 Mobile): Responsive mobile layout with unclipped `44px` topbar controls, wrapped Admin Studio pills, `Sudo` badge, 3-tab subnav, and `Local Admin` card with zero horizontal overflow.
4. `docs/qa/KAN-596/screenshots/studios-workflows-agents-light.png` (1440x900 Light): `Autonomous Agent Definitions Studio` displays the compact `Zero-Trust Agent Governance` info `<Callout>` cleanly above the empty-state card.
5. `docs/qa/KAN-596/screenshots/open-popovers-fieldhelp-emojihint-light.png` (1440x900 Light): Open `Group Axis` `FieldHelpHint` popover on Tier 3 `--surface-overlay` (`#ffffff`) with `--border-overlay` and `--shadow-overlay`, `DEFAULT:` `State` chip, `VALID VALUES:` list, and `More info ->` footer link.
6. `docs/qa/KAN-596/screenshots/open-topbar-grouped-menu-dark.png` (1440x900 Dark): Open `Topbar` avatar menu (`Admin User` / `@admin`) on Tier 3 `--surface-overlay` (`#1e232e`) showing grouped `--type-overline` sections (`THEME`, `ACCOUNT`, `WORKSPACE`, `SERVER STUDIOS`) separated by `.kb-menu-divider` rules.
7. `docs/qa/KAN-596/screenshots/open-emojihint-popover-light.png` (1440x900 Light): Open `EmojiHint` interactive popover on Tier 3 `--surface-overlay` (`#ffffff`) showing `ACCESS TRANSPARENCY (#1)` `--type-overline` header and recessed `<kbd>Esc</kbd>` chip on `--surface-well`.
8. `docs/qa/KAN-596/screenshots/open-menus-commandpalette-topbar-dark.png` (1440x900 Dark): `CommandPalette` modal on `--surface-overlay` (`#1e232e`) with sticky `NAVIGATION` overline header, `meta`, and footer `<ExampleSnippet inline label="Try:" value="KAN-42" />`.
9. `docs/qa/KAN-596/screenshots/gfm-alerts-issue-and-docs-light.png` (1440x900 Light): Issue `KAN-1` rendering all 5 GFM alert variants (`Note`, `Tip`, `Important`, `Warning`, `Caution`), `--surface-well` standard blockquote, and fenced code block.
10. `docs/qa/KAN-596/screenshots/gfm-alerts-dark-and-tokenstory.png` (1440x900 Dark): `/__dev/tokens` (`TokenStory`) in Dark mode confirming `--type-*` scale, 4-tier surface cards (`Canvas`, `Card`, `Well`, `Overlay`), and semantic `<Callout>` stack.

---

## 4. Test, Build & Live Fullstack Verification (`3f0e64fb`)

- **Full Vitest Suite (`docs/qa/KAN-596/unit-test-results.txt`, lines 3694-3695):** `318 passed (318)` files, `4953 passed (4953)` tests.
- **Targeted V8 Coverage (`docs/qa/KAN-596/unit-test-results.txt`, lines 3783-3805):** `7 passed (7)` files, `164 passed (164)` tests; `All files` at `98.82%` Stmts / `93.12%` Branch / `99.21%` Funcs / `99.19%` Lines, and `components/ui` (`Callout.tsx`, `ExampleSnippet.tsx`, `gfmAlerts.ts`) at `100%` Stmts, `100%` Funcs, `100%` Lines (`95.91%` Branch).
- **Static & Build (`docs/qa/KAN-596/build-or-typecheck.txt`, lines 1-36):** `ALL_STATIC_GATES_EXIT_0` (`eslint . --max-warnings 0`, `tsc -b --noEmit`, `vite build` 802 modules in 1.29s, `ruff check .`, `check_no_dashes.py --all`).
- **Zero-Mock Live Fullstack Proof (`docs/qa/KAN-596/live-fullstack-proof.txt`, lines 1-103):** All 10 captures verified with `pageErrors: []`, `consoleErrors: []`, `cspViolations: []`, and matching computed `--surface-*` values across Light and Dark themes.

**Final Decision:** **APPROVED** for KAN-596 UI Specialist Gate (commit `3f0e64fb`).
