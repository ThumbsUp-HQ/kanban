# Verification Proof Packet: KAN-924

Ticket: KAN-924 ([DESIGN-AUDIT-02a] Fail closed on missing capabilities in drawer permissions, IssueSurface, and IssueHeader)
Branch: `feat/KAN-924`
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
UI Specialist Review: [ui-specialist-review.md](./ui-specialist-review.md) (`APPROVED` by `ui-rev-924`, board seq #26)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (17/17 files, 327/327 tests passed; 98.97% Stmts / 95.42% Branch / 99.41% Funcs / 99.59% Lines)
Build & Lint Results: [build-check.txt](./build-check.txt)
Commit-Scoped Diff: [git-diff.patch](./git-diff.patch)

## Turn-1 File:Line Verification Table

| DoD Clause | File & Exact Lines | Verified Implementation |
| --- | --- | --- |
| Fail-closed `canModifyIssueField` | `kanban/web/src/features/drawer/permissions.ts:23-38` | Returns `false` at lines 27 (`!issue`) and 37 (neither `editable_fields` nor `capabilities` array permits mutation). |
| Fail-closed `hasIssuePermission` + `VIEWER` read alias | `kanban/web/src/features/drawer/permissions.ts:48-80` | Includes `'VIEWER'` alongside `'VIEW'` and `'EDIT'` for `issue:view` / `field:view*` (lines 60-66); returns `false` at lines 52 and 79 when neither `issue_permissions` nor `capabilities` permits. |
| Remove fabricated capabilities in `normalizeIssueDetail` (both early-return and normalized paths) | `kanban/web/src/features/drawer/IssueSurface.tsx:210-249` | Early return requires `Array.isArray(candidate.capabilities)` (line 214); normalized path defaults `capabilities` to `[]` (line 248). |
| Remove fabricated capabilities & bypass in `IssueSurface` mutation checks | `kanban/web/src/features/drawer/IssueSurface.tsx:1126-1129` | Derives `canTransition`, `canEdit`, `canComment`, and `canAssign` strictly from `hasIssuePermission` and `canModifyIssueField`. |
| Gate all Drawer/Full/Split edit, transition, assign, comment, and rework reset controls | `kanban/web/src/features/drawer/IssueSurface.tsx:1217,1310,1556,1777,1846,1894,2130,2211,2252,2271,2391` | `Edit description` (1556, 2130), `split-edit-btn` (1777), `rework-reset-btn` (1217, 1846), `quick-props-state-select` (1310, 1894), `split-state-select` (2252), `split-add-comment-btn` (2211), `split-assign-btn` (2271), and `split-assign-to-me-btn` (2391) all gated cleanly; static `<StateBadge>` and read-only text rendered when denied. |
| Remove `currentUserCapabilities` bypass from `<IssueHeader>` call | `kanban/web/src/features/drawer/IssueSurface.tsx:1819-1826` | `<IssueHeader>` evaluates `issue.issue_permissions` and `issue.capabilities` directly via `hasIssuePermission`. |
| Remove `['EDIT', 'TRANSITION']` fallback in `IssueHeader` | `kanban/web/src/features/drawer/IssueHeader.tsx:53-59,209` | Defaults missing capabilities to `[]`, delegates `canTransition` unconditionally through `hasIssuePermission(..., 'issue:transition')`, and renders static `<StateBadge>` when `!canTransition`. |
| Static read-only summary when `!canEdit` | `kanban/web/src/features/drawer/SummaryField.tsx:205` | Already gated on `canModifyIssueField(issue, 'summary')`; automatically fails closed without modifying `SummaryField.tsx`. |
| Unit tests: Positive (`['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`), Negative (`['VIEW', 'COMMENT']`), Security (`undefined`), Edge (`['VIEW']`-only), cached placeholderData | `kanban/web/src/features/drawer/__tests__/permissions.test.ts:21-90`, `kanban/web/src/features/drawer/IssueHeader.test.tsx:634-713`, `kanban/web/src/features/drawer/IssueSurface.test.tsx:359-367,3182-3390` | Verified 100% passing (17/17 files, 327/327 tests; `permissions.ts` 100% across all metrics, `IssueHeader.tsx` 100%/99.12%/100%/100%, `IssueSurface.tsx` 98.83%/94.59%/99.34%/99.54%). |
| Visual Screenshot Proofs (Desktop 1440x900 & Mobile 390x844, Light & Dark) | `docs/qa/KAN-924/screenshots/` | 8 hermetic local Playwright PNGs comparing `VIEWER` (`['VIEW', 'COMMENT']`) read-only drawer (static `Backlog` badge, zero edit pencil, zero `Edit description`) vs `MEMBER` (`['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`) editable drawer. |

## Scope Notes

- Out-of-scope: `kanban/web/src/features/drawer-rail/` (`PropertiesRail.tsx`) and `kanban/web/src/features/drawer-actions/` belong to Wave 2 ticket `KAN-925` and were intentionally not modified. As visible in `docs/qa/KAN-924/screenshots/viewer-readonly-desktop-light.png`, the right rail still shows `KAN-925`'s controls while `IssueHeader`, `SummaryField`, and `IssueSurface` all fail closed.
- Affected test fixture updates (per UX Architect note #16): updated stale mock fixtures that previously relied on fabricated capabilities in `SummaryField.test.tsx`, `drawerCoverage.test.tsx`, `IssueSurfaceSplitMasterDetail.test.tsx`, `ActivitySection.test.tsx`, `drawerActivityCoverage.test.tsx`, `phase5CoverageBooster.test.tsx`, `MenuConsolidation_KAN366.test.tsx` (now receives real ETag `'"etag-kan-100"'` instead of `undefined` because placeholder data no longer exposes transition controls!), and `wave4BranchBooster.test.tsx`.
- Environment note: No destructive or administrative probes were executed against `k.hackedyour.info` or `192.168.1.101`; all Playwright screenshots used hermetic local Vite preview + API route mocks.
- Note on `KAN-924` Playwright capture script: The ephemeral `e2e/kan924-capture.spec.ts` spec passed all fail-closed DOM assertions and saved all 8 PNGs, then was removed before commit. (`support/test.ts` flagged 4 `status 599` unmatched optional API route warnings in the ephemeral capture harness only.)
