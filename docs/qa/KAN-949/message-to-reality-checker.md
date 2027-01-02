# Verification Handoff - KAN-949

## First Step: Visual Inspection (`repo_view_image`)

Inspect all 7 freshly captured Playwright screenshots below via `repo_view_image` before reading code or logs:

1. `docs/qa/KAN-949/screenshots/01-board-preload-neutral-1440x900-light.png` (Desktop `1440x900` Light, pre-load with `/states` held and `Loading additional issues...` pill visible: `wipBadges: []`, `warnCols: []`, zero `Reconnecting`/`Offline` banner, `1440 == 1440`)
2. `docs/qa/KAN-949/screenshots/02-board-postload-wip-1440x900-light.png` (Desktop `1440x900` Light, post-pagination: `In Progress 5 (WIP 3 / max 5)` warning active, zero `Reconnecting`/`Offline` banner, `1440 == 1440`)
3. `docs/qa/KAN-949/screenshots/03-board-postload-wip-1440x900-dark.png` (Desktop `1440x900` Dark, post-pagination: crisp dark-mode amber warning on `In Progress 5 (WIP 3 / max 5)`, zero `Reconnecting`/`Offline` banner, `1440 == 1440`)
4. `docs/qa/KAN-949/screenshots/04-board-postload-wip-1024x768-tablet.png` (Tablet `1024x768` Light, post-pagination: `In Progress 5 (WIP 3 / max 5)` warning active, zero `Reconnecting`/`Offline` banner, `1024 == 1024`)
5. `docs/qa/KAN-949/screenshots/05-board-postload-wip-390x844-mobile-light.png` (Mobile `390x844` Light, post-pagination: crisp responsive layout, zero `Reconnecting`/`Offline` banner, `390 == 390`)
6. `docs/qa/KAN-949/screenshots/06-board-postload-wip-390x844-mobile-dark.png` (Mobile `390x844` Dark, post-pagination: crisp dark contrast, zero `Reconnecting`/`Offline` banner, `390 == 390`)
7. `docs/qa/KAN-949/screenshots/07-board-postload-in-review-null-limits-1440x900-light.png` (Desktop `1440x900` Light scrolled right: `In Progress 5 (WIP 3 / max 5)` active amber warning beside neutral `In Review 4` with server `null` limits and zero fake `(WIP 3)` badge, `1440 == 1440`)

Ticket: **KAN-949** (`[DESIGN-AUDIT-25] Remove fabricated pre-load WIP 3 fallback causing Board WIP badges to vanish post-pagination`)
Branch: `fix/kan949-drift`
Base Commit: `348be2e544aee99a58ff67fe2ef41e95dd935326` (drift-refresh verification against current `main`)
Specialist Reviews:
- API Specialist (`docs/qa/KAN-949/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-949/ui-specialist-review.md`): Preserved intact from prior `ux-architect` approval for fresh replacement against merged HEAD.

## Exact File Line Counts & Primary Source Mapping

| File | Total Lines | Key Range(s) | DoD Clause & Verified Evidence |
| :--- | :--- | :--- | :--- |
| `kanban/web/src/features/views/viewRegistry.tsx` | `2572` | `L779-L797`, `L1246-L1296` | Applies authoritative `fetchProjectStates` results immediately on resolution before remaining pagination pages settle. Removes both fabricated `3` fallbacks (pre-load `projectStates.length === 0` array and populated `projectStates` mapper). Preserves explicit server `null` limits and forwards finite non-negative `issue_count`. |
| `kanban/web/src/features/board/BoardColumn.tsx` | `343` | `L10-L18`, `L122-L163` | Adds optional `totalCount?: number | undefined` and computes lane `count` via `totalCount ?? (hasStateIssueCount ? Math.max(rawStateIssueCount, issues.length) : issues.length)` so WIP warnings, `aria-label`, and `.board-column-count` reflect full totals across pagination while `useVirtualizer` indexes loaded cards. Preserves dual `(WIP 3 / max 5)` label and warning classes; zero JSX inline `style={{}}`. |
| `kanban/web/src/features/board/BoardView.tsx` | `724` | `L47-L53` | Removes fabricated `wip_soft_limit: 3` (`state-in-progress`) and `wip_hard_limit: 3` (`state-in-review`) from standalone `DEFAULT_STATES`. Zero fabricated WIP `3` defaults remain anywhere in production `kanban/web/src/`. |
| `kanban/web/src/features/board/BoardColumn.test.tsx` | `435` | `L377-L435` | Unit tests proving authoritative WIP warnings stay visible across pagination via `totalCount` and `state.issue_count` (including `Math.max` when loaded cards exceed stale `issue_count`), and proving `null` limits render zero `.board-column-wip` badge or warning tint. |
| `kanban/web/src/features/views/viewRegistry.test.tsx` | `4227` | `L2180-L2227`, `L3715-L3795` | Seeds authoritative `['states', 'KAN']` in the Hard WIP prompt test instead of relying on removed fake fallback; adds KAN-949 tests verifying neutral pre-load columns and server `null`-limit responses. |
| `docs/qa/KAN-949/primary-source-excerpts.md` | `316` | `L1-L316` | Programmatically extracted verbatim code/test excerpts verified against disk (`EXCERPT_MISMATCHES=0`), including cleaned `BoardView.tsx:47-53` `DEFAULT_STATES` with zero `wip_soft_limit`/`wip_hard_limit`. |
| `docs/qa/KAN-949/build-check.txt` | `33` | `L1-L33` | Verbatim `tsc -b --noEmit`, `eslint --max-warnings 0` on all 5 touched files (incl. `BoardView.tsx`), `vite build`, `python3 -m scripts.check_no_dashes --all`, and `python3 -m scripts.check_docs_taxonomy` (`exit=0` each). |
| `docs/qa/KAN-949/unit-test-results.txt` | `132` | `L98-L132` | Verbatim Vitest (`13/13` files, `342/342` tests, `exit=0`) plus Playwright multi-viewport audit and verbatim console error log (`PLAYWRIGHT_EXIT=0`). |
| `docs/qa/KAN-949/git-diff.patch` | `928` | `L1-L928` | Scoped diff of all 5 KAN-949 code/test files (incl. `BoardView.tsx`) against merge-base `de0b630ffa17`. |

