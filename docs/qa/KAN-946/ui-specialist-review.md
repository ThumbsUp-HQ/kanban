# UI Specialist Review - KAN-946

Verdict: APPROVED
- **Ticket:** `KAN-946` (`[DESIGN-AUDIT-22] Fix P0 Tablet 1024x768 List View 4-column split-pane crush (~40px title column)`)
- **Reviewer:** `ux-architect` (Native Custom Subagent - UI Specialist Gate)
- **Commit Audited:** `efcf4735502685307454378dd1e4011dce91e29a` (`feat/KAN-946`)

## 1. Scope & File Audit

1. **`kanban/web/src/features/views/listTable.css` (1573 lines, `L864-L870`, `L918-L945`, `L1011-L1032`, `L1224-L1230`, `L1265-L1336`):**
   - Raises the desktop side-by-side split-layout canvas lock from `@media (min-width: 768px)` to `@media (min-width: 1280px)` (`L864`) and raises `.kb-split-layout` block collapse + `.kb-split-list-pane { width: 100%; max-width: 100%; min-width: 0; }` from `@media (max-width: 767px)` to `@media (max-width: 1279px)` (`L1011-L1032`).
   - Hides `.kb-split-resizer` and `.issue-rail-width-control` in lockstep at `@media (max-width: 1279px), (max-height: 540px)` (`L1330-L1336`) and hides secondary list-row pills at `@media (max-width: 1279px)` (`L1224`).
   - Replaces loud `accent-color: var(--accent-primary)` on `.issue-rail-width-slider` (`L1265-L1324`) with subtle neutral token styling (`appearance: none`, `4px` `var(--surface-well)` track with `1px solid var(--border-subtle)`, `12px` `var(--border-strong)` thumb transitioning to `var(--fg-muted)` on hover/focus-visible across WebKit and Gecko).
   - Standardizes thin neutral scrollbars (`scrollbar-width: thin; scrollbar-color: var(--border-strong) var(--surface-well);` plus `8px` `::-webkit-scrollbar` rules) on `.kb-split-list-pane` and `.list-rail__scroll` (`L918-L945`).

2. **`kanban/web/src/features/drawer/IssueSurface.css` (1297 lines, `L342-L388`, `L421-L473`, `L1113-L1164`, `L1204-L1208`):**
   - Moves `.surface--split`'s full-width fixed overlay mode (`position: fixed; top: var(--topbar-h, 52px); inset: ...; width: 100vw; max-width: 100%; height: calc(100dvh - var(--topbar-h, 52px)); z-index: 100;`) up to `@media (max-width: 1279px), (max-height: 540px)` (`L369-L386`) in lockstep with `listTable.css`, while preserving KAN-932's `@media (max-width: 767px), (max-height: 540px)` rules (`L307-L340`) untouched.
   - Collapses both `.surface--split .surface__body` (`L459-L473`) and `.split-body-grid` (`L1138-L1164`) to single-column `minmax(0, 1fr)` at `@media (max-width: 1279px)` and `@container issue-surface (max-width: 679px)` (`L421-L451`), stacking `.split-right-column` full-width below `.split-main-col` with `border-left: none; border-top: 1px solid var(--border-subtle);`, and enforces a `min-width: 360px` tablet floor on `.surface--split .split-main-col` across `768px-1279px` (`L453-L457`).
   - Adds neutral thin scrollbar tokens (`var(--border-strong)` / `var(--surface-well)`) on `.surface__body`, `.surface__main`, `.surface__rail` (`L342-L367`) and `.surface__body--split` (`L1113-L1130`).

## 2. Verification Packet & Test/Build Gate Audit

- **Line-Range Citation Check (`docs/qa/KAN-946/message-to-reality-checker.md`):** Every cited `file:Lstart-Lend` range is strictly `<= wc -l` (`listTable.css` 1573, `IssueSurface.css` 1297, `IssueSurfaceSplitMasterDetail.test.tsx` 891, `viewRegistry.test.tsx` 3543, `unit-test-results.txt` 646, `build-check.txt` 36, `git-diff.patch` 401; Turn-1 line sum `383 <= 400`).
- **Automated Tests (`docs/qa/KAN-946/unit-test-results.txt`):** `4/4` test suites (`172/172` tests) passed cleanly, including the new CSS contract assertions in `IssueSurfaceSplitMasterDetail.test.tsx:L862-L891` and `viewRegistry.test.tsx:L3516-L3543`.
- **Static & Build Checks (`docs/qa/KAN-946/build-check.txt`):** `pnpm typecheck`, `pnpm lint` (`--max-warnings 0`), `pnpm build`, and `scripts.check_no_dashes --all` all exited `0`, with zero inline `style={{}}` attributes and zero edits outside the 4 target CSS/test files.

## 3. Multi-Viewport Visual Inspection (Light & Dark Themes)

All 7 Playwright PNG captures in `docs/qa/KAN-946/screenshots/` were visually inspected at high resolution alongside `docs/qa/KAN-946/screenshots/dom-metrics.json`:

1. **`01-list-split-desktop-1440x900-light.png` & `02-list-split-desktop-1440x900-dark.png` (`1440x900` Light & Dark):**
   - Preserves the full desktop side-by-side master-detail architecture (`sidebarVisible: true`, `listW: 340`, `splitW: 765`, `mainColW: 484`, `rightColW: 280` side-by-side).
   - The rail-width slider underneath `Order by Updated` renders as a calm neutral track and thumb (`rgb(209, 213, 219)` in Light, `rgb(63, 71, 86)` in Dark) instead of bright primary blue.

2. **`03-list-split-tablet-1024x768-light.png`, `04-list-split-tablet-1024x768-dark.png`, & `07-list-split-tablet-1024x768-rail-dark.png` (`1024x768` Tablet Light & Dark):**
   - Completely eliminates the P0 ~40px 4-column title crush: `.surface--split` renders as a crisp full-width `1024px` overlay beneath the `52px` topbar (`mainColW: 1023`, `titleW: 991`, `<- Back to list` navigation header intact, drag splitter and rail-width slider hidden).
   - Screenshot `07` confirms the Metadata Rail (`Action Toolbar`, `PEOPLE`, `DATES`, `DEVELOPMENT`) stacks cleanly at full width (`1023px`) below `WORKPAD` with a `1px` top border divider and comfortable reading measure.

3. **`05-list-split-mobile-390x844-light.png` & `06-list-split-mobile-390x844-dark.png` (`390x844` Mobile Light & Dark):**
   - Zero horizontal overflow (`scrollWidth: 390`, `innerWidth: 390`), `357px` readable title column, stacked Metadata Rail below body, and zero `Reconnecting...` banners across all 7 captures.

## 4. Final Determination

All lockstep `1279px`/`1280px` split-pane responsive rules, tablet body reading widths, neutral scrollbar and rail-slider tokens, KAN-932 mobile safeguards, and Light/Dark multi-viewport visual invariants are verified.
Verdict: APPROVED
