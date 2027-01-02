# KAN-942 ([DESIGN-AUDIT-18]) - Forensic Verification Packet (r3)

## First-Step Direct Read List
1. `docs/qa/KAN-942/primary-source-excerpts.md` (331 lines, programmatic excerpts, `EXCERPT_MISMATCHES=0`)
2. `docs/qa/KAN-942/unit-test-results.txt` (527 lines, targeted Vitest suites + v8 coverage `>= 95%`, literal `EXIT=0`)
3. `docs/qa/KAN-942/build-check.txt` (72 lines, `make check` 7/7 + `typecheck` + scoped `eslint --max-warnings 0` + `build`, literal `OVERALL EXIT=0`)
4. `docs/qa/KAN-942/playwright-run.log` (24 lines, `CONSOLE_ERRORS=0`, `PAGE_ERRORS=0`, `PLAYWRIGHT_EXIT=0`)
5. Desktop `1440x900` Light Screenshots (with bottom `Playwright-verified document.title` strip showing live Chromium `page.title()`):
   - `docs/qa/KAN-942/screenshots/admin-diagnostics-desktop-1440x900-light.png` (`"Diagnostics - 👍kanban"`)
   - `docs/qa/KAN-942/screenshots/admin-link-auditor-desktop-1440x900-light.png` (`"Link Auditor - 👍kanban"`)
   - `docs/qa/KAN-942/screenshots/admin-lemmas-desktop-1440x900-light.png` (`"Security Lemmas - 👍kanban"`)
   - `docs/qa/KAN-942/screenshots/docs-desktop-1440x900-light.png` (`"Documentation - 👍kanban"`)
   - `docs/qa/KAN-942/screenshots/issue-fullscreen-desktop-1440x900-light.png` (`"KAN-1 - Normalize document titles and issue breadcrumbs - 👍kanban"`)
6. `docs/qa/KAN-942/manifest-verify.txt` (`sha256sum -c` output, `FAILED_COUNT=0`, `SHA256SUM_EXIT=0`)
7. `docs/qa/KAN-942/git-diff.patch` (534 lines, scoped strictly to `348be2e544aee99a58ff67fe2ef41e95dd935326..HEAD` KAN-942-r3 files)
8. `docs/qa/KAN-942/ui-specialist-review.md` (18 lines, preserved intact for fresh replacement by Wave UI Designer against merged HEAD)
9. `docs/qa/KAN-942/api-specialist-review.md` (1 line, `N/A - UI-Only Ticket`)

## Root Cause Fixed in r3 (Live Gate `#c8` Dual-Writer Race)
Previously, `AppShell` and child route views (`DocsCenterPage`, `FullScreenIssueRoute`) both mutated `document.title` inside `useEffect` without precedence coordination. Because React flushes child effects before parent effects, `AppShell`'s ambient shell title could overwrite a child page's specific title.

### r3 Engineering Changes
1. **`kanban/web/src/app/documentTitle.ts`**:
   - Replaced raw `doc.title` / `prevTitle` mutation in `useDocumentTitle` with a module-level active-title registry supporting `options?: { priority?: 'shell' | 'page' | undefined; enabled?: boolean | undefined }` (default `priority: 'page'`, `enabled: true`).
   - Removed the unreachable dead `!enabled` cleanup branch (React effect cleanup already deletes `entryIdRef.current`).
   - Strictly ranks `'page'` (`1`) above `'shell'` (`0`), breaking equal-priority ties by latest active sequence number; computes `doc.title` from the highest-ranked active entry on mount, update, disable, and unmount, restoring the pre-stack title snapshot when empty (falling back to `BRAND_TITLE` if unset).
   - Hardened `formatDocumentTitle` (including splitting multi-segment strings on `/\s+-\s+/`) and exported `normalizeFullDocumentTitle` to strip repeated trailing ` - 👍kanban` / ` - kanban` suffixes in a loop and drop redundant standalone brand-only segments so multi-segment titles never duplicate `👍kanban`.
2. **`kanban/web/src/app/AppShell.tsx` (`L264`)**:
   - Updated `useDocumentTitle(shellTitle, { priority: 'shell' })` so child page titles (`DocsCenterPage`, `FullScreenIssueRoute`) deterministically win regardless of React `useEffect` flush order.
3. **`kanban/web/src/app/routes.tsx` (`L2210-L2214`)**:
   - Replaced manual `document.title` / `prevTitle` `useEffect` in `FullScreenIssueRoute` with `useDocumentTitle(issueDocumentTitle, { priority: 'page', enabled: Boolean(issueKey) })`.
4. **Tests Added & Updated**:
   - `kanban/web/src/app/__tests__/documentTitle.test.ts`: Added tests for direct multi-segment `formatDocumentTitle(['Docs - 👍kanban - Overview'])`, repeated trailing brand suffixes, variation-selector `👍\uFE0Fkanban` trailing suffix, `normalizeFullDocumentTitle`, `page` vs `shell` precedence (both `page` before `shell` and `shell` before `page`), shell updates while `page` is active, `enabled` toggling `true -> false -> true` with empty-stack restore, equal-priority tie-breaking and update `seq` outranking, and unmount restoration.
   - `kanban/web/src/app/routes.test.tsx`: Added concurrent parent-child `<AppShell><DocsCenterPage /></AppShell>` + `createAppRouter(['/docs'])` test asserting `document.title === 'Documentation - 👍kanban'` with `👍kanban` count `== 1`, and tightened `/projects/KAN/issues/KAN-1` to exact `expect(document.title).toBe('KAN-1 - Route Title Verification - 👍kanban')` with single `👍kanban` and terminal breadcrumb `[data-testid="breadcrumb-current-section"]` text equal to `'KAN-1'`.

## Exact Verbatim Coverage (from `docs/qa/KAN-942/unit-test-results.txt`)
```text
File               | % Stmts | % Branch | % Funcs | % Lines | Uncovered Line #s
-------------------|---------|----------|---------|---------|-------------------
All files          |   99.15 |    97.57 |     100 |   99.34 |
 app               |   98.99 |    98.39 |     100 |   98.96 |
  AppShell.tsx     |   99.56 |    98.87 |     100 |   99.54 | 299
  documentTitle.ts |    97.1 |    95.55 |     100 |   97.05 | 67,153
 ...es/docs-center |   99.42 |    95.77 |     100 |     100 |
  ...enterPage.tsx |   99.42 |    95.77 |     100 |     100 | 74,108,235-238
```

## Verification Summary
- `primary-source-excerpts.md`: `EXCERPT_MISMATCHES=0`
- `unit-test-results.txt`: `SHELL_DOCS_TITLE_COV EXIT=0`, `ROUTES_TESTS EXIT=0` (`71/71` passed), overall `EXIT=0`
- `build-check.txt`: `MAKE_CHECK EXIT=0` (7/7), `TYPECHECK EXIT=0`, `LINT EXIT=0`, `BUILD EXIT=0`, `OVERALL EXIT=0`
- `playwright-run.log`: `CONSOLE_ERRORS=0`, `PAGE_ERRORS=0`, `OFFLINE_RECONNECTING_CHIPS=0`, `PLAYWRIGHT_EXIT=0`
- `api-specialist-review.md`: `N/A - UI-Only Ticket`
- `changed-files-manifest.txt` + `manifest-verify.txt`: recomputed last and verified with `sha256sum -c` (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`)
