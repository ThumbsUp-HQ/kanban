# Verification Proof Packet: KAN-924

## First Step for `reality-checker`: Visually Inspect Screenshots via `repo_view_image`

Call `repo_view_image` on all **7** canonical PNG screenshots in `docs/qa/KAN-924/screenshots/` before auditing code or test logs:

1. `docs/qa/KAN-924/screenshots/viewer-readonly-desktop-light.png` (`1440x900` Light, `['VIEW', 'COMMENT']`: static `Backlog` header badge, zero edit pencil, zero `Edit description`, static read-only `PropertiesRail` with zero `<select>` chevrons or `<input>` date borders)
2. `docs/qa/KAN-924/screenshots/viewer-readonly-desktop-dark.png` (`1440x900` Dark, `['VIEW', 'COMMENT']`: same fail-closed static header, prose, and `PropertiesRail` in Dark mode)
3. `docs/qa/KAN-924/screenshots/viewer-readonly-tablet-light.png` (`768x1024` Light, `['VIEW', 'COMMENT']`: freshly captured on `fix/kan924-drift` (`348be2e54`) via Playwright + Vite preview; static `Backlog` header badge, zero edit pencil, zero `Edit description`, clean tablet spacing, zero clipping, `0` `.realtime-status-chip` banners)
4. `docs/qa/KAN-924/screenshots/viewer-readonly-mobile-light.png` (`390x844` Light, `['VIEW', 'COMMENT']`: mobile single-column read-only header badge, static summary, description, and quick properties bar)
5. `docs/qa/KAN-924/screenshots/viewer-readonly-mobile-dark.png` (`390x844` Dark, `['VIEW', 'COMMENT']`: mobile Dark read-only drawer with zero overflow or status banner)
6. `docs/qa/KAN-924/screenshots/member-editable-desktop-light.png` (`1440x900` Light, `['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`: editable comparison with `Backlog` `<select>`, `Edit summary` pencil, `Edit description` button, and interactive `PropertiesRail`)
7. `docs/qa/KAN-924/screenshots/viewer-view-only-no-composer-desktop-light.png` (`1440x900` Light, `['VIEW']`-only: Activity timeline showing `"You have read-only access and cannot post comments on this work item."` right above `WORKPAD`, zero comment composer, zero `<textarea>`, static `Backlog` badge, and static read-only `PropertiesRail`)

> **CSP Note:** During Playwright verification against Vite preview, the 2 browser console notices about `'img-src' contains an invalid source: 'data:image/png'` / `'data:image/webp'` originate from the test/preview header constant in `kanban/web/e2e/support/csp.ts:6` (`PRODUCTION_CSP`), NOT from `kanban/web/index.html`. Zero application/page errors (`otherErrors: 0`) occurred.

## Packet Summary

- Ticket: **KAN-924** (`[DESIGN-AUDIT-02a] Fail closed on missing capabilities in drawer permissions, IssueSurface, and IssueHeader`)
- Branch: `fix/kan924-drift` (based on `348be2e54`)
- API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
- UI Specialist Review: [ui-specialist-review.md](./ui-specialist-review.md) (preserved intact for fresh replacement against merged HEAD)
- Primary Source Excerpts: [primary-source-excerpts.md](./primary-source-excerpts.md) (`211` lines, generated straight from disk, `EXCERPT_MISMATCHES=0`)
- Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (`84` lines; `5/5` files, `140/140` tests passed; `permissions.ts` `100/100/100/100`, `IssueHeader.tsx` `100/96.72/100/100`, `EXIT=0`)
- Build & Lint Results: [build-check.txt](./build-check.txt) (`49` lines; `typecheck`, `eslint --max-warnings 0` on touched files, `build`, `check_no_dashes --all`, `check_docs_taxonomy` all `EXIT=0`)
- Cumulative Diff: [git-diff.patch](./git-diff.patch) (`1036` lines)
- Manifest: [changed-files-manifest.txt](./changed-files-manifest.txt) (**19** entries: 14 files in `docs/qa/KAN-924/` + 5 source/test files; verified via `sha256sum -c`, `0 FAILED`)

## Exact Source & Test File Line Counts

