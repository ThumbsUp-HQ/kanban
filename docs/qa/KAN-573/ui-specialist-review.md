# UI Specialist Gate Review - KAN-573

**Ticket:** `KAN-573` - `[KB-SHELL-CLEANUP-AND-TOPBAR-NEW-ISSUE] Remove Sidebar Gear & Idle "Select a project", Replace "/ Work Items {buttons}" with "/ {buttons}" & Move "+ New Issue" to Topbar`
**Verdict:** `APPROVED`
**Status:** APPROVED
**Reviewer:** UI Designer Specialist (Read-Only Gate)
**Branch / Commit:** `main` at `92b3612b` (`/home/adamoutler/kanban`)

---

## 1. Executive Summary

`KAN-573` passes the Mandatory UI Specialist Gate. Inspection of all 9 Playwright screenshots across light mode, dark mode, expanded/collapsed sidebar states, workspace dropdown open, quick-create issue modal open, tablet (`768x1024`), and mobile (`390x844`), together with unit test/coverage output, static build gates, DOM geometry telemetry, and implementation review, verifies clean shell decluttering, consistent design token styling, strict capability gating, WCAG AA light/dark contrast, `44x44px` mobile hit targets, and `0px` horizontal overflow across all tested viewports.

---

## 2. Inspected Code & Verification Artifacts

### Implementation & Styling Files (`/home/adamoutler/kanban/kanban/web/src/app/`)
- `Sidebar.tsx` - Removed the header `⚙️` gear icon from `.kb-sidebar-workspace-bar` (`[collapse avatar] + Workspace Name + [switcher]`); preserved `Workspace Settings` inside `.kb-workspace-dropdown` and added `⚙️ Workspace Settings` (`data-testid="sidebar-workspace-settings-link"`) to the `WORKSPACE` nav list under `isWorkspaceOrServerAdmin`; conditionally mounts `.kb-sidebar-project-bar` only when `activeProject` is active (eliminating `"Select a project ▾"` on `/` and non-project routes); removed `.kb-sidebar-action-bar` (`+ New work item`).
- `Breadcrumb.tsx` - Added `hideCurrentSection?: boolean` prop so both `.kb-breadcrumb-desktop` (retaining trailing `/` separator before `.kb-topbar-views`) and `.kb-breadcrumb-mobile` omit `"Work Items"` on project issues routes while keeping `/ {currentSection}` on non-issues routes.
- `Topbar.tsx` & `Topbar.css` - Passes `hideCurrentSection={Boolean(isIssuesRoute && projectKey)}` to `Breadcrumb`; renders `+ New Issue` (`data-testid="topbar-new-issue-btn"`, `.kb-topbar-new-issue-btn`) immediately after `.kb-topbar-views` (or `.kb-topbar-left` on non-issues routes) and before `.kb-topbar-spacer`; enforces `canCreateIssue` (`VIEWER`, `WORKSPACE_GUEST`, read-only `workspace_capabilities`, and project-level `VIEW` restriction); dispatches `kb:create-issue` and routes safely to `/projects/<targetKey>/issues?create=1` when outside the target issues view. Uses design tokens (`--accent-primary`, `--accent-primary-fg`, `--brand-primary-hover`, `--focus-ring`, `--radius-md`, `--radius-full`) and adapts cleanly to a `44x44px` circular `+` button at `<= 767px` / `<= 640px` / `(pointer: coarse)`.

