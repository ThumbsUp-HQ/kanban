# KAN-984 Verification Proof Packet for `reality-checker`

## Summary
Implemented `[KB-VETO-BREAKER-02]` (strictly frontend, zero backend edits) on branch `feat/KAN-984` rooted at local `main` (`8b8f9654a`).

- Added `status="tripped"` danger pill (`Veto Lock Active`) and amber countdown warning in `GateStatusPill.tsx` with exact singular/plural copy from `KAN-983`.
- Synced `rework_rejection_streak`, `rework_tripped_at`, `rework_max_attempts`, and `rework_remaining_attempts` live on `workflow.gate.rejected` and `issue.updated` events in `useGateRealtimeSync.ts`.
- Added `ClearVetoLockModal.tsx` (`z-index: 10100`, focus trap, `Escape` cancel, 500-char audit note textarea, `Confirm Clear Veto Lock` initially focused, `mode?: 'single' | 'bulk'` extension hook for `KAN-986`, real error alerts via `role="alert"`).
- Wired `BoardCard.tsx` with stop-propagation guards so tripped pill/popover/modal interactions never open the peek drawer, and gated `Clear Veto Lock` on authorized human users (`isHumanUser && canTransition`).
- Wired `IssueHeader.tsx` and `IssueSurface.tsx` (both drawer and split layouts) with `ClearVetoLockModal` and `.surface__rework-tripped-banner` / `.surface__rework-warning-banner`, removing silent `catch {}`.
- Added customizable `0..20` veto breaker bounds UI in `WorkflowStudioPage.tsx`, `ProjectSettingsPage.tsx`, `AttachHookDialog.tsx`, and `DefaultWorkflowHooksStudio.tsx` with zero inline styles and WCAG AA light/dark contrast.

## Turn-1 Primary Source Files
- `kanban/web/src/features/gates/types.ts`
- `kanban/web/src/features/gates/GateStatusPill.tsx`
- `kanban/web/src/features/gates/ClearVetoLockModal.tsx`
- `kanban/web/src/features/gates/gates.css`
- `kanban/web/src/features/gates/useGateRealtimeSync.ts`
- `kanban/web/src/features/gates/index.ts`
- `kanban/web/src/features/board/boardApi.ts`
- `kanban/web/src/features/board/BoardCard.tsx`
- `kanban/web/src/features/drawer/slots.tsx`
- `kanban/web/src/features/drawer/IssueHeader.tsx`
- `kanban/web/src/features/drawer/IssueSurface.tsx`
- `kanban/web/src/features/drawer/IssueSurface.css`
- `kanban/web/src/features/workflows/api.ts`
- `kanban/web/src/features/workflows/WorkflowStudioPage.tsx`
- `kanban/web/src/features/workflows/AttachHookDialog.tsx`
- `kanban/web/src/features/workflows/DefaultWorkflowHooksStudio.tsx`
- `kanban/web/src/features/settings/ProjectSettingsPage.tsx`

## Test & Verification Artifacts
- `docs/qa/KAN-984/unit-test-results.txt`: 8 test files passed, 186 tests passed (`EXIT=0`).
- `docs/qa/KAN-984/build-check.txt`: `TYPECHECK_EXIT=0`, `BUILD_EXIT=0`, `LINT_EXIT=0` (0 warnings, 0 errors across touched files).
- `docs/qa/KAN-984/git-diff.patch`: Full commit-scoped diff against `8b8f9654a`.
- `docs/qa/KAN-984/primary-source-excerpts.md`: Focused contract and behavior excerpts.
- `docs/qa/KAN-984/api-specialist-review.md`: `N/A - UI-Only Ticket`.
- `docs/qa/KAN-984/screenshots/`:
  - `01-board-tripped-pill-desktop-light.png`
  - `02-clear-veto-modal-desktop-dark.png` (verified `#be123c` crimson background with `#ffffff` text after dark-mode WCAG contrast fix)
  - `03-issue-surface-warning-desktop-light.png`
  - `04-workflow-studio-bounds-desktop-light.png`
  - `05-clear-veto-modal-mobile-light.png`
- Pending: `docs/qa/KAN-984/ui-specialist-review.md` (to be produced by `ui-designer` / `ux-architect` review gate).

## Note on Visual Capture Environment
Screenshots were captured against the production Vite bundle served locally with mocked API endpoints and WebSocket stubbed open; the passive `Offline` toast chip visible in the bottom-left corner of the shell originates from the local static harness lacking a live backend WebSocket server.
