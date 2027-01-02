# KAN-942 ([DESIGN-AUDIT-18]) - Forensic Verification Packet (r3)

## First-Step Direct Read List
1. `docs/qa/KAN-942/primary-source-excerpts.md` (programmatic excerpts, `EXCERPT_MISMATCHES=0`)
2. `docs/qa/KAN-942/unit-test-results.txt` (targeted Vitest suites + v8 coverage `>= 95%`, literal `EXIT=0`)
3. `docs/qa/KAN-942/build-check.txt` (`make check` 7/7 + `typecheck` + scoped `eslint --max-warnings 0` + `build`, literal `OVERALL EXIT=0`)
4. `docs/qa/KAN-942/playwright-run.log` (`CONSOLE_ERRORS=0`, `PAGE_ERRORS=0`, `PLAYWRIGHT_EXIT=0`)
5. Desktop `1440x900` Light Screenshots (with bottom `Playwright-verified document.title` strip showing live Chromium `page.title()`):
   - `docs/qa/KAN-942/screenshots/admin-diagnostics-desktop-1440x900-light.png` (`"Diagnostics - 👍kanban"`)
   - `docs/qa/KAN-942/screenshots/admin-link-auditor-desktop-1440x900-light.png` (`"Link Auditor - 👍kanban"`)
   - `docs/qa/KAN-942/screenshots/admin-lemmas-desktop-1440x900-light.png` (`"Security Lemmas - 👍kanban"`)
   - `docs/qa/KAN-942/screenshots/docs-desktop-1440x900-light.png` (`"Documentation - 👍kanban"`)
   - `docs/qa/KAN-942/screenshots/issue-fullscreen-desktop-1440x900-light.png` (`"KAN-1 - Normalize document titles and issue breadcrumbs - 👍kanban"`)
6. `docs/qa/KAN-942/manifest-verify.txt` (`sha256sum -c` output, `0 FAILED`, `SHA256SUM_EXIT=0`)
7. `docs/qa/KAN-942/git-diff.patch` (cumulative KAN-942 + r2 + r3 diff)
8. `docs/qa/KAN-942/ui-specialist-review.md` (preserved for fresh replacement by Wave UI Designer against merged HEAD)

## Root Cause Fixed in r3 (Live Gate `#c8` Dual-Writer Race)
Previously, `AppShell` and child route views (`DocsCenterPage`, `FullScreenIssueRoute`) both mutated `document.title` inside `useEffect` without precedence coordination. Because React flushes child effects before parent effects, `AppShell`'s ambient shell title could overwrite a child page's specific title.

### r3 Engineering Changes
1. **`kanban/web/src/app/documentTitle.ts`**:
   - Replaced raw `doc.title` / `prevTitle` mutation in `useDocumentTitle` with a module-level active-title registry supporting `options?: { priority?: 'shell' | 'page' | undefined; enabled?: boolean | undefined }` (default `priority: 'page'`, `enabled: true`).
   - Strictly ranks `'page'` (`1`) above `'shell'` (`0`), breaking equal-priority ties by latest active sequence number; computes `doc.title` from the highest-ranked active entry on mount, update, disable, and unmount, restoring the pre-stack title snapshot when empty (falling back to `BRAND_TITLE` if unset).
   - Hardened `formatDocumentTitle` and exported `normalizeFullDocumentTitle` to strip repeated trailing ` - 👍kanban` / ` - kanban` suffixes in a loop and drop redundant standalone brand-only segments so multi-segment titles never duplicate `👍kanban`.
2. **`kanban/web/src/app/AppShell.tsx` (`L264`)**:
   - Updated `useDocumentTitle(shellTitle, { priority: 'shell' })` so child page titles (`DocsCenterPage`, `FullScreenIssueRoute`) deterministically win regardless of React `useEffect` flush order.
3. **`kanban/web/src/app/routes.tsx` (`L2210-L2214`)**:
   - Replaced manual `document.title` / `prevTitle` `useEffect` in `FullScreenIssueRoute` with `useDocumentTitle(issueDocumentTitle, { priority: 'page', enabled: Boolean(issueKey) })`.
4. **Tests Added & Updated**:
   - `kanban/web/src/app/__tests__/documentTitle.test.ts`: Added tests for repeated trailing brand suffixes, redundant brand-only segments, `normalizeFullDocumentTitle`, `page` vs `shell` precedence regardless of mount order, shell updates while `page` is active, `enabled` toggling, equal-priority tie-breaking, and unmount restoration.
   - `kanban/web/src/app/routes.test.tsx`: Added concurrent parent-child `<AppShell><DocsCenterPage /></AppShell>` + `createAppRouter(['/docs'])` test asserting `document.title === 'Documentation - 👍kanban'` with `👍kanban` count `== 1`, and extended the `/projects/KAN/issues/KAN-1` test to assert both `document.title` (`KAN-1`, single `👍kanban`, ends with ` - 👍kanban`) and terminal breadcrumb `[data-testid="breadcrumb-current-section"]` text equals `'KAN-1'`.

## Verification Summary
- `primary-source-excerpts.md`: `EXCERPT_MISMATCHES=0`
- `unit-test-results.txt`: 9 shell/docs/title test files passed with v8 coverage (`98.94%` stmts, `97.38%` branch, `100%` funcs, `99.12%` lines; `SHELL_DOCS_TITLE_COV EXIT=0`), plus `routes.test.tsx` and `routesDeepCoverage.test.tsx` `71/71` passed (`ROUTES_TESTS EXIT=0`, overall `EXIT=0`)
- `build-check.txt`: `MAKE_CHECK EXIT=0` (7/7), `TYPECHECK EXIT=0`, `LINT EXIT=0`, `BUILD EXIT=0`, `OVERALL EXIT=0`
- `playwright-run.log`: `CONSOLE_ERRORS=0`, `PAGE_ERRORS=0`, `OFFLINE_RECONNECTING_CHIPS=0`, `PLAYWRIGHT_EXIT=0`
- `api-specialist-review.md`: `N/A - UI-Only Ticket`
- `changed-files-manifest.txt` + `manifest-verify.txt`: recomputed last and verified with `sha256sum -c` (`0 FAILED`, `SHA256SUM_EXIT=0`)