### QA Evidence Bundle (`/home/adamoutler/kanban/docs/qa/KAN-573/`)
- `unit-test-results.txt` - Vitest: `30` test files / `441` tests passed (`98.47%` Stmts, `95.14%` Branch, `98.87%` Funcs, `99.46%` Lines; `AppShell.tsx` 100% Stmts / 96.78% Branch / 100% Lines, `Breadcrumb.tsx` 97.29% Stmts / 95.83% Branch / 100% Lines, `Sidebar.tsx` 97.93% Stmts / 93.91% Branch / 98.9% Lines, `Topbar.tsx` 98.57% Stmts / 95.97% Branch / 100% Lines).
- `build-check.txt` - `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `tsc -b && vite build` (`776 modules transformed`, `1.70s`) exited `0`.
- `test-results.json` - `status: "PASS"`, `consoleErrors: 0`, `pageErrors: 0`, `inlineStyleCount: 0`, `monotonicOrder: true` (`280 < 588 < 963 < 1111 < 1334 < 1384`), `trailingSlashText: "/"`, `wsBarHeight: 52`, `projBarHeight: 52`, `viewerControlsHidden: true`, `newIssueWidth: 44`, `newIssueHeight: 44`, `labelHidden: true`, `mobileCurrentCount: 0`, and `overflow: false` at `1440x900`, `768x1024`, and `390x844`.
- `message-to-reality-checker.md` - Scope & verification summary (`14/14` Playwright E2E specs reported passing).

---

## 3. Visual Audit of All 9 Playwright Screenshots (`/home/adamoutler/kanban/docs/qa/KAN-573/screenshots/`)

1. **`workspace-home-clean-sidebar-light-1440x900.png`** - PASS. Sidebar Row 1 (`52px`) renders `[👍] General ▾` with no gear icon; idle `"Select a project ▾"` bar and `+ New work item` are absent; `WORKSPACE` nav shows `Home`, `Drafts`, `Your work`, `Stickies`, `🛡️ Access`, `⚙️ Workspace Settings` cleanly above `PROJECTS`. Topbar displays `[👍] General / Workspace Home` followed by primary `+ New Issue`, capsule `System Search Ctrl+K`, `🔔`, and `[A]`.
2. **`workspace-home-clean-sidebar-dark-1440x900.png`** - PASS. Dark theme renders crisp contrast across Sidebar workspace header/items, Workspace Home cards, `/ Workspace Home` breadcrumb, `+ New Issue` button, and capsule `System Search Ctrl+K`.
3. **`workspace-dropdown-settings-open-1440x900.png`** - PASS. Clicking `▾` opens `.kb-workspace-dropdown` directly beneath the cleaned Row 1 header, exposing `👍 General ✓`, `OP Operations`, divider, `⚙️ Workspace Settings`, and `+ Create New Workspace`.
4. **`project-board-slash-buttons-new-issue-expanded-1440x900.png`** - PASS. Inside `/projects/KAN/issues?layout=board`, Sidebar keeps `52px` `[KA] Kanban Platform ▾` bar (no `+ New work item`); Topbar displays `[👍] Gen... / [KA] Kanban Platf... ▾ /  [Issues | Board | Table | Calendar | Timeline]  [+ New Issue]  ...  [🔍 System Search Ctrl+K]  🔔  [A]` with zero redundant `"Work Items"` label.
5. **`project-board-slash-buttons-new-issue-collapsed-1440x900.png`** - PASS. Contracted Sidebar shifts cleanly to `[👍] / [KA] Kanban Platform ▾ /  [Issues | Board | Table | Calendar | Timeline]  [+ New Issue]`, keeping full project name readable and freeing space for 4 board columns.
6. **`project-board-slash-buttons-dark-1440x900.png`** - PASS. Dark theme project board maintains high contrast on active `Board` tab, blue `+ New Issue` CTA, dark `System Search Ctrl+K` capsule, and pinned `52px` Sidebar header.
7. **`topbar-new-issue-modal-open-1440x900.png`** - PASS. Clicking `+ New Issue` opens `Create work item in KAN` cleanly centered over dimmed backdrop with `Summary` focused (`Create` -> `Cancel`).
8. **`shell-tablet-768x1024.png`** - PASS. Tablet topbar fits `[≡]`, `[👍] G.. / [KA] Kan... ▾ /`, `[Layout: Board ▾]`, `[+ New Issue]`, `[🔍 System Search]`, `🔔`, and `[A]` cleanly on one `52px` row with `0px` horizontal overflow (`scrollWidth: 768`).
9. **`shell-mobile-390x844.png`** - PASS. Mobile topbar cleanly hides `"Work Items"` (`mobileCurrentCount: 0`), displays `[≡] <`, `[Board ▾]`, `44x44px` circular blue `+` button (`newIssueWidth: 44, newIssueHeight: 44`), `44x44px` `[🔍]` capsule, `🔔`, and `[A]` with `0px` horizontal overflow (`scrollWidth: 390`).

---

## 4. Accessibility, Design System & Security Checklist

- [x] **Shell decluttering & discoverability:** Header `⚙️` gear removed cleanly while preserving admin `Workspace Settings` access in both `.kb-workspace-dropdown` and `WORKSPACE` nav (`isWorkspaceOrServerAdmin`); idle `"Select a project ▾"` and Sidebar `+ New work item` cleanly removed.
- [x] **Breadcrumb & primary CTA placement:** `/ [Issues | Board | Table | Calendar | Timeline] [+ New Issue]` removes redundant `"Work Items"` while keeping `/ {currentSection}` on non-issues routes.
- [x] **Capability gating:** `canCreateIssue` hides `+ New Issue` for `VIEWER`, `WORKSPACE_GUEST`, read-only `workspace_capabilities`, and project-level `['VIEW']` permissions (`viewerControlsHidden: true`).
- [x] **Design tokens, WCAG AA contrast, touch targets & zero overflow:** Verified across light/dark modes, `inlineStyleCount: 0`, `44x44px` mobile `+` hit target, and `1440x900` / `768x1024` / `390x844`.
