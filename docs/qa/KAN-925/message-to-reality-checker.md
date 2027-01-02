# Verification Proof Packet: KAN-925 (r4)

Ticket: KAN-925 ([DESIGN-AUDIT-02b] Fail closed on VIEWER capabilities in PropertiesRail, IssueOverflowMenu, and LinkGraphAction)
Branch: `fix/kan925-r2` (rebased onto `main` at `be2db7663`)
Primary Source Excerpts: [primary-source-excerpts.md](./primary-source-excerpts.md)
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
UI Specialist Review: [ui-specialist-review.md](./ui-specialist-review.md)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (5/5 files, 100/100 tests passed; 98.24% Stmts / 95.56% Branch / 99.08% Funcs / 98.89% Lines; `permissions.ts` 100%; `EXIT=0`)
Build & Lint Results: [build-check.txt](./build-check.txt) (`typecheck`, `eslint --max-warnings 0`, `build`, `check_no_dashes --all` all `EXIT=0`)
Commit-Scoped Diff: [git-diff.patch](./git-diff.patch)

## Remediation Summary (r4)

1. **Simplified redundant ternary in `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` (`L139-L142`):**
   Both branches previously evaluated `hasIssuePermission(normalizedIssue, 'issue:transition')`. Simplified to:
   `hasIssuePermission(normalizedIssue, 'issue:transition') || (!Array.isArray(normalizedIssue.issue_permissions) && canModifyIssueField(normalizedIssue, 'state'))`.
   Behavior is strictly equivalent and fail-closed (`AssigneesRow.tsx` untouched).
2. **Verified `LinkGraphAction.tsx:201-387` (zero gaps found):**
   - `canEdit` derived strictly via `hasIssuePermission({ ...issue, capabilities }, 'issue:link')` (`L61-L62`).
   - Mutation guards enforce `!canEdit` in `addLinkMutation` (`L132`), `deleteLinkMutation` (`L155`), and `handleAddLinkSubmit` (`L183`).
   - `delete-link-${link.id}` button (`L280-L290`) is rendered only inside `{canEdit && (...)}`.
   - `add-link-form` containing `link-type-select` (`L345-L357`), `link-target-input` (`L358-L366`), and `add-link-submit-btn` (`L367-L374`) is rendered only inside `{canEdit && (...)}` (`L339-L375`).
3. **Verified `ParentLabelsRows.tsx` (zero gaps found):**
   - `Change` and `Clear` parent buttons (`L193-L212`) gated strictly on `{canEdit ? (...) : null}`.
   - `+ Add Parent` button (`L214-L222`) gated strictly on `{canEdit ? (...) : (<span className="parent-row__none">None</span>)}`.
   - Remove label (`x`) button (`L268-L279`) gated strictly on `{canEdit ? (...) : null}`.
   - `+ Label` button and label filter/create/checkbox dropdown (`L284-L366`) gated strictly on `{canEdit ? (...) : null}`.
4. **Added explicit `describe('KAN-925 Fail-Closed VIEWER Rail')` block in `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx` (`L1309-L1339`):**
   Asserts zero enabled mutation inputs (`input`, `select`, `textarea`), zero `+ Add Parent` button, zero `Add label` button, read-only state/priority/date elements present, and `None` rendered in the parent row for both `['VIEW', 'COMMENT']` and `capabilities: undefined` even with permissive `editable_fields`.
5. **Manifest completeness:** `docs/qa/KAN-925/changed-files-manifest.txt` includes `PropertiesRail.test.tsx`, `LinkGraphAction.test.tsx`, and `IssueOverflowMenu.test.tsx` alongside all source and QA packet files, verified via `sha256sum -c`.

## Visual Proof Screenshots (8 Clean PNGs)

- `docs/qa/KAN-925/screenshots/viewer-readonly-desktop-light.png` (`1440x900` Light: unobstructed VIEWER rail, static read-only chips/text, zero banners)
- `docs/qa/KAN-925/screenshots/viewer-readonly-desktop-dark.png` (`1440x900` Dark: unobstructed VIEWER rail, static read-only chips/text, zero banners)
- `docs/qa/KAN-925/screenshots/viewer-overflow-menu-desktop-light.png` (`1440x900` Light: VIEWER overflow menu shows only `Return to side panel`)
- `docs/qa/KAN-925/screenshots/viewer-overflow-menu-desktop-dark.png` (`1440x900` Dark: VIEWER overflow menu shows only `Return to side panel`)
- `docs/qa/KAN-925/screenshots/viewer-readonly-tablet-light.png` (`1024x768` Tablet Light)
- `docs/qa/KAN-925/screenshots/viewer-readonly-mobile-light.png` (`390x844` Mobile Light)
- `docs/qa/KAN-925/screenshots/member-editable-desktop-light.png` (`1440x900` Light: editable MEMBER rail)
- `docs/qa/KAN-925/screenshots/viewer-link-graph-desktop-light.png` (`1440x900` Light: read-only Object Graph popover)

## Verification & Manifest

- `docs/qa/KAN-925/unit-test-results.txt`: verbatim Vitest + v8 coverage output (`5/5` files including `cssTokensAudit.test.ts`, `100/100` tests, `98.24%` Stmts / `95.56%` Branch / `99.08%` Funcs / `98.89%` Lines, `EXIT=0`).
- `docs/qa/KAN-925/build-check.txt`: verbatim `typecheck`, `eslint --max-warnings 0`, `build`, and `check_no_dashes --all` (`EXIT=0`).
- `docs/qa/KAN-925/changed-files-manifest.txt`: SHA-256 manifest computed last and verified with `sha256sum -c`.
