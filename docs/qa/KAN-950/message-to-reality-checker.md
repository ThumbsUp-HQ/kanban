# Verification Proof Packet: KAN-950

**Ticket:** `KAN-950` (`[DESIGN-AUDIT-26] Fix Home project cards raw backticks, 11-line row stretch, DegenerativePixels wrap, and touch reorder pills`)
**Branch:** `feat/KAN-950`

## Turn-1 Primary Source Files

| File | Range | Behavior Verified |
| :--- | :--- | :--- |
| `kanban/web/src/app/WorkspaceProjectCard.tsx` | `L101-L175` | Adds `EMPTY_PROJECT_DESCRIPTION` (`'No description added yet.'`) and `renderInlineBackticks` parser turning balanced backtick spans into React `<code className="kb-project-card-code">` elements with zero `dangerouslySetInnerHTML`; unmatched backticks and HTML tags remain inert escaped text |
| `kanban/web/src/app/WorkspaceProjectCard.tsx` | `L579-L585` | Renders `renderInlineBackticks(proj.description_markdown)` when non-blank (`trim().length > 0`) and falls back to `EMPTY_PROJECT_DESCRIPTION` |
| `kanban/web/src/app/AppShell.css` | `L341-L355` | Updates `.kb-workspace-projects-grid` to `repeat(auto-fill, minmax(min(100%, 300px), 1fr))` with `align-items: start` (eliminates row stretch) and `.kb-project-card` `padding: 16px` |
| `kanban/web/src/app/AppShell.css` | `L494-L520` | Allows `.kb-project-card-header` to wrap (`flex-wrap: wrap`), gives `.kb-project-card-identity` `flex: 1 1 170px`, and enforces `overflow-wrap: break-word; word-break: normal;` on `.kb-project-card-title` |
| `kanban/web/src/app/AppShell.css` | `L550-L635` | Clamps `.kb-project-card-desc` to 3 lines (`-webkit-box`, `-webkit-line-clamp: 3`, `overflow: hidden`), styles `.kb-project-card-code` with theme tokens, balances `.kb-project-card-links` (`gap: 6px; margin-inline: -6px; padding: 3px 6px; font-size: 12px; white-space: nowrap;`), and docks `.kb-project-card-header-actions` horizontally below the title row on `<= 1024px` / `pointer: coarse` with `44x44` touch targets |
| `kanban/web/src/app/__tests__/WorkspaceProjectReorder_KAN623.test.tsx` | `L376-L457` | Verifies `"No description added yet."` fallback (replacing boilerplate), inline backtick `<code>` elements, inert `<script>`/`<img>` rendering, double/unmatched/padded/longer backtick edge cases, and `DegenerativePixels` title rendering |
| `kanban/web/src/app/__tests__/WorkspaceProjectReorder_KAN623.test.tsx` | `L875-L883` | Adds direct card-to-card touch drag transition and mismatched `pointerId` guard coverage (`WorkspaceProjectCard.tsx` at `99.48%` Stmts, `97.26%` Branch, `100%` Funcs) |
| `kanban/web/src/app/AppShell.test.tsx` | `L704-L745` | Audits `AppShell.css` contract rules for grid `minmax(min(100%, 300px), 1fr)` + `align-items: start`, 3-line description clamp, `.kb-project-card-code` token usage, `word-break: normal` without `break-all`, footer spacing (`gap: 6px; padding: 3px 6px; font-size: 12px;`), touch header row layout, and preserved KAN-929 `.kb-status-pill--active` |
| `docs/qa/KAN-950/unit-test-results.txt` | `L172-L188` | Raw Vitest summary and v8 coverage: `3 passed (3)`, `41 passed (41)`, `WorkspaceProjectCard.tsx` `99.48%` Stmts / `97.26%` Branch / `100%` Funcs / `99.48%` Lines, `VITEST_EXIT=0` |
| `docs/qa/KAN-950/build-check.txt` | `L1-L25` | Raw `TYPECHECK_EXIT=0`, `LINT_EXIT=0` (`eslint . --max-warnings 0`), `BUILD_EXIT=0`, `CHECK_NO_DASHES_EXIT=0` |
| `docs/qa/KAN-950/browser-console-log.txt` | `L1-L6` | Live Playwright Chromium DOM telemetry across 6 viewport/theme combinations (`1440x900`, `1024x768`, `390x844`, Light & Dark): 11 projects rendered, `degpixClientRects=1`, `longrunClamp="3"` / `longrunHeightPx=57`, `secScripts=0`, `secContainsEscapedScript=true`, `footerLinkRows=1` (Desktop & Mobile), `touchBtnSize="44x44"` (Tablet & Mobile), `keyVsControlsSameRow=true`, `hasReconnecting=false`, `hasOffline=false`, `docScrollOverflow=false`, `console_errors=0`, `console_warnings=0`, `page_errors=0` |

