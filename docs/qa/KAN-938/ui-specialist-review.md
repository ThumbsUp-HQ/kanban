UX/UI Specialist Review - KAN-938 [DESIGN-AUDIT-14]
Branch Commit Audited: 4b5ec26db (feat/KAN-938 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-938/changed-files-manifest.txt)
Verdict: APPROVED

Visual & Source Audit (all 4 PNGs read at high resolution + Topbar.tsx/Topbar.css/Sidebar.tsx/git-diff.patch):
1. Avatar menu:
   - 3-col segmented Theme control (`Light` / `Dark` / `System`) verified in `Topbar.css` (`repeat(3, minmax(0, 1fr))`) and visually clean in light and dark 1440x900 + dark 1024x768 PNGs.
   - Compact `SERVER STUDIOS` 2-col grid verified in `Topbar.css` (`repeat(2, minmax(0, 1fr))`) and `Topbar.tsx` with all 6 links intact (`Admin Auth Studio`, `Default Workflows`, `Remote mTLS Runners`, `OAuth 2.1 Clients`, `Migration Import Studio`, `System Storage, Backups & Deployment`). No clipping or overflow.
   - Pinned `Log out` footer (`flex-shrink: 0`) sits inside `.kb-avatar-menu-footer` outside `.kb-avatar-menu-body` (`overflow-y: auto`). Fully visible without scrolling at both 1440x900 (light & dark) and 1024x768 (dark).
2. `Sidebar.tsx`:
   - `WORKSPACE` renders unconditionally above `PROJECTS` on both `/` and `/projects/KAN/board`. Visually confirmed in `home-light-1440x900.png`, `board-avatar-menu-dark-1440x900.png`, and `board-avatar-menu-light-1440x900.png`.
3. `Topbar.tsx`:
   - Primary CTA reads `+ New Work Item` (aria-label `New Work Item`, never `+ New Issue`) on `/projects/KAN/board` across all 3 board screenshots.
   - Duplicate topbar CTA is hidden on `/` (`home-light-1440x900.png`); only the Home page header button renders.
4. Polish, contrast, and verification packet:
   - Zero "Reconnecting..." or offline toasts in any PNG.
   - Clean contrast across light and dark overlays, active theme segment, primary CTA, and `Log out` action (WCAG AA compliant).
   - `docs/qa/KAN-938/unit-test-results.txt`: 9 files passed, 184 passed (184), literal `EXIT=0`.
   - `docs/qa/KAN-938/build-check.txt`: typecheck, eslint `--max-warnings 0`, vite build, `check_no_dashes`, literal `EXIT=0`.
   - Non-blocking note: at 1024x768 the scrolled `HELP & DOCS` section header peeks right above the pinned footer border; acceptable behavior for a scrollable body with sticky footer.

## Wave 3 UI/UX Specialist Re-Audit (81385cb6d)

APPROVED - AppShell.test.tsx (L10) and Topbar.test.tsx (L23) align comment and test title to + New Work Item.
