# UI Specialist Review: KAN-632 (`[KB-VIEW-SWITCH-NO-BLANK]`)

- **Verdict:** `APPROVED`
- **Reviewer:** `ui-designer` (UI Specialist Gate)
- **Commit Reviewed:** `8916e56c`
- **Artifacts Inspected:**
  - `docs/qa/KAN-632/git-diff.patch`
  - `docs/qa/KAN-632/unit-test-results.txt`
  - `docs/qa/KAN-632/build-check.txt`
  - `docs/qa/KAN-632/changed-files-manifest.txt`
  - `docs/qa/KAN-632/message-to-reality-checker.md`
  - All 10 zero-mock Playwright screenshots in `docs/qa/KAN-632/screenshots/`:
    - `01-desktop-light-list-135-issues.png`
    - `02-desktop-light-board-after-switch.png`
    - `03-desktop-light-table-after-switch.png`
    - `04-desktop-light-list-return.png`
    - `05-desktop-dark-list-135-issues.png`
    - `06-desktop-dark-board-after-switch.png`
    - `07-desktop-dark-table-after-switch.png`
    - `08-mobile-light-list-390x844.png`
    - `09-mobile-light-board-390x844.png`
    - `10-mobile-dark-board-390x844.png`

---

## 1. Routing, Cache & Perceived-Performance UX Audit

- **Zero Layout-Switch Remounts (`routes.tsx`, `viewRegistry.tsx`, `LayoutSwitcher.tsx`):**
  - `ProjectIssuesRoute` keys `<IssuesWorkspaceRoute>` strictly by `key={resolvedProjectKey}` (removing `-${normalizedLayout}`) and wires `onLayoutChange`, eliminating full-tree unmount/remount blanking on `list <-> board <-> table <-> calendar <-> timeline` transitions.
  - `ProjectRouteContainer` seeds `projectQuery` via `initialData` from `qk.projects()` (`initialDataUpdatedAt: 0`) and `placeholderData: keepPreviousData`, guarding `projectName` and `resolvedKey` against mismatched placeholder project identifiers and avoiding `<div className="kb-loading-state" />` flashes.
  - `viewRegistry.tsx` derives `layout` reactively, preserves warm multi-page issue caches during `refreshLive()` / `onPhase1` (avoiding Page-1 100-item truncation and skeleton/staged-pill flashes while retaining fast Phase-1 TTFD on cold loads), and caches `['states', projectKey]` so Board columns hydrate synchronously on Frame 0.
  - `LayoutSwitcher.tsx` wraps layout navigation in `React.useTransition` (`startTransition`) so switches remain responsive and non-blocking.
- **Session Guard Continuity (`useSessionGuard.ts`, `client.ts`, `AuthContext.tsx`):**
  - Module-level `cachedVerifiedSession` eliminates `app-shell-auth-loading` flashes across Workspace <-> Project transitions while deterministically resetting on `kb:auth-logout`, `kb:auth-unauthorized` (HTTP 401), `/api/v1/auth/session` failures/unauthenticated/`mfa_pending`, `AuthContext.logout()`, and auth route navigations. Query-only URL updates (`?layout=`, `?peek=`) no longer re-trigger session checks.

## 2. Build, Token & Automated Test Verification

- **Design System & Static Gates:** Zero JSX `style={{}}` violations (`cssTokensAudit.test.ts` 8/8 passing); `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`), `lint` (`eslint . --max-warnings 0`), `build` (`vite build`), and `make check` all exited 0.
- **Automated Unit Coverage:** `15/15` Vitest files, `308/308` tests passing, achieving `100%` lines / `100%` statements on `LayoutSwitcher.tsx` and `useSessionGuard.ts` and `98.45%` lines / `97.64%` statements on `viewRegistry.tsx`.

## 3. Visual Inspection & Zero-Mock Playwright Proof (135 Real DB Issues)

Live Playwright telemetry over 135 real PostgreSQL issues spanning 2 cursor pages confirms `113.9ms` to `147.5ms` layout switches with `0` remounts, `0` issue/session refetches, and `0` blank/auth-loading/skeleton/staged-pill frames in both light and dark modes.

All 10 screenshots were inspected directly:

1. **`01-desktop-light-list-135-issues.png` (`1440x900`, Light):** Clean List split-view displaying `1 of 125` actionable issues (`KAN-125` selected) with crisp typography, spacing, and active `Issues` switcher pill.
2. **`02-desktop-light-board-after-switch.png` (`1440x900`, Light):** Board view after `130.8ms` List -> Board switch displaying all 135 issues intact across `Backlog 40`, `Todo 40`, `In Progress 45`, and `Done 10` with zero lane flicker or truncation.
3. **`03-desktop-light-table-after-switch.png` (`1440x900`, Light):** Table view after `126.2ms` Board -> Table switch showing `125 items` cleanly aligned with `Columns (8/12)` and legible state/priority badges.
4. **`04-desktop-light-list-return.png` (`1440x900`, Light):** List view after `147.5ms` Table -> List return preserving `1 of 125` and the full `KAN-125` detail pane with zero skeleton flash.
5. **`05-desktop-dark-list-135-issues.png`, `06-desktop-dark-board-after-switch.png`, `07-desktop-dark-table-after-switch.png` (`1440x900`, Dark):** Full dark-theme visual parity across List, Board (`113.9ms` switch, all 135 issues across lanes), and Table (`126.6ms` switch, `125 items`) with strong WCAG AA+ contrast.
6. **`08-mobile-light-list-390x844.png`, `09-mobile-light-board-390x844.png`, `10-mobile-dark-board-390x844.png` (`390x844`, Mobile Light & Dark):** Unclipped single-column mobile List and Board layouts with clean topbar `Issues v` / `Board v` switcher controls, legible card badges, and zero horizontal overflow.

---

## Final Gate Decision

**`APPROVED`** - Commit `8916e56c` eliminates view-switch blanking and Phase-1 cache truncation across List, Board, Table, and Workspace <-> Project transitions with sub-150ms verified zero-mock switches, zero visual regressions, and crisp light/dark desktop and mobile visual parity across all 10 Playwright screenshots.
