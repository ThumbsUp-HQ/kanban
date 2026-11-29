# KAN-560 Verification Proof Packet (Message to reality-checker)

## Ticket
- **ID:** `KAN-560` (`[KB-APP-TAB-ORDER-AND-HELP-HINTS]`)
- **Branch:** `feat/kan-560` (branched from `HEAD` with `KAN-559` merged)

## Summary of Implementation
1. **Trap-Free `FieldHelpHint` & `EmojiHint` Keyboard Contract:**
   - Defaulted `FieldHelpHint` `?` button to `tabbable = false` (`tabIndex={-1}`) and non-modal `role="region"` (removed `aria-haspopup="dialog"` and `Tab`/`Shift+Tab` focus-trap loops in both `FieldHelpHint.tsx` and `EmojiHint.tsx`).
   - Preserved 180ms hover, click/tap, and `Tab` close-on-advance behavior; disabled auto-open-on-`focus` when `!tabbable`.
   - Added `forControlId` support linking `<span className="sr-only">` via `aria-describedby` (`MutationObserver`-guarded), `F1` / `Alt+/` on-demand popover toggle from the associated control, and capture-phase layered `Escape` dismissing the popover first while restoring focus to `forControlId`.
2. **HTML 4.10.4 Compliance & Password Show/Hide Order:**
   - Un-nested all `<FieldHelpHint>` instances from `<label>` into sibling `.kb-form-label-row` / `.kb-create-project-checkbox-row-wrap` containers across all 9 affected files (verified 0 `<label>...<FieldHelpHint>` instances in `kanban/web/src/**/*.tsx`).
   - Reordered password visibility toggle buttons (`Show`/`Hide`) AFTER `<input type="password|text">` inside `.auth-password-input-wrap` in `LocalAdminDisclosure.tsx` and `LdapLoginForm.tsx` so `Username -> Tab -> Password -> Tab -> Show/Hide` is preserved.
3. **Hardened `useFocusTrap.ts`, Unified Modal/Drawer `Tab` Order, & Roving Tablists:**
   - `useFocusTrap.ts`: added `details > summary` support, collapsed `<details:not([open])>` child filtering, `:disabled`/`[hidden]`/`[inert]`/`[aria-hidden="true"]`/`[tabindex="-1"]` filtering, DOM-order sorting (`compareDocumentPosition`), `window` keydown listener with layered `Escape` yielding to `.field-help-hint-popover`/`.emoji-hint-popup`/`.kb-help-drawer`, removed `.field-help-hint-popover` Tab trap bypass, and added `autoFocus`/`initialFocusRef`/`restoreFocus`/`onEscape`.
   - Standardized modal/drawer footers to `Primary Submit -> Cancel` (DOM and flex visual order) and wired `useFocusTrap` across `CreateProjectModal`, `CreateWorkspaceModal`, `QuickCreateIssueModal`, `SaveViewModal`, `AuthCardEditorDrawer`, `AiProviderEditorDrawer` (keeping `kb-model-params-grid` formatting untouched for `KAN-563`), `AiBudgetModal`, `AgentDefinitionEditorDrawer`, `MintEnrollmentTokenModal`, `ConnectOAuthAppModal`, `McpAccessStudio`, `PasskeyEnrollModal`, `CustomFieldDefinitionEditor`, and `AttachHookDialog`.
   - Added `handleRovingTablistKeyDown` (`src/utils/rovingTablist.ts`) for `ArrowLeft`/`ArrowRight`/`Home`/`End` roving `tabIndex` on `role="tablist"` bars in `WorkspaceSettingsPage.tsx` and `ProjectSettingsPage.tsx`.
4. **Tests & E2E Proof:**
   - Created zero-dependency JSDOM `pressTab` helper (`kanban/web/src/test/keyboardTabHelper.ts`) and expanded Vitest suites (`FieldHelpHint.test.tsx`, `EmojiHint.test.tsx`, `useFocusTrap.test.ts`, `rovingTablist.test.tsx`, `CreateProjectModal.test.tsx`, `CreateWorkspaceModal.test.tsx`, `QuickCreateIssueModal.test.tsx`, `LoginPage.test.tsx`, `AuthCardEditorDrawer.test.tsx`, `AiProviderEditorDrawer.test.tsx`, plus updated hint-contract assertions).
   - Created and executed real Chromium Playwright E2E spec `kanban/web/e2e/form-tab-order.spec.ts` across `desktop` (`1440x900`), `tablet-portrait` (`768x1024`), and `mobile` (`390x844`).

## Observed Verification Results (Run After Final Edit)
- **Full Vitest + V8 Coverage (`CI=1 pnpm --dir kanban/web exec vitest run --coverage --reporter=dot`):**
  - `Test Files: 300 passed (300)`
  - `Tests: 4665 passed (4665)`
  - Global V8 coverage: `98.89% Stmts | 95.36% Branch | 98.82% Funcs | 99.26% Lines`
  - Raw log: `docs/qa/KAN-560/unit-test-results.txt`
- **Playwright Chromium E2E (`e2e/form-tab-order.spec.ts` across `desktop`, `tablet-portrait`, `mobile`):**
  - `6 passed` (`CreateProjectModal` Tab cycle `#create-project-name -> #create-project-identifier -> #create-project-description -> #create-project-modules -> #create-project-skip-loaded-seq -> Create Project -> Cancel -> Close create project modal -> #create-project-name`, plus `F1` / `Alt+Slash` / layered `Escape`)
  - Raw output appended to: `docs/qa/KAN-560/unit-test-results.txt`
- **Annotated Screenshots (`docs/qa/KAN-560/screenshots/`):**
  - `desktop-tab-progression-light-1440x900.png`
  - `desktop-tab-progression-dark-1440x900.png`
  - `desktop-f1-help-open-light-1440x900.png`
  - `tablet-768x1024.png`
  - `mobile-390x844.png`
- **Static Checks & Production Build (`docs/qa/KAN-560/build-check.txt`):**
  - `uv run python -m scripts.check_no_dashes --all` -> exit `0`
  - `pnpm --dir kanban/web typecheck` -> exit `0`
  - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`) -> exit `0`
  - `pnpm --dir kanban/web build` -> exit `0`
- **Hard Rule Checks:**
  - `kanban/web/package.json` untouched (zero new npm dependencies).
  - `kanban/web/src/styles/tokens.css` untouched (exact 16 `:root` keys preserved).
  - Zero inline `style={{` additions.
  - API Specialist Review: `docs/qa/KAN-560/api-specialist-review.md` (`N/A` - frontend-only).
