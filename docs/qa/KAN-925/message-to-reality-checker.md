# Verification Proof Packet: KAN-925 (r2)

Ticket: KAN-925 ([DESIGN-AUDIT-02b] Fail closed on VIEWER capabilities in PropertiesRail, IssueOverflowMenu, and LinkGraphAction)
Branch: `fix/KAN-925-r2` (branched from `main` at `41e358bba`)
Primary Source Excerpts: [primary-source-excerpts.md](./primary-source-excerpts.md) (76 lines, `<85` cap)
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
UI Specialist Review: [ui-specialist-review.md](./ui-specialist-review.md)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (4/4 files, 83/83 tests passed; 98.24% Stmts / 95.57% Branch / 99.08% Funcs / 98.89% Lines; `permissions.ts` 100%; `EXIT=0`, 29 lines)
Build & Lint Results: [build-check.txt](./build-check.txt) (`typecheck`, `lint`, `build`, `check_no_dashes --all` all `EXIT=0`)
Commit-Scoped Diff: [git-diff.patch](./git-diff.patch)

## Remediation Summary (r2)

1. `kanban/web/src/features/drawer/permissions.ts` (`L23-L43`): `canModifyIssueField` now requires `Array.isArray(issue.capabilities) && (issue.capabilities.includes('EDIT') || issue.capabilities.includes('ADMIN'))` before consulting `editable_fields`. A `VIEWER` or missing-capability payload carrying permissive `editable_fields` now fails closed (`false`).
2. `kanban/web/src/features/drawer/__tests__/permissions.test.ts` (`L95-L117`): Added explicit negative unit tests asserting `VIEW`, `VIEWER`, `VIEW+COMMENT`, `[]`, and missing `capabilities` with permissive `editable_fields` all return `false`.
3. Refreshed `docs/qa/KAN-925/` with `<85`-line `primary-source-excerpts.md`, compact verbatim `unit-test-results.txt` (29 lines) and `build-check.txt` (`<65` lines), and 6 clean Playwright screenshots (zero `"Reconnecting..."` toasts).

## Turn-1 Primary Source Files

Summed Turn-1 line count: `176` lines (`<= 220` cap).

| File | Range | Lines | DoD Clause & Verified Implementation |
| --- | --- | ---: | --- |
| `docs/qa/KAN-925/primary-source-excerpts.md` | `L1-L76` | 76 | Key fail-closed guards for `permissions.ts`, `PropertiesRail.tsx`, `IssueOverflowMenu.tsx`, and `LinkGraphAction.tsx`. |
| `kanban/web/src/features/drawer/permissions.ts` | `L23-L43` | 21 | Requires `EDIT`/`ADMIN` capability before checking `editable_fields`; fails closed otherwise. |
| `kanban/web/src/features/drawer/__tests__/permissions.test.ts` | `L95-L117` | 23 | Negative unit tests for `VIEW`/`VIEWER`/missing `capabilities` with permissive `editable_fields`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` | `L137-L156` | 20 | Defaults non-array `capabilities` to `[]` and derives all edit flags via `hasIssuePermission`/`canModifyIssueField`. |
| `kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx` | `L42-L46` | 5 | Defaults non-array `capabilities` to `[]`; gates `canCopy`, `canArchive`, `canDelete`. |
| `kanban/web/src/features/drawer-actions/LinkGraphAction.tsx` | `L61-L62` | 2 | Defaults non-array `capabilities` to `[]`; gates `canEdit` via `issue:link`. |
| `docs/qa/KAN-925/unit-test-results.txt` | `L1-L29` | 29 | Verbatim Vitest output (`4/4` files, `83/83` tests, `98.24%` Stmts / `95.57%` Branch / `99.08%` Funcs / `98.89%` Lines, `EXIT=0`). |

## Turn-2 Visual Proof Screenshots (6 Clean PNGs)

All 6 screenshots were captured against a hermetic local Vite preview build with mocked API routes and mocked `/ws` WebSocket (zero `"Reconnecting..."` banner, zero app/API/page errors):

- `docs/qa/KAN-925/screenshots/viewer-readonly-desktop-light.png` (`1440x900` Light: unobstructed `VIEWER` rail, `0` `<select>`/`<input>`)
- `docs/qa/KAN-925/screenshots/viewer-readonly-tablet-light.png` (`1024x768` Tablet Light: unobstructed `VIEWER` rail static text/chips)
- `docs/qa/KAN-925/screenshots/viewer-readonly-mobile-light.png` (`390x844` Mobile Light: expanded `VIEWER` Properties Rail static read-only view)
- `docs/qa/KAN-925/screenshots/member-editable-desktop-light.png` (`1440x900` Light: `MEMBER`/`PROJECT_ADMIN` editable rail)
- `docs/qa/KAN-925/screenshots/viewer-overflow-menu-desktop-light.png` (`1440x900` Light: compact `VIEWER` overflow menu at `z-index: 300`, read-only `Return to side panel` only)
- `docs/qa/KAN-925/screenshots/viewer-link-graph-desktop-light.png` (`1440x900` Light: `VIEWER` Object Graph popover with zero add-link form and zero delete buttons)

## Verification & Manifest

- `docs/qa/KAN-925/build-check.txt`: verbatim `typecheck`, `lint`, `build`, and `check_no_dashes --all` (`EXIT=0`).
- `docs/qa/KAN-925/changed-files-manifest.txt`: SHA-256 manifest verified via `uv run kanban-ctl verify-qa-packets --ticket KAN-925 --refresh-manifests`.
