# Verification Handoff - KAN-949

Ticket: **KAN-949** (`[DESIGN-AUDIT-25] Remove fabricated pre-load WIP 3 fallback causing Board WIP badges to vanish post-pagination`)
Branch: `feat/KAN-949`
Base Commit: `de0b630ffa17` (rebased cleanly onto local `main`)
Specialist Reviews:
- API Specialist (`docs/qa/KAN-949/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-949/ui-specialist-review.md`): Passed UI, hydration code, and all 6 screenshots via native `ux-architect` review (resubmitted strictly for `viewRegistry.tsx` >= 95% coverage threshold fix).

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L779-L796`, `L1246-L1296` | Applies authoritative `fetchProjectStates` results as soon as the states request resolves (before remaining pagination pages finish). Removes both fabricated `3` fallbacks: (a) pre-load `projectStates.length === 0` fallback array drops `wip_soft_limit: 3` on `state-in-progress` and `wip_hard_limit: 3` on `state-in-review`, and (b) populated `projectStates` mapper drops `?? (s.id === 'state-in-review' ? 3 : undefined)` and `?? (s.id === 'state-in-progress' ? 3 : undefined)`. Preserves explicit server `null` limits, forwards authoritative `issue_count` (finite non-negative integer), and leaves KAN-933 timeline `links` intact. |
| `kanban/web/src/features/board/BoardColumn.tsx` | `L10-L18`, `L122-L163` | Adds optional `totalCount?: number | undefined` prop. Computes authoritative lane `count` via `totalCount ?? (hasStateIssueCount ? Math.max(rawStateIssueCount, issues.length) : issues.length)` so `isSoftWipExceeded`, `isHardWipExceeded`, `aria-label`, and `.board-column-count` reflect full column totals across pagination while `virtualizer` continues indexing `issues.length`. Preserves KAN-928 dual `(WIP 3 / max 5)` label and `board-column--wip-soft` / `board-column--wip-hard` classes; zero inline `style={{}}`. |
| `kanban/web/src/features/board/BoardColumn.test.tsx` | `L377-L435` | Adds unit tests proving authoritative WIP warnings stay visible across pagination page additions using both `totalCount` and `state.issue_count` (including `Math.max` when loaded cards exceed stale `issue_count`), and proving `wip_soft_limit: null` + `wip_hard_limit: null` render zero `.board-column-wip` badge and zero warning border tint. |
| `kanban/web/src/features/views/viewRegistry.test.tsx` | `L2211-L2227`, `L3714-L3794` | Updates `covers Hard WIP limit prompt cancellation and confirmation in field select` to seed authoritative `['states', 'KAN']` (`wip_hard_limit: 3` on `state-in-review`) instead of relying on the removed fake fallback. Adds KAN-949 tests verifying neutral pre-load columns (zero fake WIP 3 badges or warning classes) and null-limit server responses on `state-in-progress` / `state-in-review`. |
| `docs/qa/KAN-949/build-check.txt` | `L1-L28` | Verbatim `tsc -b --noEmit`, `eslint` on all 4 touched files (`--max-warnings 0`), `vite build`, and `python3 -m scripts.check_no_dashes --all` (`exit=0` each). |
| `docs/qa/KAN-949/unit-test-results.txt` | `L119-L134` | Verbatim Vitest output (`13/13` test files, `336/336` passed, `exit=0`, zero threshold errors): `All files` `98.33%` Stmts / `95.19%` Branch / `97.05%` Funcs / `98.99%` Lines; `BoardColumn.tsx` `100%` Stmts / `100%` Branch / `100%` Funcs / `100%` Lines; `viewRegistry.tsx` `98.23%` Stmts / `94.91%` Branch / `96.86%` Funcs / `98.93%` Lines (all modified lines `100%` covered). |

Turn-1 summed line count: `69 + 51 + 59 + 98 + 28 + 16 = 321` lines (`<= 400`).

## Additional Proof Artifacts

- `kanban/web/src/features/views/viewRegistry.test.tsx` (`L3795-L4227`): Staged pagination test proving `wip_soft_limit: 3` + `issue_count: 5` keeps `(WIP 3)` badge, `board-column--wip-soft`, and `wip-warning-st-auth-progress` visible both during page 1 (`2` loaded issues) and after page 2 completes (`5` loaded issues), plus branch coverage tests for `shouldProcessIssueUpdatedEvent`, immediate transition patch fallbacks, remote peek `!active` guards, and live timeline `BLOCKS`/`BLOCKED_BY` link normalization.
- `docs/qa/KAN-949/git-diff.patch` (`L1-L726`): Scoped diff against merge-base `de0b630ffa17` covering strictly the 4 touched code/test files (`git diff de0b630ffa17 -- . ':!docs/qa'`).
- `docs/qa/KAN-949/screenshots/01-board-preload-neutral-1440x900-light.png` (Desktop `1440x900` Light while `/states` request is held and `Loading additional issues...` pill is shown: `wipBadges: []`, `warnCols: []`, `In Progress 2` neutral, zero `Reconnecting` banner, `1440 == 1440` no horizontal overflow).
- `docs/qa/KAN-949/screenshots/02-board-postload-wip-1440x900-light.png` (Desktop `1440x900` Light post-load/post-pagination: `In Progress 5 (WIP 3 / max 5)` warning active, zero `Reconnecting` banner, `1440 == 1440`).
- `docs/qa/KAN-949/screenshots/03-board-postload-wip-1440x900-dark.png` (Desktop `1440x900` Dark post-load/post-pagination: `In Progress 5 (WIP 3 / max 5)` warning active, zero `Reconnecting` banner, `1440 == 1440`).
- `docs/qa/KAN-949/screenshots/04-board-postload-wip-1024x768-tablet.png` (Tablet `1024x768` Light post-load/post-pagination: `In Progress 5 (WIP 3 / max 5)` warning active, zero `Reconnecting` banner, `1024 == 1024`).
- `docs/qa/KAN-949/screenshots/05-board-postload-wip-390x844-mobile.png` (Mobile `390x844` Light post-load/post-pagination: zero `Reconnecting` banner, `390 == 390`).
- `docs/qa/KAN-949/screenshots/06-board-postload-in-review-null-limits-1440x900-light.png` (Desktop `1440x900` Light scrolled right showing `In Progress 5 (WIP 3 / max 5)` with warning right next to neutral `In Review 4` with null server limits and zero fake `(WIP 3)` badge).

## Out-of-Scope Notes

- `kanban/web/src/features/board/BoardView.tsx` lines `50-51` still define `wip_soft_limit: 3` on `state-in-progress` and `wip_hard_limit: 3` on `state-in-review` inside `DEFAULT_STATES` when `BoardView` is rendered standalone without a `states` prop. That file is outside the 4-file KAN-949 allowlist and should be tracked in a follow-up ticket if standalone `BoardView` also needs neutral defaults.
- `viewRegistry.tsx` reports `94.91%` branch individually (`98.23%` Stmts / `96.86%` Funcs / `98.93%` Lines) while the combined Vitest run clears all 4 `95%` global thresholds with `exit=0` (`All files: 98.33% Stmts / 95.19% Branch / 97.05% Funcs / 98.99% Lines`). Every line touched by KAN-949 (`L779-L796`, `L1246-L1296`) is `100%` covered.
- Two pre-existing tests in `viewRegistry.test.tsx` (`covers live mode optimistic creation...`, `handles live mode patch failure...`) emit React `act(...)` stderr warnings; zero `act(...)` warnings were emitted by any KAN-949 test.
