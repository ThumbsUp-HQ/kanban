# Verification Proof Packet: KAN-925

Ticket: KAN-925 ([DESIGN-AUDIT-02b] Fail closed on VIEWER capabilities in PropertiesRail, IssueOverflowMenu, and LinkGraphAction)
Branch: `feat/KAN-925`
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (8/8 files, 219/219 tests passed; 97.19% Stmts / 95.33% Branch / 98.83% Funcs / 98.28% Lines)
Build & Lint Results: [build-check.txt](./build-check.txt) (`typecheck`, `lint`, `build`, `check_no_dashes --all` all exit 0)
Commit-Scoped Diff: [git-diff.patch](./git-diff.patch)

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Implementation |
| --- | --- | --- |
| `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` | `L36-L42` | Exports `runIfAllowed` fail-closed mutation helper returning `Promise.resolve(undefined)` when denied. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` | `L78-L98` | Replaces fail-open `['EDIT', 'TRANSITION']` fallback with `Array.isArray(currentIssue.capabilities) ? currentIssue.capabilities : []`; delegates through `hasIssuePermission` and `canModifyIssueField` consistently; prevents `editable_fields: ['state']` from bypassing explicit `issue_permissions` denying `issue:transition`; removes `|| canEdit` bypass from `canEditDatesCycles` and `canEditParentLabels` and redundant `&& canEdit` from `canEditCustomFields`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` | `L210-L358` | Adds early `if (!can*) return;` guards on disabled-input handlers (`handleStateChange`, `handlePriorityChange`, `handleUpdateDates`, `handleUpdateModules`, `handleUpdateCycle`) and wraps unmounted-control handlers (`handleAddAssignee`, `handleRemoveAssignee`, `handleOverrideCreator`, `handleUpdateParent`, `handleUpdateLabels`, `handleCreateLabel`) with `runIfAllowed`. |
| `kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx` | `L42-L46` | Replaces fail-open `['VIEW', 'EDIT', 'DELETE']` fallback with `[]` and delegates `canCopy`, `canArchive`, and `canDelete` through `hasIssuePermission` using backend RBAC keys (`issue:copy`, `issue:archive`, `issue:delete`). |
| `kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx` | `L120-L129` | Guards `handleArchiveClick` with `if (!canArchive) return;` while keeping read-only `overflow-toggle-fullscreen-btn` visible for `VIEWER` so `role="menu"` always has >= 1 menuitem. |
| `kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx` | `L236-L247` | Gates `<MakeCopyDialog open={canCopy && copyDialogOpen}>` and `<DeleteBlastRadiusModal open={canDelete && deleteModalOpen}>` defense-in-depth. |
| `kanban/web/src/features/drawer-actions/LinkGraphAction.tsx` | `L61-L62` | Replaces fail-open `['EDIT', 'ADMIN']` fallback with `[]` and delegates `canEdit` through `hasIssuePermission(..., 'issue:link')`. |
| `kanban/web/src/features/drawer-actions/LinkGraphAction.tsx` | `L130-L185` | Adds `if (!canEdit)` defense-in-depth guards inside `addLinkMutation.mutationFn`, `deleteLinkMutation.mutationFn`, and `handleAddLinkSubmit`; keeps `Copy URL`, `Copy [KEY](url)`, and read-only Outbound/Inbound lists visible for `VIEWER`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx` | `L828-L1002` | Tests `VIEWER` (`['VIEW', 'COMMENT']`), `['VIEW']`, `[]`, `undefined`, malformed non-array, `['VIEW', 'TRANSITION']`, explicit empty `editable_fields`, `issue_permissions` transition precedence, disabled-control mutation blocking, `runIfAllowed(false, ...)`, and full `MEMBER`/`PROJECT_ADMIN` enabled rail. |
| `kanban/web/src/features/drawer-actions/IssueOverflowMenu.test.tsx` | `L269-L321` | Updates stale `bareIssue` assertion to fail closed; tests `VIEWER`, `['VIEW']`, `[]`, `undefined`, malformed non-array, `['VIEW', 'EDIT']` without `DELETE`, and granular `issue_permissions: ['issue:view', 'issue:copy']`. |
| `kanban/web/src/features/drawer-actions/LinkGraphAction.test.tsx` | `L780-L854` | Adds explicit `capabilities: ['VIEW', 'EDIT', 'ADMIN']` on `mockIssue`; tests `VIEWER`, `['VIEW']`, `[]`, `undefined`, malformed non-array, and granular `issue_permissions` for `issue:link`. |
| `docs/qa/KAN-925/unit-test-results.txt` | `L1-L10`, `L1185-L1204` | Raw verbatim Vitest command header, passing summary, and v8 coverage table (`EXIT_CODE: 0`, 8/8 files, 219/219 tests passed, `97.19%` Stmts / `95.33%` Branch / `98.83%` Funcs / `98.28%` Lines; full 1204-line log on disk). |
| `docs/qa/KAN-925/build-check.txt` | `L1-L40` | Raw verbatim `typecheck`, `lint` (`eslint . --max-warnings 0`), `build`, and `check_no_dashes --all` output (all `EXIT_CODE: 0`). |
| `docs/qa/KAN-925/git-diff.patch` | `L1-L680` | Full commit-scoped diff covering the 6 modified source and test files (`git diff main..HEAD -- . ':!docs/qa'`). |

## Turn-2 Visual Proof Screenshots (Additional Proof Artifacts)

All 6 screenshots were captured against a hermetic local Vite preview build with mocked API routes and mocked `/ws` WebSocket (zero `"Reconnecting..."` toast, zero console/page errors). The ephemeral `e2e/kan925-capture.spec.ts` spec was removed prior to commit.

- `docs/qa/KAN-925/screenshots/viewer-readonly-desktop-light.png` (`1440x900` Light: `VIEWER` rail disabled, overflow menu shows only `Return to side panel`)
- `docs/qa/KAN-925/screenshots/viewer-readonly-desktop-dark.png` (`1440x900` Dark: `VIEWER` rail disabled, overflow menu shows only `Return to side panel`)
- `docs/qa/KAN-925/screenshots/viewer-link-graph-desktop-light.png` (`1440x900` Light: `VIEWER` Object Graph popover shows copy buttons and read-only links, zero add-link form, zero delete buttons)
- `docs/qa/KAN-925/screenshots/member-editable-desktop-light.png` (`1440x900` Light: `MEMBER`/`PROJECT_ADMIN` rail enabled with `+ Add Parent`/`+ Label` and full overflow menu with `Make a copy`, `Archive`, and `Delete...`)
- `docs/qa/KAN-925/screenshots/viewer-readonly-tablet-light.png` (`1024x768` Tablet Light: `VIEWER` rail disabled, read-only overflow menu)
- `docs/qa/KAN-925/screenshots/viewer-readonly-mobile-dark.png` (`390x844` Mobile Dark: `VIEWER` read-only overflow menu)

## Scope & Pre-Existing Notes

- Strict file scope: modified only the 3 target source files (`PropertiesRail.tsx`, `IssueOverflowMenu.tsx`, `LinkGraphAction.tsx`), their 3 unit test files, and `docs/qa/KAN-925/`.
- Backend permission alignment: verified against `database/migrations/sql/p6_12_granular_rbac_roles.up.sql:L274-L280` that real backend `issue_permissions` strings are `issue:copy`, `issue:archive`, `issue:delete`, `issue:link`, and `issue:transition` (no `issue:edit` exists in the DB schema).
- Minor pre-existing layout observation (out of scope for KAN-925): at `1440x900` desktop width, the `State` `<select>` inside `PropertiesRail` slightly overflows the right edge of the rail container; split-mode `LinkGraphAction` popover also aligns slightly off-left on narrower panes. Both are unrelated to capability gating and left untouched to keep this diff strictly scoped.
