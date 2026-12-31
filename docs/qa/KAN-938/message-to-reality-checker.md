# Verification Packet - KAN-938 ([DESIGN-AUDIT-14])

## Summary of Changes
1. **Compact Topbar Avatar Menu (`Topbar.tsx`, `Topbar.css`):**
   - Converted `Theme` selector to a 3-column segmented control (`Light` | `Dark` | `System`).
   - Converted `SERVER STUDIOS` section to a compact 2-column grid (all 6 links stay accessible as `menuitem` controls).
   - Split `.kb-avatar-menu` into a scrollable `.kb-avatar-menu-body` (`flex: 1 1 auto; min-height: 0; overflow-y: auto;`) and a pinned `.kb-avatar-menu-footer` (`flex-shrink: 0`) containing `Log out` outside the scroll container so `Log out` is always visible at `1440x900` and `1024x768`.
2. **Locked Sidebar Section Order (`Sidebar.tsx`):**
   - Removed the conditional flip that placed `PROJECTS` above `WORKSPACE` when `activeProject` was set; `WORKSPACE` now always renders above `PROJECTS`.
3. **Unified Topbar CTA & Home Deduplication (`Topbar.tsx`):**
   - Renamed `+ New Issue` to `+ New Work Item` (`aria-label="New Work Item"`).
   - Hidden the duplicate Topbar button on `/` (`isHomeRoute`) where Workspace Home already renders `+ New Work Item`.
4. **Tests Updated (`Topbar.test.tsx`, `Sidebar.test.tsx`, `AppShell.test.tsx`):**
   - Updated Home route assertions and added unit assertions for segmented theme control, 2-column server studios grid, pinned logout footer outside scroll body, and `WORKSPACE` preceding `PROJECTS`.

## Verification Evidence (`docs/qa/KAN-938/`)
- `git-diff.patch`: Full code diff against `main` (`bc6f3c725`).
- `primary-source-excerpts.md`: 61 lines (<85-line budget).
- `unit-test-results.txt`: 9 test files, 184 passed, `EXIT=0`. Scoped V8 coverage: `Stmts 98.43%`, `Funcs 97.17%`, `Lines 99.10%`, `Branch 93.14%` (pre-existing uncovered lines only; all KAN-938 edits covered).
- `build-check.txt`: `typecheck`, `eslint . --max-warnings 0`, `build`, `check_no_dashes.py --all`, literal `EXIT=0`.
- `api-specialist-review.md`: `N/A - UI-Only Ticket`.
- Screenshots (`screenshots/`, WS/SSE stubbed to OPEN, local Vite preview only):
  - `home-light-1440x900.png`: `WORKSPACE` above `PROJECTS`, duplicate Topbar CTA hidden on `/`.
  - `board-avatar-menu-light-1440x900.png`: `WORKSPACE` above `PROJECTS` on `/projects/KAN/board`, `+ New Work Item`, 3-col Theme, 2-col Server Studios, pinned `Log out` (`y=785.7, h=34, inViewport=true`).
  - `board-avatar-menu-dark-1440x900.png`: Dark mode equivalent (`y=785.7, h=34, inViewport=true`).
  - `board-avatar-menu-dark-1024x768.png`: Dark mode at `1024x768` (`y=706.5, h=34, inViewport=true`).

## Turn-1 Primary Source Files
- `kanban/web/src/app/Topbar.tsx` (L148-L155, L377-L392, L462-L831)
- `kanban/web/src/app/Topbar.css` (L317-L535)
- `kanban/web/src/app/Sidebar.tsx` (L1993-L1998)
- `kanban/web/src/app/Topbar.test.tsx` (L58-L65, L1082-L1185, L1270-L1315)
- `kanban/web/src/app/Sidebar.test.tsx` (L48-L58)
- `kanban/web/src/app/AppShell.test.tsx` (L53-L58, L568-L575)

## Pending Gate
- `UI_SPECIALIST_GATE`: Pending native `ui-designer` / `ux-architect` specialist review.
