# Verification Proof Packet: KAN-925 (r3)

Ticket: KAN-925 ([DESIGN-AUDIT-02b] Fail closed on VIEWER capabilities in PropertiesRail, IssueOverflowMenu, and LinkGraphAction)
Branch: `fix/kan925-r2` (branched from local `main` at `efc5fe1cd`)
Primary Source Excerpts: [primary-source-excerpts.md](./primary-source-excerpts.md) (76 lines, `<85` cap)
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
UI Specialist Review: [ui-specialist-review.md](./ui-specialist-review.md)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (4/4 files, 85/85 tests passed; 98.24% Stmts / 95.57% Branch / 99.08% Funcs / 98.89% Lines; `permissions.ts` 100%; `EXIT=0`)
Build & Lint Results: [build-check.txt](./build-check.txt) (`typecheck`, `lint`, `build`, `check_no_dashes --all` all `EXIT=0`)
Commit-Scoped Diff: [git-diff.patch](./git-diff.patch)

## Remediation Summary (r3)

1. Verified fail-closed capability gating in `PropertiesRail.tsx`, `IssueOverflowMenu.tsx`, and `LinkGraphAction.tsx` with zero fail-open capability literals (`AssigneesRow.tsx` untouched).
   - `IssueOverflowMenu.tsx` (`L42-L46`): normalizes non-array `capabilities` to `[]` and gates `canCopy` (`issue:copy`), `canArchive` (`issue:archive`), and `canDelete` (`issue:delete`) through `hasIssuePermission`, omitting edit/archive/delete items and gating `MakeCopyDialog` / `DeleteBlastRadiusModal` open props cleanly.
   - `PropertiesRail.tsx` (`L137-L156`): normalizes non-array `capabilities` to `[]` and routes all edit flags through `hasIssuePermission` / `canModifyIssueField` and mutations through `runIfAllowed`.
   - `LinkGraphAction.tsx` (`L61-L62`): normalizes non-array `capabilities` to `[]` and gates `canEdit` via `hasIssuePermission(..., 'issue:link')`.
2. Expanded `kanban/web/src/features/drawer-actions/IssueOverflowMenu.test.tsx`:
   - Added `'VIEWER'` literal capability case to the fail-closed matrix.
   - Added explicit test asserting `Unarchive`, `Make a copy`, and `Delete...` are omitted for `VIEWER` (`['VIEW', 'COMMENT']`) even when `archived_at` is set and `editable_fields` is permissive.
   - Cleaned up a stray duplicate assertion string in the unarchive test.
3. Captured and visually inspected Desktop `1440x900` Light and Dark VIEWER rail + overflow menu screenshots in `docs/qa/KAN-925/screenshots/` against the local built preview with mocked `/api/v1/auth/session` and WebSocket (zero offline/reconnecting banners, zero console/page errors).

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

- `docs/qa/KAN-925/unit-test-results.txt`: verbatim Vitest + v8 coverage output (`4/4` files, `85/85` tests, `98.24%` Stmts / `95.57%` Branch / `99.08%` Funcs / `98.89%` Lines, `EXIT=0`).
- `docs/qa/KAN-925/build-check.txt`: verbatim `typecheck`, `lint`, `build`, and `check_no_dashes --all` (`EXIT=0`).
- `docs/qa/KAN-925/changed-files-manifest.txt`: SHA-256 manifest computed last and verified with `sha256sum -c`.