## AST / Case-Level Test Mapping

| DoD Requirement | Test File | Line | Test Case |
| :--- | :--- | :--- | :--- |
| Preserve WIP warning across pagination using `totalCount` / `state.issue_count` / `Math.max` | `BoardColumn.test.tsx` | `L377` | `keeps authoritative WIP warning visible across pagination using totalCount and state.issue_count (KAN-949)` |
| Render zero WIP badge and zero warning tint when both limits are `null` | `BoardColumn.test.tsx` | `L419` | `displays no WIP badge and no warning border tint when both WIP limits are null (KAN-949)` |
| Hard WIP prompt uses authoritative seeded state instead of fake fallback | `viewRegistry.test.tsx` | `L2180` | `covers Hard WIP limit prompt cancellation and confirmation in field select` |
| Neutral pre-load columns without fake WIP 3 badges | `viewRegistry.test.tsx` | `L3722` | `renders neutral columns without fake WIP 3 badges when projectStates have not loaded yet` |
| Null server limits on `state-in-progress` and `state-in-review` render neutral | `viewRegistry.test.tsx` | `L3751` | `displays no WIP badge or warning border when server returns null limits for state-in-progress and state-in-review` |
| Staged pagination preserves authoritative WIP warning badge and count | `viewRegistry.test.tsx` | `L3796` | `preserves authoritative WIP warning badge and count across staged pagination pages` |

## Coverage & Console Audit

- **Vitest (`exit=0`, `13/13` files, `342/342` passed):**
  - `All files`: `98.5%` Stmts / `95.27%` Branch / `97.38%` Funcs / `99.11%` Lines
  - `BoardColumn.tsx`: `100%` Stmts / `100%` Branch / `100%` Funcs / `100%` Lines
  - `BoardView.tsx`: `99.22%` Stmts / `95.56%` Branch / `98.52%` Funcs / `99.58%` Lines
  - `viewRegistry.tsx`: `98.23%` Stmts / `94.95%` Branch / `96.86%` Funcs / `98.93%` Lines (`100%` of modified lines covered)
- **Playwright (`PLAYWRIGHT_EXIT=0`):**
  - `6` console errors logged verbatim in `docs/qa/KAN-949/unit-test-results.txt`: strictly `data:image/png` and `data:image/webp` invalid `img-src` source warnings originating from the test-helper CSP header in `kanban/web/e2e/support/csp.ts:6` (NOT `kanban/web/index.html`).
  - Zero `Reconnecting`, zero `Offline`, zero horizontal overflow across all 7 captures.

## Manifest Reconciliation

`docs/qa/KAN-949/changed-files-manifest.txt` tracks **19** files (`14` files in `docs/qa/KAN-949/` including all `7` screenshots + `5` code/test files), verified with `sha256sum -c` (`0 FAILED`).

## Notes

- Zero fabricated `wip_soft_limit: 3` or `wip_hard_limit: 3` defaults remain anywhere in production `kanban/web/src/` (`grep -rn` across non-test/non-story sources returns 0 matches).
- `viewRegistry.tsx` reports `94.95%` branch individually while the combined targeted suite clears all four `95%` global thresholds (`95.27%` Branch).