| File | Total Lines (`wc -l`) | Role |
| --- | ---: | --- |
| `kanban/web/src/features/drawer/permissions.ts` | 85 | Fail-closed `canModifyIssueField` (`L24-L43`) and `hasIssuePermission` (`L53-L85`) |
| `kanban/web/src/features/drawer/IssueHeader.tsx` | 328 | Defaults missing capabilities to `[]` (`L55-L68`); static `header-state-badge` when `!canTransition` (`L214-L241`) |
| `kanban/web/src/features/drawer/IssueSurface.tsx` | 2792 | `normalizeIssueDetail` requires `Array.isArray(candidate.capabilities)` (`L263-L270`) and defaults to `[]` (`L297-L304`); derives gates (`L1314-L1320`); removes fabricated `currentUserCapabilities` bypass (`L2013-L2024`) |
| `kanban/web/src/features/drawer/SummaryField.tsx` | 239 | Gates edit summary button on `canModifyIssueField(issue, 'summary')` (`L204-L212`) |
| `kanban/web/src/features/activity/ActivitySection.tsx` | 755 | Gates `CommentComposer` on `hasIssuePermission(issue, 'issue:comment')` (`L729-L746`) |
| `kanban/web/src/features/drawer/__tests__/permissions.test.ts` | 125 | `6` tests covering precedence, legacy fallback, `VIEWER` + permissive `editable_fields`, and `null`/`undefined` fail-closed |
| `kanban/web/src/features/drawer/IssueHeader.test.tsx` | 768 | `16` tests including `VIEWER`, `['VIEW', 'COMMENT']`, and `['VIEW']`-only fail-closed assertions |
| `kanban/web/src/features/drawer/IssueSurface.test.tsx` | 4032 | `79` tests including `KAN-924` Cases 1-3 and cached `placeholderData` fail-closed test |

## Case-Level Test Mapping

| Case / DoD Clause | Test File & Line Range | Verified Assertion |
| --- | --- | --- |
| Fail-closed `canModifyIssueField` (requires `EDIT`/`ADMIN` capability even if `editable_fields` is permissive) | `kanban/web/src/features/drawer/__tests__/permissions.test.ts` (`L21-L48`, `L95-L124`) | Missing/viewer capabilities return `false`; `null`/`undefined` issue returns `false`. |
| Fail-closed `hasIssuePermission` + `VIEWER` read alias | `kanban/web/src/features/drawer/__tests__/permissions.test.ts` (`L49-L94`) | `VIEW`/`VIEWER`/`EDIT` grant only `issue:view`/`field:view*`; missing capabilities return `false`. |
| `IssueHeader` fails closed when capabilities are omitted, `['VIEW', 'COMMENT']`, or `['VIEW']`-only | `kanban/web/src/features/drawer/IssueHeader.test.tsx` (`L634-L680`) | Renders static `header-state-badge` (no `header-state-select`). |
| Case 1 (positive): `['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']` retains editable controls | `kanban/web/src/features/drawer/IssueSurface.test.tsx` (`L3313-L3341`) | Editable summary, description, and state controls remain interactive. |
| Case 2 (negative): `VIEWER` (`['VIEW', 'COMMENT']`) renders zero mutation controls | `kanban/web/src/features/drawer/IssueSurface.test.tsx` (`L3342-L3372`) | Zero edit summary, edit description, or state transition controls rendered. |
| Case 2 (security): `capabilities: undefined` fails closed in split mode | `kanban/web/src/features/drawer/IssueSurface.test.tsx` (`L3373-L3408`) | Zero edit, transition, comment, or assign controls when capabilities are omitted. |
| Case 3 (edge): `['VIEW']`-only renders read-only drawer without comment composer | `kanban/web/src/features/drawer/IssueSurface.test.tsx` (`L3409-L3463`) | Shows `activity-readonly-banner` and `header-state-badge`; hides comment composer and mutation affordances. |
| Cached list `placeholderData` without capabilities fails closed | `kanban/web/src/features/drawer/IssueSurface.test.tsx` (`L3464-L3520`) | Partial cached summary payload lacking `capabilities` stays read-only until full payload loads. |

## Remaining Gated Controls in `IssueSurface.tsx`

- `rework-reset-btn`: `L1413`
- `quick-props-state-select`: `L1507`, `L2060`
- `Edit description`: `L1755-L1758`, `L2298-L2301`
- `split-edit-btn`: `L1975-L1977`
- `split-add-comment-btn`: `L2379-L2380`
- `split-state-select`: `L2418-L2419`
- `split-assign-btn`: `L2439`
- `split-assign-to-me-btn`: `L2558-L2559`

## Coverage & Drift Notes

- `permissions.ts`: **100% Stmts / 100% Branch / 100% Funcs / 100% Lines** (`EXIT=0` under strict default 95% thresholds).
- `IssueHeader.tsx`: **100% Stmts / 96.72% Branch / 100% Funcs / 100% Lines** (`EXIT=0` under strict default 95% thresholds).
- `IssueSurface.tsx`: **98.82% Stmts / 93.88% Branch / 99.37% Funcs / 99.32% Lines**. Subsequent commits (`bd7892210`, `df7872e4a` for `KAN-984`/`KAN-985`) added `isEventInsideDismissGuard` and `isClearVetoModalOpen`/`isHumanUser` branches to `IssueSurface.tsx`, lowering its branch coverage from `95.02%` to `93.88%`. `IssueSurface.test.tsx` was intentionally left unmodified during this `KAN-924` drift refresh to avoid drifting `KAN-984`/`KAN-985` QA manifests. All `KAN-924` fail-closed capability lines are intact and covered.
- `git-diff.patch` preserves the cumulative `KAN-924` diff (`1036` lines).
- Zero destructive or administrative probes were executed against `k.hackedyour.info` or `192.168.1.101`; all screenshots used hermetic local Vite preview with mocked API routes.
