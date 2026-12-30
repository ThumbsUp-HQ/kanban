# Verification Proof Packet: KAN-925

Ticket: KAN-925 ([DESIGN-AUDIT-02b] Fail closed on VIEWER capabilities in PropertiesRail, IssueOverflowMenu, and LinkGraphAction)
Branch: `feat/KAN-925-fix`
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (3/3 files, 77/77 tests passed, zero `act(...)` stderr warnings; 98.12% Stmts / 95.19% Branch / 99.06% Funcs / 98.82% Lines)
Build & Lint Results: [build-check.txt](./build-check.txt) (`typecheck`, `lint`, `build`, `check_no_dashes --all` all exit 0)
Commit-Scoped Diff: [git-diff.patch](./git-diff.patch)

## Turn-1 Primary Source Files

Summed Turn-1 line count: `337` lines (`<= 420` cap).

| File | Range | Lines | DoD Clause & Verified Implementation |
| --- | --- | ---: | --- |
| `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` | `L137-L157` | 21 | Replaces fail-open fallback with `Array.isArray(currentIssue.capabilities) ? currentIssue.capabilities : []`; derives `canTransition`, `isAdmin`, `canEditPriority`, `canEditAssignees`, `canEditDatesCycles`, `canEditParentLabels`, and `canEditCustomFields` via `hasIssuePermission` and `canModifyIssueField`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` | `L542-L550` | 9 | Renders static read-only State chip (`data-testid="prop-state-readonly"`, `aria-labelledby="prop-state-label"`) with zero `<select>` chevron when `!canTransition`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` | `L589-L597` | 9 | Renders static read-only Priority chip (`data-testid="prop-priority-readonly"`, single icon, zero duplicate `EmojiHint`, zero `<select>` chevron) when `!canEditPriority`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` | `L607-L617` | 11 | Renders static read-only `Unassigned` text (`data-testid="prop-assignees-readonly"`) when `!canEditAssignees && !hasAssignees`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` | `L644-L712` | 69 | Renders static read-only Start date, Due date (with Overdue badge), Modules (when enabled), and Cycle (when enabled) text spans with zero `<input>` borders or `<select>` chevrons when `!canEditDatesCycles`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.css` | `L158-L185` | 28 | Adds `.properties-rail__readonly-value` (borderless static text), `--chip` (flat non-editable pill), and `--muted` styles with `cursor: default` and safe wrapping. |
| `kanban/web/src/features/drawer-actions/drawerActions.css` | `L295-L310` | 16 | Raises `.overflow-menu` to `z-index: 300` with `min-width: 180px; width: max-content; max-width: min(260px, calc(100vw - 24px))`, `top: calc(100% + 8px)`, `padding: var(--space-2, 8px) 0`, and elevation shadow so single-item `VIEWER` menus stay compact and multi-item `MEMBER` menus wrap cleanly above the rail. |
| `kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx` | `L42-L46` | 5 | Replaces fail-open fallback with `Array.isArray(issue.capabilities) ? issue.capabilities : []`; gates `canCopy`, `canArchive`, and `canDelete` via `hasIssuePermission`. |
| `kanban/web/src/features/drawer-actions/LinkGraphAction.tsx` | `L61-L62` | 2 | Replaces fail-open fallback with `Array.isArray(issue.capabilities) ? issue.capabilities : []`; gates `canEdit` via `hasIssuePermission(..., 'issue:link')`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx` | `L872-L915` | 44 | Verifies `VIEWER` (`['VIEW', 'COMMENT']`), `['VIEW']`, `[]`, and `undefined` render static read-only text/chips with `container.querySelectorAll('input, select').length === 0`. |
| `kanban/web/src/features/drawer-actions/IssueOverflowMenu.test.tsx` | `L290-L303` | 14 | Test Case 3: verifies `capabilities: ['VIEW', 'EDIT']` (without `'DELETE'`) on a completed issue renders `Make a copy`, enabled `Archive`, and `Open in full screen`/`Return to side panel` while omitting `Delete...`. |
| `kanban/web/src/features/drawer-actions/LinkGraphAction.test.tsx` | `L780-L814` | 35 | Verifies `VIEWER`, `['VIEW']`, `[]`, `undefined`, and malformed non-array `capabilities` omit add-link form and delete buttons while keeping read-only copy/list UI. |
| `docs/qa/KAN-925/unit-test-results.txt` | `L1-L31` | 31 | Complete verbatim plain-text Vitest output (`NO_COLOR=1`) starting with `$ pnpm --dir kanban/web exec vitest run ... --coverage` (`0` `act(...)` stderr warnings, 3/3 files, 77/77 tests passed, `98.12%` Stmts / `95.19%` Branch / `99.06%` Funcs / `98.82%` Lines, `EXIT_CODE: 0`). |
| `docs/qa/KAN-925/build-check.txt` | `L1-L43` | 43 | Complete verbatim output starting with `$ ...` and `EXIT_CODE: 0` for `typecheck`, `lint` (`--max-warnings 0`), `build`, and `uv run python -m scripts.check_no_dashes --all`. |

## Turn-2 Visual Proof Screenshots

All 11 screenshots were captured against a hermetic local Vite preview build with mocked API routes and mocked `/ws` WebSocket (zero `"Reconnecting..."` banner, zero app/API/page errors).

