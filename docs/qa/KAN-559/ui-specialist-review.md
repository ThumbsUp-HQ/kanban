# UI Specialist Gate Review - KAN-559

**Ticket:** `KAN-559` - `[KB-MODAL-BACKDROP-PRESS-RELEASE]`
**Reviewer Role:** UI Designer (`.agents/agents/ui-designer.md`)
**Review Mode:** Read-Only Interaction Ergonomics, Theme Parity, Accessibility, and Visual Evidence Audit

## 1. Artifacts Inspected

- `kanban/web/src/hooks/useBackdropDismiss.ts`
- `kanban/web/src/hooks/useOutsideClickDismiss.ts`
- `kanban/web/src/features/projects/CreateProjectModal.tsx`
- `kanban/web/src/features/admin-auth/AuthCardEditorDrawer.tsx`
- `kanban/web/src/features/views/QuickCreateIssueModal.tsx`
- `kanban/web/src/app/Topbar.tsx`
- `kanban/web/e2e/app/backdrop-press-release.spec.ts`
- `docs/qa/KAN-559/changed-files-manifest.txt`
- `docs/qa/KAN-559/unit-test-results.txt`
- `docs/qa/KAN-559/build-check.txt`
- All 5 Playwright screenshots under `docs/qa/KAN-559/screenshots/`:
  - `desktop-sloppy-drag-retained-light-1440x900.png`
  - `desktop-sloppy-drag-retained-dark-1440x900.png`
  - `desktop-clean-outside-dismissed-light-1440x900.png`
  - `tablet-768x1024.png`
  - `mobile-390x844.png`

## 2. Interaction Ergonomics & Hook Architecture

- **`useBackdropDismiss.ts`:**
  - Implements a deterministic 3-state press-and-release state machine (`'idle' | 'backdrop' | 'non-backdrop'`) combining capture-phase `document` pointer/mouse listeners and React backdrop handlers (`onPointerDown`, `onMouseDown`, `onPointerUp`, `onMouseUp`, `onClick`).
  - Requires primary-button (`button === 0`) press start and release strictly on the backdrop element (`e.target === activeBackdrop` / `e.currentTarget`) before invoking `onDismiss`, eliminating accidental modal closure when users drag-select text inside an input and release over the scrim.
  - Resets transient state via `pointercancel`, `window.blur`, and `setTimeout(..., 0)` after release so a rejected drag never leaves a sticky state blocking the next clean backdrop click.
  - Preserves synthetic/keyboard `click` activation (`origin === 'idle' && e.detail === 0`) and supports overlay-stacking and submission guards via `shouldDismiss` and `isTopLevelOverlayOpen()`.
- **`useOutsideClickDismiss.ts`:**
  - Enforces matching primary-button press start and press release outside `refs` and `excludeRefs` on connected DOM nodes (`target instanceof Node && target.isConnected`) before calling `onDismiss`, protecting popovers and menus from drag-release dismissal and mid-click unmounted target false positives.

## 3. Representative Adopted Modals, Drawers & Popovers

- **`CreateProjectModal.tsx`:** Wires `useBackdropDismiss(handleClose, { enabled: isOpen, shouldDismiss: () => !isSubmitting && !isTopLevelOverlayOpen() })` onto `.kb-create-project-scrim`, preserving `Escape` dismissal, close button (`aria-label="Close create project modal"`), and `[Cancel]` / `[Create Project]` footer cadence.
- **`AuthCardEditorDrawer.tsx`:** Wires `useBackdropDismiss(onClose, { enabled: isOpen, shouldDismiss: () => !isSubmitting && !isTopLevelOverlayOpen() })` onto `.auth-drawer-backdrop` while retaining focus trapping, `Escape` handling, and `onClick={(e) => { e.stopPropagation(); }}` on `.auth-editor-drawer`.
- **`QuickCreateIssueModal.tsx`:** Uses separate `mainBackdropProps` and `postCreateBackdropProps` bound to `modalContainerRef`, composing refs cleanly while guarding `!isSubmitting && !isTopLevelOverlayOpen()` and yielding to `HelpDrawer`.
- **`Topbar.tsx`:** Replaces manual outside-click listeners on the avatar menu with `useOutsideClickDismiss({ isOpen: avatarMenuOpen, refs: [avatarRef], onDismiss: () => { setAvatarMenuOpen(false); }, shouldIgnoreTarget: () => isTopLevelOverlayOpen() })`, preserving `ArrowDown`/`ArrowUp`/`Home`/`End`/`Escape` menu keyboard navigation and focus restoration to `avatarButtonRef`.

## 4. Visual & Responsive Evidence Inspection (5 Screenshots)

- **`desktop-sloppy-drag-retained-light-1440x900.png` (Light, `1440x900`):**
  - `CreateProjectModal` stays open after a real Chromium pointer drag from `#create-project-name` onto the scrim, with the blue text selection highlight intact inside `"Sloppy Highlight Security Project"`. Spacing, typography, borders, and `[Cancel]` / `[Create Project]` buttons render cleanly.
- **`desktop-sloppy-drag-retained-dark-1440x900.png` (Dark, `1440x900`):**
  - Dark theme tokens render with high contrast across the modal surface, input fields, highlighted selection, `Cancel` button, and `Create Project` primary CTA, with zero light-mode bleed.
- **`desktop-clean-outside-dismissed-light-1440x900.png` (Light, `1440x900`):**
  - Clean press+release on the scrim immediately after the rejected drag dismisses `CreateProjectModal` completely, restoring the clean workspace and topbar with no residual scrim or overlay lock.
- **`tablet-768x1024.png` (Light, `768x1024`):**
  - Modal centers cleanly inside the tablet viewport with balanced side margins, preserved input selection highlight, and legible controls.
- **`mobile-390x844.png` (Light, `390x844`):**
  - Modal fits the mobile viewport cleanly without horizontal overflow, retains the highlighted input text after drag-to-scrim release, and displays crisp, unclipped `[Cancel]` and `[Create Project]` buttons.

## 5. Accessibility, Test & Build Verification

- **Accessibility:**
  - Modals and drawers retain `role="dialog"`, `aria-modal="true"`, explicit labels/titles, `Escape` dismissal, focus trapping/restoration, and keyboard-accessible close/cancel buttons.
  - Topbar avatar menu preserves `role="menu"`, `menuitem`/`menuitemradio` semantics, `aria-checked`, and arrow-key navigation.
- **Automated Tests (`docs/qa/KAN-559/unit-test-results.txt`):**
  - Hook coverage: `useOutsideClickDismiss.test.tsx` (`8` tests) + `useBackdropDismiss.test.tsx` (`12` tests) passed `20/20` with `100%` Statements, `100%` Branches, `100%` Functions, and `100%` Lines.
  - Targeted Vitest suite: `56` test files, `1212/1212` tests passed.
  - Playwright Chromium E2E (`e2e/app/backdrop-press-release.spec.ts`): `6/6` tests passed across `desktop`, `tablet-portrait`, and `mobile` covering both `CreateProjectModal` and `CommandPalette`.
- **Build & Static Checks (`docs/qa/KAN-559/build-check.txt`):**
  - `uv run python -m scripts.check_no_dashes --all`, `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`), `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`), and `pnpm --dir kanban/web build` (`tsc -b && vite build`, `769` modules) all completed with zero errors/warnings.

Verdict: APPROVED
