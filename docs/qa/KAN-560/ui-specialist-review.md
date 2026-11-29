# UI Specialist Review - KAN-560 (`[KB-APP-TAB-ORDER-AND-HELP-HINTS]`)

**Reviewer:** UI Designer (Project-Local UI Specialist Gate)
**Ticket:** `KAN-560` - Unify Modal/Drawer Tab Order, Keyboard-Accessible Field Help Hints & Roving Tablists
**Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-B-Engineer-for-KAN-560-Tab-Order---Help-Hints-self-f122e172`
**Status:** `APPROVED`

---

## 1. Inspected Files & Verification Scope

1. **Help Hints, Emoji Hints, Focus Trap & Roving Tablist Utilities:**
   - `kanban/web/src/components/help/FieldHelpHint.tsx` & `FieldHelpHint.css`
   - `kanban/web/src/components/help/ErrorHelpHint.tsx`
   - `kanban/web/src/components/emoji/EmojiHint.tsx`
   - `kanban/web/src/features/drawer/useFocusTrap.ts`
   - `kanban/web/src/utils/rovingTablist.ts`
2. **Adopted Auth, Modal, Settings & E2E Surfaces:**
   - `kanban/web/src/features/auth/LocalAdminDisclosure.tsx`, `LdapLoginForm.tsx`, `auth.css`
   - `kanban/web/src/features/projects/CreateProjectModal.tsx`, `CreateProjectModal.css`
   - `kanban/web/src/features/settings/WorkspaceSettingsPage.tsx`, `ProjectSettingsPage.tsx`, `ProjectSettingsPage.css`
   - `kanban/web/e2e/form-tab-order.spec.ts`
   - `kanban/web/src/styles/theme.css`
3. **QA Bundle & All 5 Playwright Screenshots (`docs/qa/KAN-560/`):**
   - `docs/qa/KAN-560/message-to-reality-checker.md`
   - `docs/qa/KAN-560/unit-test-results.txt`
   - `docs/qa/KAN-560/build-check.txt`
   - `docs/qa/KAN-560/screenshots/desktop-tab-progression-light-1440x900.png`
   - `docs/qa/KAN-560/screenshots/desktop-tab-progression-dark-1440x900.png`
   - `docs/qa/KAN-560/screenshots/desktop-f1-help-open-light-1440x900.png`
   - `docs/qa/KAN-560/screenshots/tablet-768x1024.png`
   - `docs/qa/KAN-560/screenshots/mobile-390x844.png`

---

## 2. Keyboard Navigation, HTML 4.10.4, & Focus Trap Audit

1. **Trap-Free `FieldHelpHint` & `EmojiHint` Keyboard Contract:**
   - `FieldHelpHint.tsx:56, 433` defaults to `tabbable = false` (`tabIndex={-1}`), and `FieldHelpHint.tsx:316-318` skips auto-open on focus when `!tabbable` so `Tab` / `Shift+Tab` flows uninterrupted between form inputs.
   - `FieldHelpHint.tsx:459` renders the popover as a non-modal `role="region"` (`aria-label`), removing any `aria-haspopup="dialog"` or internal `Tab` trap loop; pressing `Tab` while open closes cleanly (`FieldHelpHint.tsx:349-353, 385-389`). `ErrorHelpHint.tsx:76` also explicitly passes `tabbable={false}`.
   - `EmojiHint.tsx:211-221` closes on `Escape` (restoring focus to trigger) and closes on `Tab` when open without trapping `Tab`.
   - `forControlId` (`FieldHelpHint.tsx:111-183, 418-428`) injects `<span id={srDescriptionId} className="sr-only">`, guards `aria-describedby` on the target input via `MutationObserver`, toggles the popover on demand via `F1` or `Alt+/` (`e.code === 'Slash'`), and uses capture-phase `window` `Escape` (`FieldHelpHint.tsx:186-220`) to close the popover first (`stopImmediatePropagation()`) and return focus to `forControlId` without dismissing the parent modal/drawer.

2. **HTML 4.10.4 Label Un-Nesting & Password Show/Hide DOM Order:**
   - In `CreateProjectModal.tsx:326-341, 390-415` and `WorkspaceSettingsPage.tsx:976-988`, `<FieldHelpHint>` sits as an adjacent sibling in `.kb-create-project-label-row`, `.kb-create-project-checkbox-row-wrap`, or `.kb-form-label-row`, never nested inside `<label>`.
   - In `LocalAdminDisclosure.tsx:114-136` and `LdapLoginForm.tsx:94-116`, `<button className="auth-toggle-visibility-btn">` (`Show`/`Hide`) sits AFTER `<input type={showPassword ? 'text' : 'password'}>` inside `.auth-password-input-wrap`, guaranteeing `Username -> Tab -> Password -> Tab -> Show/Hide` order.

3. **Hardened `useFocusTrap`, Modal Footer Order, & Roving Tablists:**
   - `useFocusTrap.ts:3-11, 42-85` includes `'details > summary'`, filters out non-summary descendants inside collapsed `<details:not([open])>`, excludes `:disabled` / `fieldset[disabled]` / `type="hidden"` / `[tabindex="-1"]` / `[hidden]` / `[inert]` / `[aria-hidden="true"]`, and sorts focusables by DOM order (`compareDocumentPosition`).
   - `useFocusTrap.ts:87-116` (`resolveInitialFocusTarget`) targets the first body form input (`input, select, textarea`) rather than header close/doc controls so the tab loop visits `Inputs -> Primary Submit -> Cancel -> Header Close -> First Input`.
   - `useFocusTrap.ts:177-195` yields `Escape` whenever `.kb-help-drawer`, `.kb-help-drawer-backdrop`, `.field-help-hint-popover`, or `.emoji-hint-popup` is mounted, enforcing layered dismissal.
   - `CreateProjectModal.tsx:427-443` renders footer actions in `Create Project` (primary submit) -> `Cancel` (secondary) DOM and visual order.
   - `rovingTablist.ts:10-43` implements `ArrowLeft`, `ArrowRight`, `Home`, and `End` navigation with roving `tabIndex={activeTab === ... ? 0 : -1}` in both `WorkspaceSettingsPage.tsx:864-970` and `ProjectSettingsPage.tsx:1419-1550`, safely activating `<button role="tab">` tabs without triggering unintended router navigation when arrowing onto `<Link role="tab">` items.

---

## 3. Visual, Contrast, & Responsive Screenshot Audit (All 5 PNGs)

1. **`desktop-tab-progression-light-1440x900.png` (`1440x900` Light):**
   - Modal renders cleanly centered over `--scrim-bg` with breathable vertical rhythm (`14px` form gap, `24px` card padding).
   - Both `?` help triggers (`Project Key` and `Agent-Safe Sequence Numbering`) align cleanly beside their labels without nesting.
   - Callout `[1]` verifies `Create Project` (`Primary Submit`) sits left of `Cancel` and receives keyboard focus first; callout `[2]` verifies header `✕` follows `Cancel` before wrapping back to `#create-project-name`.

