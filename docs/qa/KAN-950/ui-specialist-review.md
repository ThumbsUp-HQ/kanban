# UI Specialist Review - KAN-950

Verdict: APPROVED
- **Ticket:** `KAN-950` (`[DESIGN-AUDIT-26] Fix Home project cards raw backticks, 11-line row stretch, DegenerativePixels wrap, and touch reorder pills`)
- **Reviewer:** `ux-architect` (Native Custom Subagent - UI Specialist Gate)
- **Commit Audited:** `f39bde9e7460b94be32cbd3d84dde4cf1f52e958` (`feat/KAN-950`)

## 1. Scope & File Audit

1. **`kanban/web/src/app/WorkspaceProjectCard.tsx` (628 lines, `L101-L175`, `L579-L585`):**
   - Introduces `EMPTY_PROJECT_DESCRIPTION = 'No description added yet.'` and replaces the previous boilerplate fallback (`'Project workspace for issues, cycles, and docs.'`) whenever `proj.description_markdown` is empty or whitespace-only (`proj.description_markdown.trim().length > 0`).
   - Implements `renderInlineBackticks(text)` using a CommonMark-style balanced backtick scanner that emits React `<code key={...} className="kb-project-card-code">` elements alongside plain string segments with **zero `dangerouslySetInnerHTML`** and **zero inline `style={{}}`** props. Unmatched backticks render as literal characters, multi-backtick spans (such as `` `` pnpm `test` `` ``) strip outer single-space padding cleanly, and embedded HTML payloads (`<script>alert(1)</script>`, `<img src=x onerror=...>`) remain inert React-escaped text nodes.
   - Preserves `.kb-project-card-reorder-controls` (`z-index: 3`) event isolation (`stopPropagation` on `onClick`, `onKeyDown`, `onPointerDown`) above `.kb-project-card-stretched-link::after` (`z-index: 1`).

2. **`kanban/web/src/app/AppShell.css` (1199 lines, `L341-L355`, `L494-L520`, `L550-L635`, `L882`):**
   - **Balanced Grid & Zero Row Stretch (`L341-L346`):** Sets `.kb-workspace-projects-grid` to `grid-template-columns: repeat(auto-fill, minmax(min(100%, 300px), 1fr)); gap: 16px; align-items: start;`, preventing tall 3-line cards from stretching concise or empty sibling cards while keeping sub-`300px` narrow viewports overflow-safe via `min(100%, 300px)`.
   - **Title Wrapping & Header Rhythm (`L494-L520`):** Updates `.kb-project-card-header` (`flex-wrap: wrap; align-items: center; gap: 8px 10px;`), gives `.kb-project-card-identity` `flex: 1 1 170px`, and enforces `overflow-wrap: break-word; word-break: normal;` on `.kb-project-card-title` so single CamelCase project names (`DegenerativePixels`) never fracture mid-word on desktop, tablet, or mobile.
   - **3-Line Clamp, Theme Code Chips & Footer Spacing (`L550-L605`):** Clamps `.kb-project-card-desc` to 3 lines (`display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden; line-height: 1.45;`), styles `.kb-project-card-code` purely via semantic tokens (`var(--font-mono)`, `var(--bg-hover)`, `var(--border-subtle)`, `var(--fg-primary)`), and balances `.kb-project-card-links` (`gap: 6px; margin-inline: -6px; padding: 3px 6px; font-size: 12px; white-space: nowrap;`).
   - **Touch & Tablet Reorder Docking (`L607-L635`):** Under `@media (max-width: 1024px), (pointer: coarse), (any-pointer: coarse)`, stacks `.kb-project-card-header` vertically (`flex-direction: column; align-items: stretch; gap: 8px;`) so row 1 dedicates 100% width to the project avatar + title, while row 2 docks `.kb-project-card-header-actions` horizontally (`flex-direction: row; justify-content: space-between; width: 100%;`) with the `[KEY]` badge on the left and the `44x44` touch reorder pill (`^`, `v`, `:::`) on the right.
   - **KAN-929 Regression Check (`L882`):** Confirmed `.kb-status-pill--active` and all WCAG AA status pill rules in `AppShell.css` remain untouched.