*Turn-1 Primary Source Line Total: `82 + 128 + 91 + 42 + 17 + 25 + 6 = 391` lines (`<= 400`).*

## Turn-2 Visual Proof Screenshots

- `docs/qa/KAN-950/screenshots/01-workspace-home-desktop-light.png` (`1440x900` Light: 3-column grid with `align-items: start`, `DegenerativePixels` `149px` beside `168px` cards, 11-line Telemetry Hub clamped to 3 lines/`57px`, inline `<code>` chips, inert `<script>`, single-line balanced footers, zero `Reconnecting...` toast)
- `docs/qa/KAN-950/screenshots/02-workspace-home-desktop-dark.png` (`1440x900` Dark: same desktop invariants verified in dark theme)
- `docs/qa/KAN-950/screenshots/03-workspace-home-tablet-light.png` (`1024x768` Light: unbroken `DegenerativePixels` on row 1, `44x44` touch reorder pill docked cleanly opposite key badge on row 2, `Blank Canvas` shorter than row-2 neighbors confirming `align-items: start`)
- `docs/qa/KAN-950/screenshots/04-workspace-home-tablet-dark.png` (`1024x768` Dark: same tablet invariants verified in dark theme)
- `docs/qa/KAN-950/screenshots/05-workspace-home-mobile-light.png` (`390x844` Mobile Light: single-column unbroken `DegenerativePixels`, key badge left / `44x44` reorder pill right on row 2, all 5 footer links on 1 flush line, zero horizontal overflow)
- `docs/qa/KAN-950/screenshots/06-workspace-home-mobile-dark.png` (`390x844` Mobile Dark: same mobile invariants verified in dark theme)

## Additional Proof Artifacts

- `docs/qa/KAN-950/git-diff.patch` (commit-scoped diff across the 4 modified target files, `422` lines)
- `docs/qa/KAN-950/ui-specialist-review.md` (read-only UI specialist review by `ui-rev-950`: `Verdict: APPROVED`)
- `docs/qa/KAN-950/api-specialist-review.md` (`N/A - UI-Only Ticket`)

## Definition of Done Mapping

| DoD Clause | Status | Evidence |
| :--- | :--- | :--- |
| Parse inline backtick spans in `proj.description_markdown` into React `<code>` elements with zero `dangerouslySetInnerHTML` and inert `<script>` | DONE | `WorkspaceProjectCard.tsx:101-175`, `WorkspaceProjectReorder_KAN623.test.tsx:376-457`, `browser-console-log.txt:1-6` (`secScripts=0`, `secContainsEscapedScript=true`) |
| Clamp `.kb-project-card-desc` to 3 lines (`-webkit-box`, `-webkit-line-clamp: 3`, `overflow: hidden`) | DONE | `AppShell.css:550-561`, `browser-console-log.txt:1-6` (`longrunClamp="3"`, `longrunHeightPx=57`) |
| Replace boilerplate `"Project workspace for issues, cycles, and docs."` with `"No description added yet."` | DONE | `WorkspaceProjectCard.tsx:101,580-584`, `WorkspaceProjectReorder_KAN623.test.tsx:373-374,424-456`, screenshots `01`..`04` |
| Fix mid-word title breaks like `DegenerativePix / els` (`overflow-wrap: break-word; word-break: normal;`) | DONE | `AppShell.css:510-520`, `AppShell.test.tsx:722-727`, `browser-console-log.txt:1-6` (`degpixClientRects=1` on all 6 captures) |
| Grid minimum track `minmax(min(100%, 300px), 1fr)` with `align-items: start` | DONE | `AppShell.css:341-346`, `AppShell.test.tsx:707-710`, screenshots `01`..`04` |
| Balanced footer links (`gap: 6px; padding: 3px 6px; font-size: 12px;`) on 1 line (Desktop & Mobile) | DONE | `AppShell.css:573-605`, `AppShell.test.tsx:729-733`, `browser-console-log.txt:1,2,5,6` (`footerLinkRows=1`) |
| Compact/reposition `^ v :::` touch reorder pills on `<= 1024px` / `pointer: coarse` with `44x44` targets, zero inline `style={{}}` | DONE | `AppShell.css:607-635`, `browser-console-log.txt:3-6` (`touchBtnSize="44x44"`, `keyVsControlsSameRow=true`), `ui-specialist-review.md` |
| Preserve KAN-929 `AppShell.css` status pill additions | DONE | `AppShell.test.tsx:744`, `ui-specialist-review.md` (`AppShell.css:882`) |
| Unit tests (`>=95%` coverage on `WorkspaceProjectCard.tsx`), `typecheck`, `lint`, `build`, `check_no_dashes`, `>=6` PNGs | DONE | `unit-test-results.txt` (`41/41`, `99.48%` Stmts / `97.26%` Branch / `100%` Funcs), `build-check.txt` (all `EXIT=0`), 6 PNGs in `docs/qa/KAN-950/screenshots/` |
