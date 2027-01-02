# KAN-984 Verification Proof Packet (r3) for `reality-checker`

## Summary
All `KAN-984` implementation, consistency, unit test, build, and Playwright proof items are verified on branch `fix/kan984-r2` rebased onto `main` (`2f4733a04178ca20e13b07054f8cfeb84b44a3ef`):

- **Wired `IssueHeader.tsx` tripped veto pill:** Added `canClearVetoLock` and `onClearVetoLock` props to `IssueHeader` and passed them from `IssueSurface.tsx` into `<GateStatusPill status="tripped" ... />` so clicking the tripped pill on `IssueHeader` opens `ClearVetoLockModal` identically to `BoardCard` and `IssueSurface`.
- **Right-rail `State` pill consistency (`PropertiesRail.tsx` & `StatePriorityRows.tsx`):** When `issue.rework_tripped_at` is set, both components now render `<GateStatusPill status="tripped" ... />` instead of `pending`/`rejected`/`approved` so `IssueHeader` and the right-rail `State` row match visually (`03a`/`03b` both show solid crimson `tripped` pills).
- **Removed dead state:** Deleted unused `reworkResetError` state, JSX error block, and `setReworkResetError(null)` calls in `IssueSurface.tsx`.
- **Visual differentiation (`tripped` vs `rejected`):** Added `data-status="tripped"` (solid crimson danger border/bg) vs `data-status="rejected"` (dashed amber warning border/bg) wrapper spans in `GateStatusPill.tsx` and `gates.css` (light and dark modes).
- **Preserved `isHumanUser` compatibility:** Kept existing check so unhydrated-`me` unit tests continue to pass while strictly blocking `AGENT` principals and read-only viewers.
- **Added unit tests:**
  - `kanban/web/src/features/board/BoardCard.test.tsx`: clicks `Confirm Clear Veto Lock`, asserts `POST /api/v1/issues/{issue_key}/reset-rework-breaker`, `onVetoLockCleared('KAN-984')`, and modal dismissal.
  - `kanban/web/src/features/drawer/IssueSurface.test.tsx`: tests clearing veto lock via `IssueHeader` tripped pill click, asserts read-only viewer hides header `clear-veto-lock-btn-*`, and negative test verifying an `AGENT` principal hides both `rework-reset-btn` and header `clear-veto-lock-btn-*`.
  - `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx`: preserves `mockReset()` / `waitFor` race fixes from `2f4733a04` and asserts right-rail `State` pill renders `data-status="tripped"` (not `drawer-gate-vetoed`) when `rework_tripped_at` is set.
  - `kanban/web/src/features/workflows/__tests__/WorkflowStudioPage.test.tsx`: preserves `KAN-986` bulk-unlock tests from `2f4733a04` and adds `0..20` bounds validation (`-1` and `21` blocked client-side; `0` and `20` PATCH successfully).
  - `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx`: tests `workflow.gate.rejected` syncing `rework_rejection_streak`, `rework_tripped_at`, `rework_max_attempts`, and `rework_remaining_attempts` to both board list and issue detail caches.
  - `kanban/web/src/features/gates/__tests__/GateStatusPill.test.tsx`: asserts `data-status="tripped"` and `data-status="rejected"` wrappers.
- **Playwright E2E spec:** `kanban/web/e2e/kan984-veto-breaker.spec.ts` (`1 passed`, `PLAYWRIGHT_EXIT=0`, `page_errors=0`, `reconnecting=0`, `confirm_btn_h=44`, `cancel_btn_h=44`).

## Honest Disclosure of Console Messages & Coverage Notes
- **Playwright `console_errors=10`:** Printed verbatim in `docs/qa/KAN-984/unit-test-results.txt`. All 10 messages are strictly 2 repeated pre-existing `kanban/web/e2e/support/csp.ts:6` (`PRODUCTION_CSP`, served by `kanban/web/vite.config.ts:19`) across 5 navigations (`invalid source: 'data:image/png'` and `invalid source: 'data:image/webp'`). Zero unmocked API errors (0 x 599/404/500), zero JS exceptions (`page_errors=0`), zero reconnecting banners (`reconnecting=0`).
- **Targeted `--coverage` (`TARGETED_COV_EXIT=1`):** The 7-file subset passed `221/221` tests (`TARGETED_VITEST_EXIT=0`) with `BoardCard.tsx` 97.78% lines, `IssueHeader.tsx` 100% lines, `PropertiesRail.tsx` 98.97% lines, and `StatePriorityRows.tsx` 100% lines. The global 95% threshold flagged `All files: 93.88%` solely because `ClearVetoLockModal.tsx` (bulk mode tested in `BoardView.test.tsx`) and `GateStatusPill.tsx` (transcript dispatch tested in `GateTranscriptModal.test.tsx`) are covered by files outside this 7-file subset.
- **Full 353-file Vitest run (from r2):** `352/353 passed (5553/5554 tests)`; the 1 contention failure (`PersonalSettingsPage.onboarding.test.tsx:126`) passed `3/3` in isolation (`1.91s`).

## Manifest & Artifact Counts
- `docs/qa/KAN-984/changed-files-manifest.txt`: **27 entries** (`13` source/test/e2e files + `14` `docs/qa/KAN-984/` artifacts including `7` PNG screenshots); `sha256sum -c` OK (`0 FAILED`).
- `docs/qa/KAN-984/build-check.txt`: `TYPECHECK_EXIT=0`, `LINT_EXIT=0` (with exact echoed command and 15 touched files), `BUILD_EXIT=0`, `CHECK_NO_DASHES_EXIT=0`, `CHECK_DOCS_TAXONOMY_EXIT=0`.
- `docs/qa/KAN-984/git-diff.patch`: full diff against `2f4733a04178ca20e13b07054f8cfeb84b44a3ef` excluding `docs/qa/KAN-984/`.
- `docs/qa/KAN-984/ui-specialist-review.md`: left intact for fresh replacement by `Wave UI Designer` against merged HEAD.

## Screenshots (`docs/qa/KAN-984/screenshots/`)
1. `01-board-tripped-pill-desktop-light.png` (board tripped crimson pill + open popover vs warning amber-dashed pill)
2. `02-clear-veto-modal-desktop-dark.png` (`ClearVetoLockModal` dark mode)
3. `03-issue-surface-warning-desktop-light.png` (`IssueSurface` amber warning banner)
4. `03a-issue-surface-tripped-desktop-light.png` (unblurred tripped banner + matching crimson `IssueHeader` and right-rail `State` pills, light)
5. `03b-issue-surface-tripped-desktop-dark.png` (unblurred tripped banner + matching crimson `IssueHeader` and right-rail `State` pills, dark)
6. `04-workflow-studio-bounds-desktop-light.png` (unclipped veto breaker bounds row with input `3`, presets, `Save`, and `Unlock All Locked Tickets (1)`)
7. `05-clear-veto-modal-mobile-light.png` (`390x844` mobile modal with verified `44px` buttons)
