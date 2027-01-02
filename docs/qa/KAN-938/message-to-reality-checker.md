# Verification Packet - KAN-938 ([DESIGN-AUDIT-14]) - Round 2

## Summary of Changes
1. **Compact Topbar Avatar Menu (`kanban/web/src/app/Topbar.tsx`, `kanban/web/src/app/Topbar.css`):**
   - Converted `Theme` selector to a 3-column segmented control (`Light` | `Dark` | `System`).
   - Converted `SERVER STUDIOS` section to a compact 2-column grid (all 6 links remain accessible as `menuitem` controls).
   - Split `.kb-avatar-menu` into a scrollable `.kb-avatar-menu-body` (`flex: 1 1 auto; min-height: 0; overflow-y: auto;`) and a pinned `.kb-avatar-menu-footer` (`flex-shrink: 0`) containing `Log out` outside the scroll container (`Topbar.tsx` lines 807-824) so `Log out` is always visible without scrolling at `1440x900` and `1024x768`.
2. **Locked Sidebar Section Order (`kanban/web/src/app/Sidebar.tsx` lines 2056-2060):**
   - `workspaceSection` always renders unconditionally above `projectsSection` inside `.kb-sidebar-scroll-region` on both `/` and `/projects/KAN/board`.
3. **Unified Topbar CTA and Home Deduplication (`kanban/web/src/app/Topbar.tsx` lines 152-153, 378-392):**
   - `isHomeRoute` check (`const isHomeRoute = locationPathname === '/' || locationPathname === '';`, line 153).
   - Hide-on-`/` conditional (`{canCreateIssue && !isHomeRoute && (`, line 379) suppresses the duplicate Topbar `+ New Work Item` button on `/` where Workspace Home already renders it.
   - Renamed primary Topbar CTA to `+ New Work Item` (`aria-label="New Work Item"`, lines 384-390).
4. **Round-2 Stale Label Cleanup (`kanban/web/src/app/Topbar.test.tsx`, `kanban/web/src/app/AppShell.test.tsx`):**
   - Renamed stale test title in `Topbar.test.tsx` line 1048 from `+ New Issue` to `+ New Work Item`.
   - Updated stale comment in `AppShell.test.tsx` line 55 from `+ New Issue` to `+ New Work Item`.

## Verification Evidence (`docs/qa/KAN-938/`)
- `git-diff.patch`: Round-2 code diff against local `main` (`efc5fe1cd`).
- `primary-source-excerpts.md`: Primary source excerpts (<85-line budget).
- `unit-test-results.txt`: Full untruncated Vitest run across 9 test files (including `Topbar.test.tsx` and `Sidebar.test.tsx`), `9 passed (9)`, `187 passed (187)`, `EXIT=0`. Scoped V8 coverage table appended (`All files: Stmts 98.35%, Funcs 97.28%, Lines 98.99%, Branch 92.76%`; pre-existing uncovered branches only, zero edits to `Topbar.tsx`/`Sidebar.tsx` in round 2).
- `build-check.txt`: Full output for `typecheck`, `eslint . --max-warnings 0`, `build`, and `check_no_dashes.py --all`, literal `EXIT=0`.
- `api-specialist-review.md`: `N/A - UI-Only Ticket`.
- `screenshots/` (7 PNGs captured from local built SPA with mocked API/WS/SSE, zero Reconnecting or offline toasts):
  - `home-light-1440x900.png`: Workspace Home `/` Light (`1440x900`), `WORKSPACE` above `PROJECTS`, duplicate Topbar CTA hidden.
  - `home-dark-1440x900.png`: Workspace Home `/` Dark (`1440x900`), `WORKSPACE` above `PROJECTS`, duplicate Topbar CTA hidden.
  - `home-avatar-menu-light-1440x900.png`: `/` Light (`1440x900`), open Avatar menu with 3-col Theme, 2-col Server Studios, pinned `Log out` (`y=785.7, h=34, inViewport=true`), `WORKSPACE` above `PROJECTS`.
  - `home-avatar-menu-dark-1440x900.png`: `/` Dark (`1440x900`), open Avatar menu with pinned `Log out` (`y=785.7, h=34, inViewport=true`), `WORKSPACE` above `PROJECTS`.
  - `board-avatar-menu-light-1440x900.png`: `/projects/KAN/board` Light (`1440x900`), `WORKSPACE` above `PROJECTS`, `+ New Work Item` in Topbar, open Avatar menu with pinned `Log out` (`y=785.7, h=34, inViewport=true`).
  - `board-avatar-menu-dark-1440x900.png`: `/projects/KAN/board` Dark (`1440x900`), `WORKSPACE` above `PROJECTS`, `+ New Work Item` in Topbar, open Avatar menu with pinned `Log out` (`y=785.7, h=34, inViewport=true`).
  - `board-avatar-menu-dark-1024x768.png`: `/projects/KAN/board` Dark (`1024x768`), open Avatar menu with pinned `Log out` (`y=706.5, h=34, inViewport=true`).

## Turn-1 Primary Source Files
- `kanban/web/src/app/Topbar.tsx` (lines 152-153, 378-392, 807-824)
- `kanban/web/src/app/Topbar.css`
- `kanban/web/src/app/Sidebar.tsx` (lines 2056-2060)
- `kanban/web/src/app/Topbar.test.tsx` (line 1048)
- `kanban/web/src/app/Sidebar.test.tsx`
- `kanban/web/src/app/AppShell.test.tsx` (line 55)

## Checksums
- Verified against `docs/qa/KAN-938/changed-files-manifest.txt` (`sha256sum -c` OK across all entries).
