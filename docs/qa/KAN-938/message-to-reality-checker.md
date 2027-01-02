# Verification Packet - KAN-938 ([DESIGN-AUDIT-14]) - Round 3

## Key Visual Highlights (Desktop 1440x900 Light/Dark + Tightest 1024x768 Dark)
- **Tightest viewport (`board-avatar-menu-dark-1024x768.png`):** Zero clipped `Log out` (`y=706.5, h=34, inViewport=true`), pinned footer sits outside the scrollable `.kb-avatar-menu-body`, zero horizontal overflow, clean contrast and spacing across the 3-column Theme control, 2-column Server Studios grid (all 6 admin links intact), and Topbar (`+ New Work Item`, `Layout: Board`, `System Search Ctrl+K`).
- **Desktop `1440x900` Light and Dark on `/` (`home-light-1440x900.png`, `home-dark-1440x900.png`, `home-avatar-menu-light-1440x900.png`, `home-avatar-menu-dark-1440x900.png`):** `WORKSPACE` renders unconditionally above `PROJECTS`, duplicate Topbar `+ New Work Item` CTA is hidden on `/`, and open Avatar menu shows pinned `Log out` without scroll (`y=785.7, h=34, inViewport=true`).
- **Desktop `1440x900` Light and Dark on `/projects/KAN/board` (`board-avatar-menu-light-1440x900.png`, `board-avatar-menu-dark-1440x900.png`):** `WORKSPACE` renders unconditionally above `PROJECTS`, Topbar shows `+ New Work Item`, and open Avatar menu shows pinned `Log out` without scroll (`y=785.7, h=34, inViewport=true`).
- Zero Reconnecting or offline toasts in any of the 7 PNGs.

## Summary of Changes
1. **Compact Topbar Avatar Menu (`kanban/web/src/app/Topbar.tsx`, `kanban/web/src/app/Topbar.css`):**
   - Converted `Theme` selector to a 3-column segmented control (`Light` | `Dark` | `System`).
   - Converted `SERVER STUDIOS` section to a compact 2-column grid (all 6 links remain accessible as `menuitem` controls).
   - Split `.kb-avatar-menu` into a scrollable `.kb-avatar-menu-body` (`flex: 1 1 auto; min-height: 0; overflow-y: auto;`) and a pinned `.kb-avatar-menu-footer` (`flex-shrink: 0`) containing `Log out` outside the scroll container (`Topbar.tsx` lines 807-824).
2. **Locked Sidebar Section Order (`kanban/web/src/app/Sidebar.tsx` lines 2056-2060):**
   - `workspaceSection` always renders unconditionally above `projectsSection` inside `.kb-sidebar-scroll-region` on both `/` and `/projects/KAN/board`.
3. **Unified Topbar CTA and Home Deduplication (`kanban/web/src/app/Topbar.tsx` lines 152-153, 378-392):**
   - `isHomeRoute` check (`const isHomeRoute = locationPathname === '/' || locationPathname === '';`, line 153).
   - Hide-on-`/` conditional (`{canCreateIssue && !isHomeRoute && (`, line 379) suppresses the duplicate Topbar `+ New Work Item` button on `/` where Workspace Home already renders it.
   - Renamed primary Topbar CTA to `+ New Work Item` (`aria-label="New Work Item"`, lines 384-390).
4. **Round-2 Stale Label Cleanup (`kanban/web/src/app/Topbar.test.tsx` line 1048, `kanban/web/src/app/AppShell.test.tsx` line 55):**
   - Renamed stale `+ New Issue` test title and comment to `+ New Work Item`.
5. **Round-3 Coverage Hardening (`kanban/web/src/app/Topbar.test.tsx`, `kanban/web/src/app/Sidebar.test.tsx`):**
   - Added targeted unit test in `Topbar.test.tsx` verifying `LayoutSwitcher` hides when all optional layouts are disabled and shows when `timeline` is enabled.
   - Added targeted unit test in `Sidebar.test.tsx` covering disabled board project link routing, project tree keyboard activation (`Enter`, `Space`, ignored key), `kb:projects-reordered` edge validation and missing cache guard, `kb:project-created` `mergeProjectNavData` fallbacks, and hotkey switcher fallbacks when `document.activeElement` is `null` and no `activeProject` is set.

## Verification Evidence (`docs/qa/KAN-938/`)
- `unit-test-results.txt`: Full untruncated Vitest + V8 coverage run (`9 passed (9)`, `189 passed (189)`, zero `ERROR: Coverage` lines, literal `EXIT=0`):
  - `All files`: `Stmts 99.03%`, `Branch 95.51%`, `Funcs 97.82%`, `Lines 99.71%`
  - `Sidebar.tsx`: `Stmts 99.3%`, `Branch 95.33%`, `Funcs 97.26%`, `Lines 99.81%` (uncovered: `524`)
  - `Topbar.tsx`: `Stmts 98%`, `Branch 96.35%`, `Funcs 100%`, `Lines 99.3%` (uncovered: `257`)
- `build-check.txt`: Full untruncated output for `typecheck` (`EXIT=0`), `eslint . --max-warnings 0` (`EXIT=0`), `build` (`EXIT=0`), `check_no_dashes --all` (`EXIT=0`), and `OVERALL_EXIT=0`.
- `git-diff.patch`: Round-3 diff against `main` (`8115d3adc`).
- `primary-source-excerpts.md`: Primary source excerpts (<85-line budget).
- `api-specialist-review.md`: `N/A - UI-Only Ticket`.
- `ui-specialist-review.md`: Existing review retained for fresh replacement against merged HEAD by coordinator / `Wave UI Designer`.
- `screenshots/` (all 7 PNGs present, visually inspected, and hashed in `changed-files-manifest.txt`):
  1. `home-light-1440x900.png`
  2. `home-dark-1440x900.png`
  3. `home-avatar-menu-light-1440x900.png`
  4. `home-avatar-menu-dark-1440x900.png`
  5. `board-avatar-menu-light-1440x900.png`
  6. `board-avatar-menu-dark-1440x900.png`
  7. `board-avatar-menu-dark-1024x768.png`

## Turn-1 Primary Source Files
- `kanban/web/src/app/Topbar.tsx` (lines 152-153, 378-392, 807-824)
- `kanban/web/src/app/Topbar.css`
- `kanban/web/src/app/Sidebar.tsx` (lines 2056-2060)
- `kanban/web/src/app/Topbar.test.tsx` (line 1048, plus new LayoutSwitcher coverage test)
- `kanban/web/src/app/Sidebar.test.tsx` (plus new KAN-938 branch guards test)
- `kanban/web/src/app/AppShell.test.tsx` (line 55)

## Checksums
- All 20 entries in `docs/qa/KAN-938/changed-files-manifest.txt` verified via `sha256sum -c` (0 `FAILED`).
