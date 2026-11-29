# KAN-559 Reality Checker Report

- **Ticket**: `KAN-559` - `[KB-MODAL-BACKDROP-PRESS-RELEASE] Dismiss Modals, Drawers & Popovers Only When Both Press and Release Occur Outside Active Window (Fix Sloppy-Highlight Dismiss)`
- **Reality Checker Verdict**: **Grade: A** | **Status: READY**
- **Audit Mode**: Passive Clean-Room Forensic Audit (read-only)
- **Worktree**: `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-A-Engineer-for-KAN-559-Backdrop-Press-Release-self-ce532c6f`

## Reality Check Validation

Inspected the new press-and-release dismissal hooks, representative adopted modals/drawers/popovers across Categories A, B, C, D, and F, Playwright E2E spec, test/build logs, UI specialist review, and all 5 annotated Playwright screenshots:

1. **Shared 3-State Backdrop Hook (`kanban/web/src/hooks/useBackdropDismiss.ts`, lines 1-242):**
   - Verified 3-state origin tracking (`'idle' | 'backdrop' | 'non-backdrop'`) combining capture-phase `document` listeners (`pointerdown`, `mousedown`, `pointerup`, `mouseup`, `pointercancel`) + `window.blur` + React backdrop handlers.
   - Verified `'backdrop'` is set only when primary-button (`e.button === 0`) press starts strictly on the active backdrop (`e.target === activeBackdrop` / `e.currentTarget`), downgraded to `'non-backdrop'` if release lands anywhere else (`e.target !== activeBackdrop`), reset synchronously on `onClick` and deferred via `setTimeout(..., 0)` so rejected drags never leave sticky state, and preserves keyboard/synthetic `click` activation (`origin === 'idle' && e.detail === 0`) while honoring `enabled` and `shouldDismiss`.
   - Verified overlay helpers `isTopLevelOverlayOpen()` and `isTargetInsideTopLevelOverlay()` guard `.kb-help-drawer`, `.kb-help-drawer-backdrop`, `.field-help-hint-popover`, and `.emoji-hint-popup`.

2. **Shared Outside-Click Hook (`kanban/web/src/hooks/useOutsideClickDismiss.ts`, lines 1-122):**
   - Verified capture-phase primary-button (`button === 0`) press-start and press-release enforcement outside all `refs` and `excludeRefs` on connected DOM nodes (`target instanceof Node && target.isConnected`), plus `pointercancel` and `window.blur` cleanup, preventing dismissal on sloppy drags or mid-click unmounted targets.

3. **Surface Adoption & Ref Composition (`CreateProjectModal.tsx`, `AuthCardEditorDrawer.tsx`, `QuickCreateIssueModal.tsx`, `Topbar.tsx`, `Sidebar.tsx`, `DocsCenterPage.tsx`, and manifest):**
   - Verified `CreateProjectModal.tsx` (lines 270-275), `AuthCardEditorDrawer.tsx` (lines 778-786), `QuickCreateIssueModal.tsx` (lines 208-218, 417-421 composing `modalContainerRef` + `postCreateBackdropProps.ref`), `Sidebar.tsx` (lines 649-652), and `DocsCenterPage.tsx` (lines 154-171, 408-413) wire `useBackdropDismiss` / `useOutsideClickDismiss` while preserving `shouldDismiss` guards (`!isSubmitting && !isTopLevelOverlayOpen()`).
   - Verified `Topbar.tsx` (lines 146-153) replaces raw `mousedown` listeners on the avatar menu with `useOutsideClickDismiss`.
   - Verified `changed-files-manifest.txt` enumerates adoption across all 74 modified/added files spanning Category A, B, C, D, and F surfaces (`CommandPalette`, `ShortcutsCheatSheetModal`, `MediaLightbox`, `DocsMobileDiagramViewer`, `OAuthClientGovernanceStudio`, `ReportExportModal`, `ReportTemplateStudioModal`, `AvatarCropModal`, `AvatarLightboxModal`, `ConnectOAuthAppModal`, `McpAccessStudio`, `McpConfigSnippetModal`, `CsvImportExportModal`, `SaveViewModal`, `AiProviderEditorDrawer`, `AiStudioPage`, `HardWipOverrideModal`, `DeleteBlastRadiusModal`, `MakeCopyDialog`, `StickyPromotePreviewModal`, `AttachHookDialog`, `DefaultWorkflowHooksStudio`, `DryRunDrawer`, `AccessInspectorPopover`, `ManageAccessModal`, `LinkAuditorStudio`, `HelpDrawer`, `DocsWorkspaceView`, `StandaloneStatusPanel`, `QuickFieldPopover`, `TouchReorderPopover`, `CreateWorkspaceModal`, `NotificationsBell`, `StateFilterPopover`, `IssueOverflowMenu`, `LinkGraphAction`, `AssigneesRow`).

