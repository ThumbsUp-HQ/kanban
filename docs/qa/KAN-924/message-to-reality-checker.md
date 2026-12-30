# Verification Proof Packet: KAN-924

Ticket: KAN-924 ([DESIGN-AUDIT-02a] Fail closed on missing capabilities in drawer permissions, IssueSurface, and IssueHeader)
Branch: `feat/KAN-924-fix` (rebased/forked from local `main` at `de0b630ff`, post-`KAN-925-fix` static `PropertiesRail`)
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
UI Specialist Review: [ui-specialist-review.md](./ui-specialist-review.md) (`APPROVED` by `ux-architect` on original `KAN-924`; remediation re-captured all screenshots on post-`KAN-925-fix` `main`)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (5/5 files, 127/127 tests passed, zero `act(...)` stderr warnings; 99.35% Stmts / 95.77% Branch / 99.41% Funcs / 99.86% Lines, `EXIT_CODE: 0`)
Build & Lint Results: [build-check.txt](./build-check.txt) (`typecheck`, `lint --max-warnings 0`, `build`, `check_no_dashes --all` all `EXIT_CODE: 0`)
Cumulative Diff: [git-diff.patch](./git-diff.patch)

## Turn-1 Primary Source Files

Summed Turn-1 line count: `344` lines (`<= 350` cap, zero compression risk).

| File | Range | Lines | DoD Clause & Verified Implementation |
| --- | --- | ---: | --- |
| `kanban/web/src/features/drawer/permissions.ts` | `L23-L38` | 16 | Fail-closed `canModifyIssueField`: returns `false` when `!issue` (`L27`) or when neither `editable_fields` nor `capabilities` grants modification (`L37`). |
| `kanban/web/src/features/drawer/permissions.ts` | `L48-L80` | 33 | Fail-closed `hasIssuePermission` + `VIEWER` read alias: maps `VIEWER` alongside `VIEW`/`EDIT` strictly to `issue:view`/`field:view*` (`L60-L66`); returns `false` when neither `issue_permissions` nor `capabilities` permits (`L52`, `L79`). |
| `kanban/web/src/features/drawer/IssueSurface.tsx` | `L214-L216` | 3 | `normalizeIssueDetail` early return requires `Array.isArray(candidate.capabilities)` (`L214`). |
| `kanban/web/src/features/drawer/IssueSurface.tsx` | `L247-L249` | 3 | `normalizeIssueDetail` defaults missing `capabilities` to `[]` (`L248`). |
| `kanban/web/src/features/drawer/IssueSurface.tsx` | `L1126-L1129` | 4 | Derives `canTransition`, `canEdit`, `canComment`, and `canAssign` strictly via `hasIssuePermission` and `canModifyIssueField`. |
| `kanban/web/src/features/drawer/IssueSurface.tsx` | `L1819-L1826` | 8 | Removes fabricated `currentUserCapabilities` bypass from `<IssueHeader>` call. |
| `kanban/web/src/features/drawer/IssueHeader.tsx` | `L53-L59` | 7 | Defaults missing capabilities to `[]` and delegates `canTransition` through `hasIssuePermission(..., 'issue:transition')`. |
| `kanban/web/src/features/drawer/IssueHeader.tsx` | `L233-L235` | 3 | Renders static `<StateBadge testId="header-state-badge" />` when `!canTransition` (inside `canTransition` branch starting at `L209`). |
| `kanban/web/src/features/drawer/IssueHeader.test.tsx` | `L653-L695` | 43 | Verifies `VIEWER` (`['VIEW', 'COMMENT']`) and `['VIEW']`-only fail closed to `header-state-badge`, while `['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']` enables `header-state-select`. |
| `kanban/web/src/features/drawer/IssueSurface.test.tsx` | `L3186-L3212` | 27 | Case 1 (positive): `['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']` retains editable summary, description, and state controls. |
| `kanban/web/src/features/drawer/IssueSurface.test.tsx` | `L3214-L3243` | 30 | Case 2 (negative): `VIEWER` (`['VIEW', 'COMMENT']`) renders zero edit summary, edit description, or state transition controls. |
| `kanban/web/src/features/drawer/IssueSurface.test.tsx` | `L3245-L3279` | 35 | Case 2 (security): omitted `capabilities: undefined` fails closed in split mode with zero edit, transition, comment, or assign controls. |
| `kanban/web/src/features/drawer/IssueSurface.test.tsx` | `L3281-L3332` | 52 | Case 3 (edge): `['VIEW']`-only user renders read-only drawer without comment composer (`comment-composer` and `placeholder=/add a comment/i` are `null`), showing `activity-readonly-banner`, `header-state-badge`, and zero mutation affordances. |
| `docs/qa/KAN-924/unit-test-results.txt` | `L1-L44` | 44 | Verbatim Vitest command starting line 1 with `$ NO_COLOR=1 pnpm --dir kanban/web exec vitest run --silent=passed-only ... --coverage` (`0` `act(...)` warnings, 5/5 files, 127/127 passed; `IssueHeader.tsx` 100/99.12/100/100, `IssueSurface.tsx` 99.27/95.02/99.34/99.84, `permissions.ts` 100/100/100/100, `EXIT_CODE: 0`). |
| `docs/qa/KAN-924/build-check.txt` | `L1-L36` | 36 | Verbatim output starting line 1 with `$ pnpm --dir kanban/web run typecheck && ...` with explicit `EXIT_CODE: 0` for `typecheck`, `lint` (`--max-warnings 0`), `build`, and `uv run python -m scripts.check_no_dashes --all`. |

