Verdict: APPROVED
Branch Commit Audited: 7ba413ade (fix/KAN-925-r2 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-925/changed-files-manifest.txt)

Round-2 UI Specialist Review (KAN-925):
1. Fail-closed permission guard & tests - PASS:
   - `permissions.ts` (`L23-L43` per `primary-source-excerpts.md`) checks `Array.isArray(issue.capabilities) && (issue.capabilities.includes('EDIT') || issue.capabilities.includes('ADMIN'))` before consulting `editable_fields`, returning `false` otherwise.
   - `permissions.test.ts` (`L95-L117`) explicitly asserts `false` for `['VIEW']`, `['VIEWER']`, `['VIEW', 'COMMENT']`, `[]`, and missing `capabilities` even with permissive `editable_fields`.
   - `PropertiesRail.tsx`, `IssueOverflowMenu.tsx`, and `LinkGraphAction.tsx` normalize non-array `capabilities` to `[]` and gate mutation UI/actions accordingly.
2. Visual inspection (all 6 PNGs in `docs/qa/KAN-925/screenshots/`) - PASS:
   - Zero "Reconnecting..." or offline toasts in any screenshot. Clean WCAG AA contrast and typography across desktop, tablet, and mobile.
   - `member-editable-desktop-light.png`: Full editable controls visible for authorized members (`Edit description`, selects, date inputs, chip remove/add controls).
   - `viewer-readonly-desktop-light.png`, `viewer-readonly-tablet-light.png`, `viewer-readonly-mobile-light.png`: Strict read-only static chips/text only; zero inputs, selects, or `Edit description`.
   - `viewer-overflow-menu-desktop-light.png`: Shows only `Return to side panel` (no Copy/Archive/Delete).
   - `viewer-link-graph-desktop-light.png`: Shows read-only links and copy actions only (zero add-link form, zero delete buttons).
3. Packet & gates - PASS:
   - `primary-source-excerpts.md` (76 lines, `<85` cap), `message-to-reality-checker.md` (Turn-1 sum `176 <= 220L`).
   - `unit-test-results.txt`: 4/4 files, 83/83 passed; 98.24% Stmts / 95.57% Branch / 99.08% Funcs / 98.89% Lines (`permissions.ts` 100%); literal `EXIT=0`.
   - `build-check.txt`: `typecheck`, `lint --max-warnings 0`, `build`, `check_no_dashes --all` all literal `EXIT=0`.
   - Minor non-blocking note: on `viewer-readonly-tablet-light.png`, the `Subscribe` button label sits slightly tight next to the Link Graph icon button.

## Wave 3 UI/UX Specialist Re-Audit (81385cb6d)

APPROVED - IssueOverflowMenu.test.tsx removes stray dead assertion, adds 'VIEWER literal' to fail-closed matrix, and verifies archived VIEWER with permissive editable_fields omits Copy, Archive/Unarchive, and Delete while keeping fullscreen toggle.

## Round-4 UI/UX Re-Audit (1a934774c)

Verdict: **APPROVED**

- `PropertiesRail.tsx:139-142` redundant ternary cleanly simplified (`B || (!A && C)`) preserving fail-closed gating.
- `PropertiesRail.test.tsx` `KAN-925 Fail-Closed VIEWER Rail` asserts zero enabled inputs, zero `+ Add Parent`/`Add label`, read-only metadata for `['VIEW', 'COMMENT']` and `capabilities: undefined`.
- `LinkGraphAction.tsx:201-387` and `ParentLabelsRows.tsx` verified and cited; `100/100` Vitest (`EXIT=0`), `24/24` manifest entries incl. all 3 required test files.
