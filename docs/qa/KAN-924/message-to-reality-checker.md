# Verification Proof Packet: KAN-924

Ticket: KAN-924 ([DESIGN-AUDIT-02a] Fail closed on missing capabilities in drawer permissions, IssueSurface, and IssueHeader)
Branch: `feat/KAN-924`
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
UI Specialist Review: [ui-specialist-review.md](./ui-specialist-review.md) (`APPROVED` by `ui-rev-924`, board seq #26)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (17/17 files, 327/327 tests passed; 98.97% Stmts / 95.42% Branch / 99.41% Funcs / 99.59% Lines)
Build & Lint Results: [build-check.txt](./build-check.txt)
Commit-Scoped Diff: [git-diff.patch](./git-diff.patch)

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Implementation |
| --- | --- | --- |
| `kanban/web/src/features/drawer/permissions.ts` | `L23-L38` | Fail-closed `canModifyIssueField`: returns `false` at lines 27 (`!issue`) and 37 (neither `editable_fields` nor `capabilities` array permits mutation). |
| `kanban/web/src/features/drawer/permissions.ts` | `L48-L80` | Fail-closed `hasIssuePermission` + `VIEWER` read alias: includes `'VIEWER'` alongside `'VIEW'` and `'EDIT'` for `issue:view` / `field:view*` (lines 60-66); returns `false` at lines 52 and 79 when neither `issue_permissions` nor `capabilities` permits. |
| `kanban/web/src/features/drawer/IssueSurface.tsx` | `L210-L249` | `normalizeIssueDetail`: early return requires `Array.isArray(candidate.capabilities)` (line 214); normalized path defaults `capabilities` to `[]` (line 248). |
| `kanban/web/src/features/drawer/IssueSurface.tsx` | `L1126-L1129` | Derives `canTransition`, `canEdit`, `canComment`, and `canAssign` strictly from `hasIssuePermission` and `canModifyIssueField` (removes fabricated capabilities and bypass). |
| `kanban/web/src/features/drawer/IssueSurface.tsx` | `L1215-L1225`, `L1305-L1322`, `L1554-L1566`, `L1775-L1785`, `L1844-L1852`, `L1890-L1910`, `L2128-L2140`, `L2210-L2218`, `L2250-L2275`, `L2388-L2398` | Gates `Edit description`, `split-edit-btn`, `rework-reset-btn`, `quick-props-state-select`, `split-state-select`, `split-add-comment-btn`, `split-assign-btn`, and `split-assign-to-me-btn`; static `<StateBadge>` and read-only text rendered when denied. |
| `kanban/web/src/features/drawer/IssueSurface.tsx` | `L1819-L1826` | Removes `currentUserCapabilities` bypass from `<IssueHeader>` call so it evaluates `issue.issue_permissions` and `issue.capabilities` directly. |
| `kanban/web/src/features/drawer/IssueHeader.tsx` | `L53-L59`, `L209-L215` | Defaults missing capabilities to `[]`, delegates `canTransition` unconditionally through `hasIssuePermission(..., 'issue:transition')`, and renders static `<StateBadge>` when `!canTransition`. |
| `kanban/web/src/features/drawer/SummaryField.tsx` | `L205-L215` | Already gated on `canModifyIssueField(issue, 'summary')`; automatically fails closed without modifying `SummaryField.tsx`. |
| `kanban/web/src/features/drawer/__tests__/permissions.test.ts` | `L21-L55` | Unit tests for positive, negative, security (`undefined`), and edge cases (100% coverage). |
| `kanban/web/src/features/drawer/IssueHeader.test.tsx` | `L680-L713` | Unit tests for header transition gating and explicit `issue_permissions` precedence (100%/99.12%/100%/100%). |
| `kanban/web/src/features/drawer/IssueSurface.test.tsx` | `L3182-L3225` | Unit tests for `VIEWER`, `['VIEW']`-only, omitted `capabilities: undefined`, and cached `placeholderData` fail-closed paths (98.83%/94.59%/99.34%/99.54%). |
| `docs/qa/KAN-924/unit-test-results.txt` | `L1-L4`, `L75-L88` | Raw Vitest command header, passing summary, and v8 coverage table (`EXIT_CODE: 0`, 17/17 files, 327/327 tests passed). |
| `docs/qa/KAN-924/build-check.txt` | `L1-L32` | Raw `typecheck`, `lint`, `build`, and `check_no_dashes --all` output. |

## Additional Proof Artifacts

- `docs/qa/KAN-924/git-diff.patch` (`L1-L907`): Full commit-scoped diff covering all 14 modified source and test files (`git diff main..feat/KAN-924 -- . ':!docs/qa'`).
- `kanban/web/src/features/drawer/IssueSurface.test.tsx` (`L359-L367`, `L3246-L3390`): Additional split-mode and `placeholderData` fail-closed assertions.

## Turn-2 Visual Proof Screenshots

- `docs/qa/KAN-924/screenshots/`: 8 hermetic local Playwright PNGs comparing `VIEWER` (`['VIEW', 'COMMENT']`) read-only drawer (static `Backlog` badge, zero edit pencil, zero `Edit description`) vs `MEMBER` (`['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`) editable drawer.

## Scope Notes

- Out-of-scope: `kanban/web/src/features/drawer-rail/` (`PropertiesRail.tsx`) and `kanban/web/src/features/drawer-actions/` belong to Wave 2 ticket `KAN-925` and were intentionally not modified. As visible in `docs/qa/KAN-924/screenshots/viewer-readonly-desktop-light.png`, the right rail still shows `KAN-925`'s controls while `IssueHeader`, `SummaryField`, and `IssueSurface` all fail closed.
- Affected test fixture updates (per UX Architect note #16): updated stale mock fixtures that previously relied on fabricated capabilities in `SummaryField.test.tsx`, `drawerCoverage.test.tsx`, `IssueSurfaceSplitMasterDetail.test.tsx`, `ActivitySection.test.tsx`, `drawerActivityCoverage.test.tsx`, `phase5CoverageBooster.test.tsx`, `MenuConsolidation_KAN366.test.tsx` (now receives real ETag `'"etag-kan-100"'` instead of `undefined` because placeholder data no longer exposes transition controls!), and `wave4BranchBooster.test.tsx`.
- Environment note: No destructive or administrative probes were executed against `k.hackedyour.info` or `192.168.1.101`; all Playwright screenshots used hermetic local Vite preview + API route mocks.
- Note on `KAN-924` Playwright capture script: The ephemeral `e2e/kan924-capture.spec.ts` spec passed all fail-closed DOM assertions and saved all 8 PNGs, then was removed before commit. (`support/test.ts` flagged 4 `status 599` unmatched optional API route warnings in the ephemeral capture harness only.)