4. **Real Chromium E2E & Annotated Screenshots (`kanban/web/e2e/app/backdrop-press-release.spec.ts`, `docs/qa/KAN-559/screenshots/`):**
   - Verified `backdrop-press-release.spec.ts` drives real `page.mouse.down()` inside `#create-project-name` and `CommandPalette` search input, `page.mouse.move(..., { steps: 6 })` across text onto the scrim, `page.mouse.up()`, asserts dialog visibility and preserved selection (`sel.end > sel.start`), and verifies subsequent `page.mouse.click(...)` dismisses cleanly.
   - Visually verified all 5 screenshots (`desktop-sloppy-drag-retained-light-1440x900.png`, `desktop-sloppy-drag-retained-dark-1440x900.png`, `desktop-clean-outside-dismissed-light-1440x900.png`, `tablet-768x1024.png`, `mobile-390x844.png`): modal stays centered and open with blue text selection preserved in light and dark themes across desktop, tablet, and mobile, and closes cleanly on outside press-release with no residual scrim.

## QA, Test, Build & Specialist Gate Evidence

- `docs/qa/KAN-559/unit-test-results.txt`:
  - Hook coverage run: `useOutsideClickDismiss.test.tsx` (`8` tests) + `useBackdropDismiss.test.tsx` (`12` tests) passed `20/20` with **100% Statements, 100% Branches, 100% Functions, 100% Lines** on both `useBackdropDismiss.ts` and `useOutsideClickDismiss.ts`.
  - Targeted Vitest suite: `56 passed (56)` test files, `1212 passed (1212)` tests (including `CreateProjectModal.test.tsx`, `AuthCardEditorDrawer.test.tsx`, `QuickCreateIssueModal.test.tsx`, `MakeCopyDialog.test.tsx`, `ConnectOAuthAppModal.test.tsx`).
  - Playwright Chromium E2E: `6 passed (6)` across `desktop`, `tablet-portrait`, and `mobile`.
- `docs/qa/KAN-559/build-check.txt`: `scripts.check_no_dashes --all`, `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`), `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`), and `pnpm --dir kanban/web build` (`tsc -b && vite build`, `769` modules) all exited `0`.
- `docs/qa/KAN-559/ui-specialist-review.md`: `Verdict: APPROVED` by `ui-designer`.
- `docs/qa/KAN-559/api-specialist-review.md`: `N/A - Pure Frontend Pointer Press-Release Dismissal`.
- Non-blocking note: `docs/qa/KAN-559/changed-files-manifest.txt` was generated prior to adding `docs/qa/KAN-559/ui-specialist-review.md`; this is purely manifest bookkeeping and does not affect implementation, tests, or specialist sign-off.

## Realistic Quality Certification

- **Overall Quality Rating**: `A`
- **Design Implementation Level**: `Good` (100% V8 hook coverage, comprehensive modal/drawer/popover rollout, real Chromium pointer-drag E2E + 5-capture visual proof)
- **Production Readiness**: `READY`