2. **`desktop-tab-progression-dark-1440x900.png` (`1440x900` Dark):**
   - `[data-theme="dark"]` renders high-contrast surfaces (`#1f232b` raised card, `#16181d` input wells, `#f9fafb` labels/heading, `#9ca3af` `Cancel` text ~6.1:1 on `#1f232b`, `#ffffff` on `#2563eb` primary submit).
   - Focus ring on `Create Project` (`[1]`) and initial input spacing (`[2]`) remain sharp and well-proportioned with zero color washout.

3. **`desktop-f1-help-open-light-1440x900.png` (`1440x900` Light `F1` Help Popover):**
   - Pressing `F1` on `#create-project-identifier` (`[1]`) opens the `Project Key` `FieldHelpHint` region popover (`[2]`) cleanly anchored below the input with `VALID VALUES:` definition list and `More info ->` link (`--badge-fg` `#2563eb` on `#ffffff`, 5.17:1 WCAG AA).

4. **`tablet-768x1024.png` (`768x1024` Tablet Portrait):**
   - Centered dialog preserves generous side margins, zero clipping, crisp label alignment, and clear focus highlight on `Create Project` before `Cancel`.

5. **`mobile-390x844.png` (`390x844` Mobile):**
   - Modal scales gracefully inside `8px` scrim padding with `16px 14px` card padding; multi-line `Agent-Safe Sequence Numbering` checkbox label wraps cleanly alongside its trailing `?` trigger without horizontal overflow; both `Create Project` and `Cancel` buttons enforce `min-height: 44px` touch targets (`CreateProjectModal.css:228-231`).

---

## 4. Token, Build, & Test Evidence Check

- **Zero Inline JSX Style Props:** Popover coordinates in `FieldHelpHint.tsx:249-250` and `EmojiHint.tsx:116-117` use `useLayoutEffect` CSSOM updates; all component styling uses semantic classes in `FieldHelpHint.css`, `CreateProjectModal.css`, `auth.css`, and `ProjectSettingsPage.css` consuming `theme.css` tokens.
- **Automated Verification (`docs/qa/KAN-560/unit-test-results.txt` & `build-check.txt`):**
  - Vitest full suite: `300 passed (300)` test files, `4667 passed (4667)` tests; `98.89% Stmts | 95.36% Branch | 98.82% Funcs | 99.26% Lines` (`CreateProjectModal.tsx`, `ErrorHelpHint.tsx`, `LdapLoginForm.tsx`, `LocalAdminDisclosure.tsx` 100%; `EmojiHint.tsx` 99.16%; `FieldHelpHint.tsx` 97.48%; `useFocusTrap.ts` 97.11%; `rovingTablist.ts` 95.45%).
  - Playwright Chromium E2E (`e2e/form-tab-order.spec.ts`): `6 passed (35.2s)` across `desktop`, `tablet-portrait`, and `mobile`.
- **Static Checks:** `check_no_dashes` exit `0`, `pnpm typecheck` exit `0`, `pnpm lint` (`eslint . --max-warnings 0`) exit `0`, `pnpm build` (`771 modules transformed`, `built in 1.36s`) exit `0`.

---

## 5. Non-Blocking Polish Notes (Informational Only)

1. In `CreateProjectModal.css:115-118`, `.kb-create-project-input:focus` sets `outline: none` and relies on border color change; adopting `outline: 2px solid var(--focus-ring)` or a subtle focus shadow would strengthen focus visibility in low-vision modes (pre-existing pattern, non-blocking).
2. In `auth.css:603-608`, `@media (max-width: 767px), (pointer: coarse)` applies `min-height: 44px` to `.auth-input` but does not explicitly expand `.auth-toggle-visibility-btn` (`Show`/`Hide`) to a `44px` hit target on coarse pointers (safe to address in an auth touch-target polish pass).

---

Status: APPROVED
