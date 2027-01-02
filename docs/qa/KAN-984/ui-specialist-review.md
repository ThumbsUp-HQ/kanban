# UI/UX and RBAC Specialist Review: KAN-984

Reviewed Code Commit: 68435635c (Note: the immediately following chore(qa) commit modifies ONLY docs/qa/* proof files and zero production/test files; verified via git diff --stat 68435635c..HEAD -- ':!docs/qa/' being empty.)

## 1. Fail-Closed Human & Bitwise-AND Capability Parity - PASS
- `kanban/web/src/features/gates/types.ts:245-269` (`100%` coverage):
  - `isHydratedHumanPrincipal(me)` returns `false` when `me == null` (fixes unhydrated `cachedMe === undefined` fail-open) or when `principal_type`/`type`/`is_agent` indicates an agent.
  - `canResetReworkBreaker(capabilities)` enforces exact backend bitwise-AND mask (`Capability.ADMIN | Capability.EDIT | Capability.TRANSITION = 76`, `(caps & 76) === 76`): requires `Array.isArray(capabilities)` with `'ADMIN' && 'EDIT' && 'TRANSITION'`. Zero `issue_permissions` bypass and zero `?? ['EDIT', 'TRANSITION']` fallback.
- Wired identically across:
  - `kanban/web/src/features/drawer/IssueSurface.tsx:549, 1407, 2019`
  - `kanban/web/src/features/board/BoardCard.tsx:232-238`
  - `kanban/web/src/features/workflows/WorkflowStudioPage.tsx:117`
- Negative tests in `IssueSurface.test.tsx`, `BoardCard.test.tsx`, and `WorkflowStudioPage.test.tsx` verify `['VIEW','COMMENT']`, `['VIEW','TRANSITION']`, `['VIEW','COMMENT','EDIT','TRANSITION']` (no `ADMIN`), omitted `capabilities`, and unhydrated `qk.me()` all hide `rework-reset-btn` and `clear-veto-lock-btn-*`.

## 2. Test, Coverage & Build Evidence - PASS
- `docs/qa/KAN-984/unit-test-results.txt`: 8-file targeted Vitest `--coverage` reported `98.62%` stmts / `95.23%` branch / `97.63%` funcs / `98.84%` lines (`TARGETED_COV_EXIT=0`), `ONBOARDING_TEST_EXIT=0`, `PLAYWRIGHT_EXIT=0`.
- `docs/qa/KAN-984/build-check.txt`: `MAKE_CHECK_EXIT=0` (7/7), `TYPECHECK_EXIT=0`, scoped `eslint --max-warnings 0` (`LINT_EXIT=0`), `BUILD_EXIT=0`.

## 3. Visual Inspection & CSP Attribution - PASS
- All `8` PNGs under `docs/qa/KAN-984/screenshots/`:
  - `01-board-tripped-pill-desktop-light.png` - PASS
  - `02-clear-veto-modal-desktop-dark.png` - PASS
  - `03-issue-surface-warning-desktop-light.png` - PASS
  - `03a-issue-surface-tripped-desktop-light.png` - PASS
  - `03b-issue-surface-tripped-desktop-dark.png` - PASS
  - `04-workflow-studio-bounds-desktop-light.png` - PASS
  - `05-clear-veto-modal-mobile-light.png` - PASS (`390x844`, `44px` buttons, zero overflow)
  - `06-clear-veto-modal-mobile-dark.png` - PASS (`390x844`, `#be123c` confirm button, `44px` buttons, zero overflow)
- Verbatim console notices trace strictly to test-harness `kanban/web/e2e/support/csp.ts:6` (`PRODUCTION_CSP`, served by `kanban/web/vite.config.ts:19`): `invalid source: 'data:image/png'` and `invalid source: 'data:image/webp'`. Zero runtime app CSP violations, `page_errors=0`, `reconnecting=0`.
- `docs/qa/KAN-984/changed-files-manifest.txt` (`32` entries) and `manifest-verify.txt` (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).

Verdict: APPROVED