## 2. Verification Packet & Test/Build Gate Audit

- **Line-Range Citation Check (`docs/qa/KAN-950/message-to-reality-checker.md`):** Every cited `file:Lstart-Lend` range is strictly within actual file line counts (`WorkspaceProjectCard.tsx` 628, `AppShell.css` 1199, `WorkspaceProjectReorder_KAN623.test.tsx` 1026, `AppShell.test.tsx` 746, `unit-test-results.txt` 188, `build-check.txt` 25, `browser-console-log.txt` 6).
- **Automated Tests & Coverage (`docs/qa/KAN-950/unit-test-results.txt`):** `3/3` test files (`41/41` tests) passed (`VITEST_EXIT=0`), achieving `99.48%` Statements / `97.26%` Branches / `100%` Functions / `99.48%` Lines on `WorkspaceProjectCard.tsx` (exceeding the `>= 95%` mandate).
- **Static & Build Checks (`docs/qa/KAN-950/build-check.txt`):** `TYPECHECK_EXIT=0`, `LINT_EXIT=0`, `BUILD_EXIT=0`, and `CHECK_NO_DASHES_EXIT=0`.

## 3. Multi-Viewport Visual Inspection (Light & Dark Themes)

All 6 Playwright PNG captures in `docs/qa/KAN-950/screenshots/` were visually inspected at high resolution alongside `docs/qa/KAN-950/browser-console-log.txt`:

1. **`01-workspace-home-desktop-light.png` & `02-workspace-home-desktop-dark.png` (`1440x900` Light & Dark):**
   - Renders the 3-column Workspace Home grid with `align-items: start`: `DegenerativePixels` (`149px`) and `Blank Canvas` (`No description added yet.`) sit at their compact natural heights beside `168px` 3-line neighbors (`Gate Lab`, `Telemetry Hub`) with zero forced row stretch.
   - `DegenerativePixels` renders unbroken on a single line (`degpixClientRects: 1`).
   - Inline backticks render as crisp themed `<code>` chips (`complete_work`, `agency-reality-checker-done-gate`, `docs/qa/`, `WebGL2`, `kanban-worker`, `CSP`, `CSRF`, ``pnpm `test` ``, `openapi.json`, `44px`), while `<script>alert(1)</script>` in `Security Hardening` renders safely as inert escaped code text (`secScripts: 0`).
   - `Telemetry Hub`'s 11-line description clamps cleanly at 3 lines (`57px`) with trailing ellipsis, all 5 footer links fit on 1 line (`footerLinkRows: 1`), and zero `Reconnecting...` or `Offline` banners appear.

2. **`03-workspace-home-tablet-light.png` & `04-workspace-home-tablet-dark.png` (`1024x768` Light & Dark):**
   - Card headers stack cleanly into two structured rows: row 1 gives full width to `[icon] DegenerativePixels` (single unbroken line, `degpixClientRects: 1`), and row 2 places `[DEGPIX]` flush left opposite the `44x44` `[ ^ | v | ::: ]` touch reorder pill flush right (`keyVsControlsSameRow: true`, `touchBtnSize: "44x44"`).
   - `Blank Canvas` (`No description added yet.`) remains visibly shorter than `Security Hardening` and `API Gateway` on row 2, confirming `align-items: start` on tablet.

3. **`05-workspace-home-mobile-light.png` & `06-workspace-home-mobile-dark.png` (`390x844` Mobile Light & Dark):**
   - Single-column cards fit cleanly inside `390px` with zero horizontal scroll (`docScrollOverflow: false`), unbroken `DegenerativePixels` on row 1, `[KEY]` left + `44x44` touch reorder pill right on row 2, and all 5 footer links (`Work Items ->`, `Board`, `Stickies`, `Docs`, `Settings`) aligned on 1 row (`footerLinkRows: 1`).

## 4. Final Determination

All UX layout, typography, XSS-safe inline code rendering, WCAG `44x44` touch target ergonomics, zero inline styles, `>= 95%` test coverage, and Light/Dark multi-viewport visual invariants are satisfied.
Verdict: APPROVED
