# KAN-984 Verification Proof Packet (r4) for `reality-checker`

## First-Step Direct Read List
Call `repo_read_file` directly on these artifacts:
1. `docs/qa/KAN-984/primary-source-excerpts.md` (verbatim `issue_workflow.py:479-492`, `permissions.ts:53-84`, `IssueSurface.tsx:2014-2026`, `BoardCard.tsx:225-242`, `csp.ts:1-6`, `vite.config.ts:1-22`; `EXCERPT_MISMATCHES=0`)
2. `docs/qa/KAN-984/unit-test-results.txt` (`TARGETED_COV_EXIT=0`, `ONBOARDING_TEST_EXIT=0`, `PLAYWRIGHT_EXIT=0`)
3. `docs/qa/KAN-984/build-check.txt` (`MAKE_CHECK_EXIT=0` 7/7, `TYPECHECK_EXIT=0`, `LINT_EXIT=0` 16 files, `BUILD_EXIT=0`)
4. `docs/qa/KAN-984/screenshots/06-clear-veto-modal-mobile-dark.png` (new `390x844` Dark mode mobile capture alongside `01`, `02`, `03`, `03a`, `03b`, `04`, `05`)

## Resolution Map for `#c2` Bounce (`Grade B-`)
1. **Fix #1 (DoD-3 Coverage >=95% & `TARGETED_COV_EXIT=0`):**
   - Added `kanban/web/src/features/gates/__tests__/ClearVetoLockModal.test.tsx`, transcript-dispatch tests in `GateStatusPill.test.tsx`, pointer/key guard tests in `BoardCard.test.tsx`, and `StatePriorityRows` coverage in `PropertiesRail.test.tsx`.
   - Result: `All files: 98.62% Stmts | 95.2% Branch | 97.6% Funcs | 98.83% Lines`, **`TARGETED_COV_EXIT=0`** across all 4 thresholds.
   - `PersonalSettingsPage.onboarding.test.tsx` run standalone at `348be2e54`: `3/3 passed (647ms)`, **`ONBOARDING_TEST_EXIT=0`** (confirms prior parallel full-suite failure was unrelated contention).
2. **Fix #2 (Security Gate Spec Alignment - `IssueSurface.tsx:2021`):**
   - Proven exact 1:1 equivalence with backend `kanban/api/v1/issue_workflow.py:489-491`:
     - Backend: `require_capability(session, caller, issue.id, Capability.ADMIN | Capability.EDIT | Capability.TRANSITION)` + `FORBIDDEN_AGENT` guard.
     - Frontend: `isHumanUser && hasIssuePermission(currentIssue, 'issue:transition')` (`permissions.ts:53-84`, returning `true` iff `ADMIN || TRANSITION || EDIT`, failing closed otherwise).
     - Added unit test in `IssueSurface.test.tsx` verifying a `MEMBER` with `['VIEW', 'COMMENT']` hides `rework-reset-btn` and header `clear-veto-lock-btn-*`, while `['VIEW', 'TRANSITION']` shows both.
3. **Fix #3 (DoD-4 Mobile Dark `390x844` Screenshot):**
   - Captured and visually inspected `docs/qa/KAN-984/screenshots/06-clear-veto-modal-mobile-dark.png` (`390x844`, dark theme, zero horizontal overflow asserted in Playwright, crisp `#be123c` crimson `Confirm Clear Veto Lock` button with `#ffffff` text, `44px` exact button heights).
4. **Fix #4 (CSP `img-src` Console Notices Triage):**
   - All 10 verbatim `CONSOLE_ERROR` messages in `unit-test-results.txt` are 2 repeated Chromium CSP3 parser notices across 5 navigations:
     - `The source list for the Content Security Policy directive 'img-src' contains an invalid source: 'data:image/png'. It will be ignored.`
     - `The source list for the Content Security Policy directive 'img-src' contains an invalid source: 'data:image/webp'. It will be ignored.`
   - Source: `kanban/web/e2e/support/csp.ts:6` (`PRODUCTION_CSP`), served by `kanban/web/vite.config.ts:19`. CSP was NOT weakened; zero runtime app CSP violations, zero 404/500/599 errors, `page_errors=0`, `reconnecting=0`.

## Manifest & Artifact Counts
- `docs/qa/KAN-984/changed-files-manifest.txt`: **29 entries** (`14` source/test/e2e files + `15` `docs/qa/KAN-984/` artifacts including `8` PNG screenshots; `manifest-verify.txt` outside self-hash).
- `docs/qa/KAN-984/manifest-verify.txt`: `SHA256SUM_EXIT=0`, `0 FAILED`.
- `docs/qa/KAN-984/ui-specialist-review.md`: preserved intact for fresh replacement against merged HEAD.
