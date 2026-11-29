# Integration Agent Reality-Based Report - KAN-560 (`[KB-APP-TAB-ORDER-AND-HELP-HINTS]`)

**Reviewer:** TestingRealityChecker (Passive Clean-Room Forensic Audit)
**Ticket:** `KAN-560` - Unify Modal/Drawer Tab Order, Keyboard-Accessible Field Help Hints & Roving Tablists
**Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-B-Engineer-for-KAN-560-Tab-Order---Help-Hints-self-f122e172`
**Grade: A**
**Verdict: READY**

---

## 1. Reality Check Validation & QA Cross-Validation

- **Audit Method:** Strictly passive forensic inspection of source files, `docs/qa/KAN-560/` artifacts, `docs/qa/KAN-560/git-diff.patch` (7,063 lines across 87 changed-files manifest entries), and all 5 Playwright Chromium PNG screenshots. Zero tests, builds, or file mutations were executed during this audit.
- **Specialist Gate Cross-Validation:**
  - `docs/qa/KAN-560/api-specialist-review.md`: `Status: N/A (Frontend-only ticket)` - confirmed in `git-diff.patch` and `changed-files-manifest.txt` that all code changes live strictly under `kanban/web/` with zero backend, database, WebSocket, or MCP modifications.
  - `docs/qa/KAN-560/ui-specialist-review.md`: `Status: APPROVED` - cross-checked cited file/line implementations, token usage, zero inline `style={{` additions, and all 5 annotated screenshots; findings match source code and visual evidence.

---

## 2. Source Code & Implementation Verification

### 2.1 Trap-Free `FieldHelpHint`, `ErrorHelpHint`, & `EmojiHint`
- `kanban/web/src/components/help/FieldHelpHint.tsx`:
  - Line 56 & 433: Defaults `tabbable = false` and sets `tabIndex={tabbable ? 0 : -1}` on the `?` trigger button.
  - Lines 316-318: Skips auto-open on focus when `!tabbable`, preventing `Tab` / `Shift+Tab` interruptions.
  - Lines 459-460: Renders popover as non-modal `role="region"` with `aria-label={title ?? effectiveAriaLabel}`, removing `aria-haspopup="dialog"`.
  - Lines 349-353 & 385-389: Pressing `Tab` on trigger or inside popover closes cleanly (`ctrl.close(popupId)`) without `preventDefault()` or focus-trap loops.
  - Lines 111-183 & 418-428: `forControlId` links `<span id={srDescriptionId} className="sr-only">` to the associated input's `aria-describedby` (guarded by `MutationObserver` and cleaned up on unmount), toggles the popover via `F1` or `Alt+/` (`e.code === 'Slash'`), and closes on control blur outside trigger/popover.
  - Lines 186-220: Capture-phase `window` `Escape` listener (`stopImmediatePropagation()`) dismisses the popover first and restores focus to `forControlId` (or trigger) without closing parent modals/drawers.
- `kanban/web/src/components/help/FieldHelpHint.css`:
  - Lines 226-236: Defines `.sr-only` accessibility styles.
  - Lines 239-254: Adds `.kb-form-label-row` flex alignment alongside sibling label selectors.
- `kanban/web/src/components/help/ErrorHelpHint.tsx`:
  - Line 76: Explicitly passes `tabbable={false}` to `<FieldHelpHint>`.
  - Line 144: Guards `GlobalErrorAlertEnhancer` against `.field-help-hint-popover`.
- `kanban/web/src/components/emoji/EmojiHint.tsx`:
  - Lines 83-87 & 211-221: `Escape` invokes `ctrl.escape()` restoring focus to `triggerRef.current`; `Tab` while open calls `ctrl.close(popupId)` with all internal `Tab`/`Shift+Tab` wrapping loops removed (lines 253-258 only handle `Escape`).

### 2.2 HTML 4.10.4 Label Un-Nesting & Password Show/Hide Order
- Verified across `git-diff.patch` (`CreateProjectModal.tsx:326-341, 390-415`, `AiBudgetModal.tsx:326-340`, `PlaneImportStudio.tsx:605-621, 642-658, 686-700, 945-959`, `MintEnrollmentTokenModal.tsx:126-164`, `SetupClaimPage.tsx:491-505, 596-610`, `McpUnifiedStudio.tsx:491-504, 519-532, 565-578, 604-616, 646-658`, `PersonalSettingsPage.tsx:743-780, 868-880`, `StandaloneStatusPanel.tsx:750-762, 814-827, 845-857`, `WorkspaceSettingsPage.tsx:976-1431`) that `<FieldHelpHint>` is placed adjacent to `<label>` inside `.kb-form-label-row` or `.kb-create-project-checkbox-row-wrap`, never nested inside `<label>`.
- `kanban/web/src/features/auth/LocalAdminDisclosure.tsx` (lines 114-136) and `kanban/web/src/features/auth/LdapLoginForm.tsx` (lines 94-116): Moved `<button className="auth-toggle-visibility-btn">` (`Show`/`Hide`) AFTER `<input type={showPassword ? 'text' : 'password'}>` inside `.auth-password-input-wrap`, preserving `Username -> Tab -> Password -> Tab -> Show/Hide` order.

### 2.3 Hardened `useFocusTrap.ts`, Unified Modal/Drawer Footers, & Roving Tablists
- `kanban/web/src/features/drawer/useFocusTrap.ts`:
  - Lines 3-11 & 42-85: Includes `'details > summary'`, filters out non-summary descendants inside collapsed `<details:not([open])>`, excludes `:disabled`, `fieldset[disabled]`, `input[type="hidden"]`, `[tabindex="-1"]`, `[hidden]`, `[inert]`, and `[aria-hidden="true"]`, and sorts candidates in DOM order via `compareDocumentPosition`.
  - Lines 87-116: `resolveInitialFocusTarget` skips header controls and targets the first body input (`input, select, textarea`) when `autoFocus` is enabled.
  - Lines 177-230: Uses a `window` `keydown` listener; layered `Escape` yields when `.kb-help-drawer`, `.kb-help-drawer-backdrop`, `.field-help-hint-popover`, or `.emoji-hint-popup` is mounted; `Tab` trap no longer yields to `.field-help-hint-popover`.
- `kanban/web/src/features/projects/CreateProjectModal.tsx`:
  - Lines 128-135: Uses `useFocusTrap(isOpen, dialogRef, { autoFocus: true, initialFocusRef: nameInputRef, onEscape: ... })`.
  - Lines 427-443: Footer orders `Create Project` (`type="submit"`) before `Cancel`.
- Confirmed `Primary Submit -> Cancel` footer order and `useFocusTrap` adoption across `CreateWorkspaceModal.tsx`, `QuickCreateIssueModal.tsx`, `SaveViewModal.tsx`, `AuthCardEditorDrawer.tsx`, `AiProviderEditorDrawer.tsx`, `AiBudgetModal.tsx`, `AgentDefinitionEditorDrawer.tsx`, `MintEnrollmentTokenModal.tsx`, `ConnectOAuthAppModal.tsx`, `McpAccessStudio.tsx`, `PasskeyEnrollModal.tsx`, `CustomFieldDefinitionEditor.tsx`, and `AttachHookDialog.tsx`.
- `kanban/web/src/utils/rovingTablist.ts` (lines 10-43) & `rovingTablist.test.tsx` (lines 1-80):
  - Implements `ArrowLeft`, `ArrowRight`, `Home`, and `End` roving focus across `[role="tab"]:not([disabled]):not([aria-disabled="true"])` with `target.tagName === 'BUTTON'` click activation, wired into `WorkspaceSettingsPage.tsx:864-970` (`tabIndex={activeTab === ... ? 0 : -1}`) and `ProjectSettingsPage.tsx:1419-1555` (preserving non-button `<Link role="tab" tabIndex={-1}>` items without triggering premature navigation).

---

## 3. Visual System Evidence (All 5 Playwright Screenshots)

1. **`docs/qa/KAN-560/screenshots/desktop-tab-progression-light-1440x900.png` (`1440x900` Light):**
   - `Create Project` modal renders cleanly centered over the dimmed backdrop.
   - `?` buttons sit inline beside `Project Key` and `Agent-Safe Sequence Numbering` outside `<label>`.
   - Annotation `[1]` shows `Create Project` (left of `Cancel`) actively focused with a clear blue focus ring; annotation `[2]` marks header `✕` reachable after `Cancel` before wrapping to `#create-project-name`.
2. **`docs/qa/KAN-560/screenshots/desktop-tab-progression-dark-1440x900.png` (`1440x900` Dark):**
   - Dark theme renders high-contrast surfaces, crisp labels, focused `Create Project` (`[1]`) left of `Cancel`, and `#create-project-name` initial input target (`[2]`).
3. **`docs/qa/KAN-560/screenshots/desktop-f1-help-open-light-1440x900.png` (`1440x900` Light `F1` Popover):**
   - Annotation `[1]` highlights `#create-project-identifier`; annotation `[2]` highlights the open `Project Key` `FieldHelpHint` `role="region"` popover anchored cleanly below the input with `VALID VALUES:` and `More info ->` link.
4. **`docs/qa/KAN-560/screenshots/tablet-768x1024.png` (`768x1024` Tablet Portrait):**
   - Modal fits within tablet margins with zero clipping; `Create Project` (`[1]`) is focused ahead of `Cancel`, and header `✕` (`[2]`) sits cleanly at top-right.
5. **`docs/qa/KAN-560/screenshots/mobile-390x844.png` (`390x844` Mobile):**
   - Modal scales cleanly inside mobile padding without horizontal overflow; multi-line `Agent-Safe Sequence Numbering` label wraps cleanly beside its `?` icon; `Create Project` (`[1]`) and `Cancel` render with full 44px+ touch height.

---

## 4. Build, Coverage, & Diff Hygiene Verification

- **Unit Tests & Coverage (`docs/qa/KAN-560/unit-test-results.txt`):**
  - `Test Files: 300 passed (300)`
  - `Tests: 4667 passed (4667)`
  - Global V8 coverage: `98.89% Stmts | 95.36% Branch | 98.82% Funcs | 99.26% Lines` (exceeds `>=95%` target across all metrics).
  - Key new/modified files: `ErrorHelpHint.tsx` 100%, `CreateProjectModal.tsx` 100%, `LocalAdminDisclosure.tsx` 100%, `LdapLoginForm.tsx` 100%, `PasskeyEnrollModal.tsx` 100%, `SaveViewModal.tsx` 100%, `MintEnrollmentTokenModal.tsx` 100%, `AiBudgetModal.tsx` 100%, `ConnectOAuthAppModal.tsx` 100%, `CreateWorkspaceModal.tsx` 100%, `EmojiHint.tsx` 99.16%, `FieldHelpHint.tsx` 97.48%, `useFocusTrap.ts` 97.11%, `rovingTablist.ts` 95.45%, `keyboardTabHelper.ts` 100%.
- **Playwright Chromium E2E (`docs/qa/KAN-560/unit-test-results.txt` lines 392-403 & `kanban/web/e2e/form-tab-order.spec.ts`):**
  - `6 passed (35.2s)` across `desktop`, `tablet-portrait`, and `mobile`, verifying full `Tab` / `Shift+Tab` cycle, `F1`, `Alt+Slash`, and layered `Escape` focus restoration.
- **Typecheck, Lint, & Build (`docs/qa/KAN-560/build-check.txt`):**
  - `tsc -b --noEmit` exit `0`
  - `eslint . --max-warnings 0` exit `0` (zero warnings)
  - `tsc -b && vite build` exit `0` (`771 modules transformed`, `built in 1.36s`)
- **Clean 3-Dot Diff (`docs/qa/KAN-560/git-diff.patch`):**
  - Verified clean diff matching `changed-files-manifest.txt`.
  - `kanban/web/package.json` untouched (zero new dependencies).
  - `kanban/web/src/styles/tokens.css` untouched.
  - Zero inline JSX `style={{` additions (removed one pre-existing inline style in `MintEnrollmentTokenModal.tsx:226`).

---

## 5. Final Certification

- **Grade: A**
- **Verdict: READY**
