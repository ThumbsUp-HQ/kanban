# UI Specialist Review - KAN-949

- **Ticket:** `KAN-949` (`[DESIGN-AUDIT-25] Remove fabricated pre-load WIP 3 fallback causing Board WIP badges to vanish post-pagination`)
- **Reviewer:** `ux-architect` (Native Custom Subagent - UI Specialist Gate, Round 2 Final Sign-Off)
- **Commit Audited:** `f0a98c724a4fcd59011078c3d43706dbb4bcbfc3` (`feat/KAN-949`)
- **Verdict: APPROVED**

## 1. Round-2 Remediation Verification

Both Round-1 remediation items are resolved in commit `f0a98c724a4fcd59011078c3d43706dbb4bcbfc3`:
- **Coverage & Vitest Threshold Gate (`docs/qa/KAN-949/unit-test-results.txt`, 134 lines):** After rebasing onto `main` (`de0b630ffa17`, resolving the upstream `KAN-950` expectation in `hubsCoverageBooster.test.tsx:2637`) and adding targeted branch coverage tests in `viewRegistry.test.tsx:L3900-L4227`, `13/13` test suites (`336/336` tests, including `hubsCoverageBooster.test.tsx` `69/69`) pass with **`exit=0` and zero Vitest threshold `ERROR:` lines**:
  - **`All files`:** `98.33%` Statements / `95.19%` Branches / `97.05%` Functions / `98.99%` Lines
  - **`BoardColumn.tsx`:** `100%` Statements / `100%` Branches / `100%` Functions / `100%` Lines
  - **`viewRegistry.tsx`:** `98.23%` Statements / `94.91%` Branches / `96.86%` Functions / `98.93%` Lines (`100%` of modified lines `L779-L796` and `L1246-L1296` covered)
- **Verification Packet Citations (`docs/qa/KAN-949/message-to-reality-checker.md`, 38 lines):** Every `file:Lstart-Lend` range is strictly `<= wc -l` (`viewRegistry.tsx` 2564, `BoardColumn.tsx` 343, `BoardColumn.test.tsx` 435, `viewRegistry.test.tsx` 4227, `build-check.txt` 28, `unit-test-results.txt` 134, `git-diff.patch` 726), Turn-1 summed line count is `321 <= 400`, and zero placeholder text exists.

## 2. Scope & File Audit

1. **`kanban/web/src/features/views/viewRegistry.tsx` (2564 lines, `L779-L796`, `L1246-L1296`):**
   - Hydrates `projectStates` (`queryClient.setQueryData`, `projectStatesRef.current`, `setProjectStates`) inside `fetchProjectStates(projectKey).then(...)` immediately when `/states` resolves rather than waiting for all cursor pages of `fetchStagedProjectIssues` to settle.
   - Removes **both** fabricated `WIP 3` fallbacks:
     1. Pre-load `projectStates.length === 0` fallback array (`L1288-L1295`): drops `wip_soft_limit: 3` on `state-in-progress` and `wip_hard_limit: 3` on `state-in-review`.
     2. Populated `projectStates` mapper (`L1261-L1262`): drops `?? (s.id === 'state-in-review' ? 3 : undefined)` and `?? (s.id === 'state-in-progress' ? 3 : undefined)`, preserving explicit server `null` limits via `!== undefined` checks and forwarding finite non-negative `issue_count`.
   - Preserves KAN-933 timeline `ObjectLinkSummary` and `links={effectiveTimelineLinks}` wiring untouched.

2. **`kanban/web/src/features/board/BoardColumn.tsx` (343 lines, `L10-L18`, `L122-L163`):**
   - Adds optional `totalCount?: number | undefined` and computes authoritative lane `count` via `totalCount ?? (hasStateIssueCount ? Math.max(rawStateIssueCount, issues.length) : issues.length)` so `.board-column-count`, `aria-label`, `isSoftWipExceeded`, and `isHardWipExceeded` stay accurate across staged pagination pages while `useVirtualizer({ count: issues.length })` indexes strictly loaded card items.
   - Preserves KAN-928 dual Soft + Hard WIP header label `(WIP <soft> / max <hard>)`, `wipTooltipContent`, `.board-column--wip-soft` / `.board-column--wip-hard` lane classes, and zero JSX inline `style={{}}` attributes.

3. **Static & Build Checks (`docs/qa/KAN-949/build-check.txt`, 28 lines):**
   - `tsc -b --noEmit`, `eslint --max-warnings 0` across all 4 modified files, `vite build`, and `python3 -m scripts.check_no_dashes --all` all exited `0`.

## 3. Multi-Viewport Visual Inspection (Light & Dark Themes)

All 6 Playwright PNG captures in `docs/qa/KAN-949/screenshots/` match disk 1:1 and were visually inspected at high resolution:

1. **`01-board-preload-neutral-1440x900-light.png` (`1440x900` Light pre-load):**
   - Captured while `Loading additional issues...` staged indicator pill is active and `/states` has not yet resolved: `Backlog 1`, `Todo 1`, `In Progress 2`, and `In Review` render completely neutral with zero fabricated `(WIP 3)` badge and zero amber/red warning tint.

2. **`02-board-postload-wip-1440x900-light.png` & `03-board-postload-wip-1440x900-dark.png` (`1440x900` Light & Dark post-pagination):**
   - After `/states` and pagination page 2 settle, `In Progress 5 (WIP 3 / max 5)` displays its authoritative dual WIP label, warning icon, and soft-WIP amber lane styling in both Light and Dark themes, with zero horizontal overflow (`1440 == 1440`) and zero `Reconnecting...` banner.

3. **`04-board-postload-wip-1024x768-tablet.png` (`1024x768` Tablet Light) & `05-board-postload-wip-390x844-mobile.png` (`390x844` Mobile Light):**
   - Crisp responsive Board column geometry and touch controls (`44px` hit targets on mobile), preserving authoritative `In Progress 5 (WIP 3 / max 5)` warning state on tablet and zero horizontal document overflow (`1024 == 1024`, `390 == 390`).

4. **`06-board-postload-in-review-null-limits-1440x900-light.png` (`1440x900` Light scrolled right):**
   - Shows `In Progress 5 (WIP 3 / max 5)` (active warning) directly adjacent to `In Review 4` (server `wip_soft_limit: null, wip_hard_limit: null`), proving `In Review` remains completely neutral with zero fabricated `(WIP 3)` badge even with 4 cards.

## 4. Final Determination

All WIP hydration, staged pagination count stability, KAN-928 dual Soft/Hard WIP styling, zero inline `style={{}}` CSP invariants, `>= 95%` Vitest coverage (`exit=0`), and multi-viewport Light/Dark visual proofs are verified. **Verdict: APPROVED**.
