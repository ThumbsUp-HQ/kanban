# Verification Packet for Reality Checker - KAN-559 (`[KB-MODAL-BACKDROP-PRESS-RELEASE]`)

## Summary of Changes
- Implemented shared 3-state press-and-release backdrop hook `kanban/web/src/hooks/useBackdropDismiss.ts` (`'idle' | 'backdrop' | 'non-backdrop'`) across capture-phase `document` pointer/mouse events and React backdrop handlers (`onPointerDown`, `onMouseDown`, `onPointerUp`, `onMouseUp`, `onClick`), with primary-button (`button === 0`) enforcement, `pointercancel`/`window.blur`/timer sticky-state reset, overlay stacking guard (`isTopLevelOverlayOpen`), and `!submitting` preservation.
- Implemented shared press-and-release outside-click hook `kanban/web/src/hooks/useOutsideClickDismiss.ts` requiring both primary-button press start and press release outside all `refs`/`excludeRefs` on connected DOM nodes (`target.isConnected`), preventing false dismissal from sloppy drags or mid-click unmounted menu items.
- Adopted both hooks across all inventoried Category A, B, C, D, and F modal, drawer, and popover surfaces (`CreateProjectModal`, `CommandPalette`, `ShortcutsCheatSheetModal`, `MediaLightbox`, `DocsMobileDiagramViewer`, `OAuthClientGovernanceStudio`, `ReportExportModal`, `ReportTemplateStudioModal`, `AvatarCropModal`, `AvatarLightboxModal`, `ConnectOAuthAppModal`, `McpAccessStudio`, `McpConfigSnippetModal`, `CsvImportExportModal`, `QuickCreateIssueModal`, `SaveViewModal`, `AiProviderEditorDrawer`, `AiStudioPage`, `AuthCardEditorDrawer`, `HardWipOverrideModal`, `DeleteBlastRadiusModal`, `MakeCopyDialog`, `StickyPromotePreviewModal`, `AttachHookDialog`, `DefaultWorkflowHooksStudio`, `DryRunDrawer`, `Sidebar`, `AccessInspectorPopover`, `ManageAccessModal`, `LinkAuditorStudio`, `DocsCenterPage`, `HelpDrawer`, `DocsWorkspaceView`, `StandaloneStatusPanel`, `QuickFieldPopover`, `TouchReorderPopover`, `CreateWorkspaceModal`, `Topbar`, `NotificationsBell`, `StateFilterPopover`, `IssueOverflowMenu`, `LinkGraphAction`, `AssigneesRow`).
- Added unit tests (`useBackdropDismiss.test.tsx`, `useOutsideClickDismiss.test.tsx`) achieving 100% statement/branch/function/line coverage, added regression tests in `CreateProjectModal.test.tsx`, `AuthCardEditorDrawer.test.tsx`, `QuickCreateIssueModal.test.tsx`, `MakeCopyDialog.test.tsx`, and `ConnectOAuthAppModal.test.tsx`, and updated press-only outside-click assertions in existing Vitest tests to dispatch matching press-and-release pairs.
- Added real Chromium Playwright E2E spec (`kanban/web/e2e/app/backdrop-press-release.spec.ts`) verifying drag-selection from input onto backdrop preserves modal and highlighted text, and subsequent clean backdrop click closes cleanly.

## Proof Artifacts in `docs/qa/KAN-559/`
- `unit-test-results.txt`: Hook coverage (100% across both hooks, 20/20 tests), 56 targeted Vitest test files (1212/1212 tests passing), and real Chromium Playwright E2E run across `desktop`, `tablet-portrait`, and `mobile` (6/6 tests passing).
- `build-check.txt`: `uv run python -m scripts.check_no_dashes --all`, `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`), and `pnpm --dir kanban/web build` all exiting `0`.
- `screenshots/desktop-sloppy-drag-retained-light-1440x900.png`
- `screenshots/desktop-sloppy-drag-retained-dark-1440x900.png`
- `screenshots/desktop-clean-outside-dismissed-light-1440x900.png`
- `screenshots/tablet-768x1024.png`
- `screenshots/mobile-390x844.png`
- `api-specialist-review.md`
- `changed-files-manifest.txt`
- `git-diff.patch`