## Turn-2 Visual Proof Screenshots

All 9 screenshots were freshly captured on top of local `main` (`de0b630ff`, post-`KAN-925-fix` static `PropertiesRail`) via hermetic local Vite preview (`vite preview`) with mocked `/api/v1/*` routes, authenticated `/api/v1/auth/session`, and a healthy open WebSocket stub (`0` `.realtime-status-chip` banners: zero `"Reconnecting..."` and zero `"Offline"` notices).

- `docs/qa/KAN-924/screenshots/viewer-readonly-desktop-light.png` (`1440x900` Light, `['VIEW', 'COMMENT']`: static `Backlog` header badge, zero edit pencil, zero `Edit description`, static read-only `PropertiesRail` with zero `<select>` chevrons or `<input>` date borders)
- `docs/qa/KAN-924/screenshots/viewer-readonly-desktop-dark.png` (`1440x900` Dark, `['VIEW', 'COMMENT']`: same fail-closed static header, prose, and `PropertiesRail` in Dark mode)
- `docs/qa/KAN-924/screenshots/viewer-readonly-mobile-light.png` (`390x844` Light, `['VIEW', 'COMMENT']`: mobile single-column read-only header badge, static summary, description, and quick properties bar)
- `docs/qa/KAN-924/screenshots/viewer-readonly-mobile-dark.png` (`390x844` Dark, `['VIEW', 'COMMENT']`: mobile Dark read-only drawer with zero overflow or status banner)
- `docs/qa/KAN-924/screenshots/member-editable-desktop-light.png` (`1440x900` Light, `['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`: editable `Backlog` `<select>`, `Edit summary` pencil, `Edit description` button, and interactive `PropertiesRail`)
- `docs/qa/KAN-924/screenshots/member-editable-desktop-dark.png` (`1440x900` Dark, `['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`: editable Dark desktop drawer and rail)
- `docs/qa/KAN-924/screenshots/member-editable-mobile-light.png` (`390x844` Light, `['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`: editable mobile Light drawer)
- `docs/qa/KAN-924/screenshots/member-editable-mobile-dark.png` (`390x844` Dark, `['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`: editable mobile Dark drawer)
- `docs/qa/KAN-924/screenshots/viewer-view-only-no-composer-desktop-light.png` (`1440x900` Light, `['VIEW']`-only: scrolled to Comments/Activity showing `"You have read-only access and cannot post comments on this work item."` right above `WORKPAD`, zero comment composer, zero `<textarea>`, static `Backlog` badge, and static read-only `PropertiesRail`)

## Additional Proof Artifacts

- `docs/qa/KAN-924/git-diff.patch` (`L1-L1036`): cumulative `KAN-924` diff combining original merge `9bf11d7de` (14 source/test files) plus the `KAN-924-fix` `IssueSurface.test.tsx` delta.
- `kanban/web/src/features/drawer/SummaryField.tsx` (`L205-L215`): already gated on `canModifyIssueField(issue, 'summary')` (fails closed automatically).
- `kanban/web/src/features/activity/ActivitySection.tsx` (`L666-L685`): real `<CommentComposer>` gating via `hasIssuePermission(issue, 'issue:comment')` with `activity-readonly-banner` fallback.
- `kanban/web/src/features/drawer/__tests__/permissions.test.ts` (`L21-L55`): positive, negative, and `undefined` fail-closed tests (`100%` coverage).
- `kanban/web/src/features/drawer/IssueSurface.test.tsx` (`L3334-L3398`): cached `issues` list/paged/empty `placeholderData` fail-closed test (covers `IssueSurface.tsx` `L433-L446`).
- `kanban/web/src/features/drawer/IssueSurface.tsx` (`L1215-L1225`, `L1305-L1322`, `L1554-L1566`, `L1775-L1785`, `L1844-L1852`, `L1890-L1910`, `L2128-L2140`, `L2210-L2218`, `L2250-L2275`, `L2388-L2398`): all remaining gated controls (`Edit description`, `split-edit-btn`, `rework-reset-btn`, `quick-props-state-select`, `split-state-select`, `split-add-comment-btn`, `split-assign-btn`, `split-assign-to-me-btn`).
- `docs/qa/KAN-924/changed-files-manifest.txt`: SHA-256 proof packet manifest refreshed via `kanban-ctl verify-qa-packets --ticket KAN-924 --refresh-manifests`.

## Scope Notes

- Touched only `kanban/web/src/features/drawer/IssueSurface.test.tsx` (explicit `Case 1`/`Case 2`/`Case 3` labels, `hasIssuePermission`-backed `ActivityMock` with `queryByPlaceholderText` + `queryByTestId` assertions in Case 3, and `placeholderData` paged-query branch coverage) and `docs/qa/KAN-924/`.
- `unit-test-results.txt` runs the 5 pure drawer suites (`permissions.test.ts`, `IssueHeader.test.tsx`, `IssueSurface.test.tsx`, `IssueSurfaceSplitMasterDetail.test.tsx`, `drawerCoverage.test.tsx`) with `--silent=passed-only` so TanStack Query's pre-existing `useCachedAirGapMode` `[["system","status"]]: No queryFn` stderr notice does not bloat the log; zero `act(...)` warnings occur in any of the 5 files (verified un-silenced prior to capture).
- Zero destructive or administrative probes were executed against `k.hackedyour.info` or `192.168.1.101`; all screenshots used hermetic local Vite preview and mocked API routes.