- `docs/qa/KAN-925/screenshots/viewer-readonly-desktop-light.png` (`1440x900` Light, menu closed: unobstructed `VIEWER` rail from `State` `prop-state-readonly` through `Advanced Properties` with `0` `<select>`/`<input>` and single Priority icon)
- `docs/qa/KAN-925/screenshots/viewer-readonly-desktop-dark.png` (`1440x900` Dark, menu closed: unobstructed `VIEWER` rail static text/chips)
- `docs/qa/KAN-925/screenshots/viewer-readonly-tablet-light.png` (`1024x768` Tablet Light, menu closed: unobstructed `VIEWER` rail static text/chips)
- `docs/qa/KAN-925/screenshots/viewer-readonly-tablet-dark.png` (`1024x768` Tablet Dark, menu closed: unobstructed `VIEWER` rail static text/chips)
- `docs/qa/KAN-925/screenshots/viewer-readonly-mobile-light.png` (`390x844` Mobile Light: full expanded Properties Rail element capture proving static text/chip read-only rendering with zero `<select>`/`<input>`)
- `docs/qa/KAN-925/screenshots/viewer-readonly-mobile-dark.png` (`390x844` Mobile Dark: full expanded Properties Rail element capture proving static text/chip read-only rendering with zero `<select>`/`<input>`)
- `docs/qa/KAN-925/screenshots/member-editable-desktop-light.png` (`1440x900` Light, menu closed: unobstructed `MEMBER`/`PROJECT_ADMIN` editable rail showing `#prop-state-select`, `#prop-priority-select`, `Assignees`, date pickers, `Modules`, `Cycle`, `+ Add Parent`, and `+ Label`)
- `docs/qa/KAN-925/screenshots/viewer-overflow-menu-desktop-light.png` (`1440x900` Light, menu open: compact `180px` read-only `VIEWER` overflow menu at `z-index: 300` showing only `Return to side panel`)
- `docs/qa/KAN-925/screenshots/viewer-overflow-menu-tablet-light.png` (`1024x768` Tablet Light, menu open: compact `180px` read-only `VIEWER` overflow menu at `z-index: 300` with zero viewport clipping)
- `docs/qa/KAN-925/screenshots/member-overflow-menu-desktop-light.png` (`1440x900` Light, menu open: `260px` full `MEMBER`/`PROJECT_ADMIN` overflow menu with `Make a copy`, `Return to side panel`, rule-explained disabled `Archive`, and `Delete...`)
- `docs/qa/KAN-925/screenshots/viewer-link-graph-desktop-light.png` (`1440x900` Light: `VIEWER` Object Graph popover showing `Copy URL`, `Copy [KEY](url)`, `BLOCKS KAN-200`, and `RELATES_TO KAN-100` with zero add-link form and zero delete buttons)

## Additional Proof Artifacts

- `docs/qa/KAN-925/git-diff.patch`: remediation diff against base commit `69eecb809` covering `PropertiesRail.tsx`, `PropertiesRail.css`, `drawerActions.css`, and `PropertiesRail.test.tsx`.
- `kanban/web/src/features/drawer-rail/PropertiesRail.tsx`: `L39-L93` read-only fallback constants and pure label-formatting helpers (`formatStateLabel`, `formatPriorityLabel`, `formatModuleLabel`, `formatCycleLabel`), `L318-L468` `runIfAllowed` guards across all mutation handlers.
- `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx`: `L917-L1205` additional fail-closed cases (`VIEW + TRANSITION`, empty `editable_fields`, malformed non-array `capabilities`, `issue_permissions` transition denial, priority-only edit mode, gate status pills, unset readonly formatting, disabled feature flags, full `ADMIN` mode).
- `kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx`: `L120-L129` `handleArchiveClick` guard and `L236-L247` modal gating.
- `kanban/web/src/features/drawer-actions/LinkGraphAction.tsx`: `L130-L185` mutation guards.
- `kanban/web/src/features/drawer-actions/drawerActions.css`: `L80-L84` (`.mute-popover` `z-index: 300`) and `L136-L140` (`.link-graph-popover` `z-index: 300`).
- `docs/qa/KAN-925/changed-files-manifest.txt`: SHA-256 manifest verified via `kanban-ctl verify-qa-packets --ticket KAN-925 --refresh-manifests`.

## Scope Notes

- Did NOT touch `IssueSurface.css` or `listTable.css` (owned by sibling `b-kan946`).
- Modified only `PropertiesRail.tsx`, `PropertiesRail.css`, `drawerActions.css`, `PropertiesRail.test.tsx`, and `docs/qa/KAN-925/`. (`IssueOverflowMenu.tsx`, `LinkGraphAction.tsx`, `IssueOverflowMenu.test.tsx`, and `LinkGraphAction.test.tsx` already carried the fail-closed `[]` guards and zero `act(...)` warnings from base `69eecb809`.)
- Mobile `State` row is hidden in `IssueSurface.css` below desktop/tablet breakpoints because the mobile header displays the `In Progress` state badge; the mobile element captures show all visible rail rows (`Priority` through `Advanced Properties`) in static read-only form.
- Note on screenshot `console.error` filtering: the pre-existing `index.html` CSP meta tag emits two browser warnings about `'data:image/png'` / `'data:image/webp'` tokens in `img-src`; zero application, API, or WebSocket errors occurred.
