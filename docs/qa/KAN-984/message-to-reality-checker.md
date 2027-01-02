# KAN-984 Verification Proof Packet (r2) for `reality-checker`

## Summary
Remediated all `KAN-984` pre-screen findings on branch `fix/kan984-r2` rooted at `main` (`458811a16b1b07657126d91d6a87a3e24840cdae`):

- **Wired `IssueHeader.tsx` tripped veto pill:** Added `canClearVetoLock` and `onClearVetoLock` props to `IssueHeader` and passed them from `IssueSurface.tsx` into `<GateStatusPill status="tripped" ... />` so clicking the tripped pill on `IssueHeader` opens `ClearVetoLockModal` identically to `BoardCard` and `IssueSurface`.
- **Removed dead state:** Deleted unused `reworkResetError` state, JSX error block, and `setReworkResetError(null)` calls in `IssueSurface.tsx`.
- **Visual differentiation (`tripped` vs `rejected`):** Added `data-status="tripped"` and `data-status="rejected"` wrapper spans in `GateStatusPill.tsx` with distinct CSS styling in `gates.css` (solid crimson danger pill for locked `tripped` vs dashed amber warning pill for non-locked `rejected`) in both light and dark themes.
- **Preserved `isHumanUser` compatibility:** Confirmed existing unit tests (`IssueSurface.test.tsx`, `BoardCard.test.tsx`, `WorkflowStudioPage.test.tsx`) render without pre-populating `qk.me()`, so the fail-open-on-unhydrated-me behavior was preserved to avoid regressions while strictly gating out `AGENT` principals and read-only viewers.
- **Added unit tests:**
  - `kanban/web/src/features/board/BoardCard.test.tsx`: clicks `Confirm Clear Veto Lock`, asserts `POST /api/v1/issues/{issue_key}/reset-rework-breaker`, `onVetoLockCleared('KAN-984')`, and modal dismissal.
  - `kanban/web/src/features/drawer/IssueSurface.test.tsx`: tests clearing the veto lock via the `IssueHeader` tripped pill click, asserts read-only viewer hides header `clear-veto-lock-btn-*`, and adds negative test verifying an `AGENT` principal hides both `rework-reset-btn` and header `clear-veto-lock-btn-*`.
  - `kanban/web/src/features/workflows/__tests__/WorkflowStudioPage.test.tsx`: tests `0..20` bounds validation (`-1` and `21` blocked client-side with error; `0` and `20` PATCH successfully).
  - `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx`: tests `workflow.gate.rejected` syncing `rework_rejection_streak`, `rework_tripped_at`, `rework_max_attempts`, and `rework_remaining_attempts` to both board list and issue detail caches.
  - `kanban/web/src/features/gates/__tests__/GateStatusPill.test.tsx`: asserts `data-status="tripped"` and `data-status="rejected"` wrappers.
- **Added Playwright E2E spec:** `kanban/web/e2e/kan984-veto-breaker.spec.ts` verifying pill isolation, human-only guard, `>=44px` mobile touch targets (`confirm_btn_h=44`, `cancel_btn_h=44`), `page_errors=0`, `reconnecting=0`, and capturing 7 light/dark desktop/mobile screenshots (`PLAYWRIGHT_EXIT=0`).

## Primary Source Files
- `kanban/web/src/features/drawer/IssueHeader.tsx`
- `kanban/web/src/features/drawer/IssueSurface.tsx`
- `kanban/web/src/features/gates/GateStatusPill.tsx`
- `kanban/web/src/features/gates/gates.css`

## Test & Verification Artifacts
- `docs/qa/KAN-984/unit-test-results.txt`: targeted KAN-984 Vitest `--coverage` (`BoardCard.tsx` 97.78% lines, `IssueHeader.tsx` 100% lines), full 353-file suite summary (`352/353 passed`, `PersonalSettingsPage.onboarding.test.tsx` `3/3` in isolation), and raw Playwright E2E output (`PLAYWRIGHT_EXIT=0`, `page_errors=0`, `reconnecting=0`, `confirm_btn_h=44`, `cancel_btn_h=44`).
- `docs/qa/KAN-984/build-check.txt`: `TYPECHECK_EXIT=0`, `LINT_EXIT=0` (0 warnings, 0 errors across touched files), `BUILD_EXIT=0`, `CHECK_NO_DASHES_EXIT=0`, `CHECK_DOCS_TAXONOMY_EXIT=0`.
- `docs/qa/KAN-984/git-diff.patch`: diff against `458811a16b1b07657126d91d6a87a3e24840cdae`.
- `docs/qa/KAN-984/changed-files-manifest.txt`: SHA-256 manifest covering all modified source, test, and QA files (`sha256sum -c` OK, `0 FAILED`).
- `docs/qa/KAN-984/screenshots/`:
  - `01-board-tripped-pill-desktop-light.png`
  - `02-clear-veto-modal-desktop-dark.png`
  - `03-issue-surface-warning-desktop-light.png`
  - `03a-issue-surface-tripped-desktop-light.png`
  - `03b-issue-surface-tripped-desktop-dark.png`
  - `04-workflow-studio-bounds-desktop-light.png`
  - `05-clear-veto-modal-mobile-light.png`
- `docs/qa/KAN-984/ui-specialist-review.md`: left intact for fresh replacement by `Wave UI Designer` against merged HEAD.
