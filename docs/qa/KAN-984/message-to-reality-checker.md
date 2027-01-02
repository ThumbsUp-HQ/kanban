# KAN-984 Verification Proof Packet (r5) for `reality-checker`

## First-Step Direct Read List
Call `repo_read_file` directly on these artifacts:
1. `docs/qa/KAN-984/primary-source-excerpts.md` (verbatim `issue_workflow.py:479-492`, `permissions.py:210-255`, `primitives.py:55-68`, `gates/types.ts:236-269`, `IssueSurface.tsx:547-553,2012-2024`, `BoardCard.tsx:225-240`, `WorkflowStudioPage.tsx:110-120`, `csp.ts:1-6`, `vite.config.ts:1-22`; `EXCERPT_MISMATCHES=0`)
2. `docs/qa/KAN-984/unit-test-results.txt` (`TARGETED_COV_EXIT=0`, `ONBOARDING_TEST_EXIT=0`, `PLAYWRIGHT_EXIT=0`)
3. `docs/qa/KAN-984/build-check.txt` (`MAKE_CHECK_EXIT=0` 7/7, `TYPECHECK_EXIT=0`, `LINT_EXIT=0` 17 files, `BUILD_EXIT=0`)
4. `docs/qa/KAN-984/screenshots/06-clear-veto-modal-mobile-dark.png` (`390x844` Dark mode mobile capture alongside `01`, `02`, `03`, `03a`, `03b`, `04`, `05`)

## Critical Security Alignment Fix (r5)

- **CI-1684 ESLint-only note:** `kanban/web/e2e/kan984-veto-breaker.spec.ts` received a lint-only update at merge `7a913ef76` (block-body arrow wrappers for `no-confusing-void-expression` and `String(...)` wrappers for `restrict-template-expressions`; zero behavioral change). Manifest and `manifest-verify.txt` refreshed to match.
- **Backend RBAC reality (`issue_workflow.py:489-491`, `permissions.py:227`, `primitives.py:55-68`):**
  Python `IntFlag` `|` constructs a **required bitmask** (`required = Capability.ADMIN | Capability.EDIT | Capability.TRANSITION = 76`), enforced via `if (caps & required) != required: raise ProblemException("INSUFFICIENT_CAPABILITY", 403)`. Every single bit (`ADMIN && EDIT && TRANSITION`) is required - NOT any single bit.
- **Shared fail-closed frontend helpers (`kanban/web/src/features/gates/types.ts:236-269`):**
  - `isHydratedHumanPrincipal(me)`: returns `false` when `me == null` (fixes prior unhydrated `cachedMe === undefined` fail-open!) and when `principal_type`, `type`, or `is_agent` indicates an agent.
  - `canResetReworkBreaker(capabilities)`: returns `true` iff `Array.isArray(capabilities) && capabilities.includes('ADMIN') && capabilities.includes('EDIT') && capabilities.includes('TRANSITION')`. No `issue_permissions` bypass, no `?? ['EDIT', 'TRANSITION']` fallback.
- **Wired everywhere:** `IssueSurface.tsx` (both banner `:1407` and `IssueHeader` `:2019`), `BoardCard.tsx` (`:232-238`), and `WorkflowStudioPage.tsx` (`:117`).
- **Tests:**
  - `IssueSurface.test.tsx`: verifies `['VIEW', 'COMMENT']`, `['VIEW', 'TRANSITION']`, `['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']` (MEMBER without `ADMIN`), and unhydrated `qk.me()` (`undefined`) all **HIDE** `rework-reset-btn` and header `clear-veto-lock-btn-*`; hydrated human with `['VIEW', 'EDIT', 'TRANSITION', 'ADMIN']` **SHOWS** both.
  - `BoardCard.test.tsx`: verifies `['VIEW', 'EDIT', 'TRANSITION']` (no `ADMIN`), omitted `capabilities`, and unhydrated `cachedMe` all **HIDE** `clear-veto-lock-btn-KAN-984`; human with `ADMIN + EDIT + TRANSITION` **SHOWS** it.
  - `WorkflowStudioPage.test.tsx`: populates hydrated human `qk.me()` in admin bulk-unlock tests.
  - `kan984-veto-breaker.spec.ts`: populates `'ADMIN'` in `KAN-984` human-admin E2E mock capabilities.

## Coverage, Build & CSP Notes
- **8-file targeted Vitest `--coverage`:** `All files: 98.62% Stmts | 95.23% Branch | 97.63% Funcs | 98.84% Lines`, **`TARGETED_COV_EXIT=0`** (`gates/types.ts` 100%, `StatePriorityRows.tsx` 100%, `IssueHeader.tsx` 100%, `PropertiesRail.tsx` 98.97%, `ClearVetoLockModal.tsx` 98.75%, `GateStatusPill.tsx` 100% lines, `BoardCard.tsx` 97.77%).
- **`PersonalSettingsPage.onboarding.test.tsx` standalone:** `3/3 passed (671ms)`, **`ONBOARDING_TEST_EXIT=0`**.
- **Playwright `console_errors=10`:** Printed verbatim in `unit-test-results.txt`. All 10 are 2 repeated Chromium CSP3 parser notices across 5 navigations (`invalid source: 'data:image/png'` and `invalid source: 'data:image/webp'`) from test-harness `kanban/web/e2e/support/csp.ts:6` (`PRODUCTION_CSP`, served by `kanban/web/vite.config.ts:19`). CSP was NOT weakened; zero runtime app CSP violations, zero 404/500/599 errors, `page_errors=0`, `reconnecting=0`.
- **Clean `build-check.txt`:** `MAKE_CHECK_EXIT=0` (7/7), `TYPECHECK_EXIT=0`, `LINT_EXIT=0` (17 files, 0 warnings/errors), `BUILD_EXIT=0`.

## Manifest & Artifact Counts
- `docs/qa/KAN-984/changed-files-manifest.txt`: **32 entries** (`17` source/test/e2e files + `15` `docs/qa/KAN-984/` artifacts including `8` PNG screenshots; `manifest-verify.txt` outside self-hash).
- `docs/qa/KAN-984/manifest-verify.txt`: `SHA256SUM_EXIT=0`, `FAILED_COUNT=0`.
- `docs/qa/KAN-984/ui-specialist-review.md`: preserved intact for fresh replacement against merged HEAD.
