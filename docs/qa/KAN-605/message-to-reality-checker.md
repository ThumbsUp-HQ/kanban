# KAN-605 Verification Proof Summary for Reality Checker

## Ticket
- **ID:** KAN-605 (`[KB-PUBLIC-PROJECT-SHARE-UI-AND-VIEWER]`)
- **Branch:** `feat/KAN-605` (branched from `main` at `d1210108`, which includes `KAN-604` backend)
- **Scope:** Project Settings Multi-Link Public Share Studio (Workspace-Admin Create/Edit/Rotate under AAL2, Project-Admin Inspect/Copy/Revoke at AAL1, Default View selector, Comments/Work History/Reactions/People/Attachments/Descriptions/Fields policy toggles), Topbar `HeaderPills` active public share badge, and Isolated Unauthenticated `/share/:token` Viewer + `PublicIssueDrawer` + `PublicShareUnavailableView`.

## Key Deliverables Verified
1. **Multi-Link `Project Settings -> Security -> Public Share` Studio & Governance Split:**
   - Added `{ id: 'public-share', label: 'Public Share', testId: 'tab-public-share' }` under `Security` in `PROJECT_SETTINGS_GROUPS` (`kanban/web/src/features/settings/ProjectSettingsPage.tsx`) with live active count badge (`🌐 N Public Links Active`) synced across `ProjectSettingsPage`, `ProjectPublicSharePanel`, and authenticated `HeaderPills.tsx` (clears when active count reaches `0`).
   - Implemented `ProjectPublicSharePanel.tsx` & `.css`: responsive table (`>=1024px`) / stacked cards (`<768px`) using semantic CSS tokens (`--surface-card`, `--surface-well`, zero JSX `style={{}}`), copyable `<ExampleSnippet inline copyable>` (`44px` tap target, redacted/non-copyable on revoked rows), Default View semantic pill (`Default: Board`, `Default: Issues`, etc.), enabled views + content chips (`+ Comments`, `+ Work History`, `+ Reactions`, `+ People`, `+ Attachments`), 1-click `Revoke`, top-level `Revoke All`, and `Active (N)` / `Revoked (N)` filter tabs + collapsible revoked disclosure well.
   - Workspace Admin vs Project Admin split: Workspace Admins see `+ Create Share Link`, `Edit`, `Rotate` (backed by `apiFetch` with automatic CSRF and `WebSudoModalHost` AAL2 step-up replay), plus `Revoke` / `Revoke All`; Project Admins (non-Workspace Admins) see `<Callout variant="info" role="note">` with exact copy `"Only Workspace Admins can create or expand public share URLs. You can inspect, copy, and revoke existing links for this project."`, full inspect/copy/Revoke/Revoke All, and zero Create/Edit/Rotate controls.
   - Implemented `CreatePublicShareModal.tsx` & `.css`: required Preset Name + `<FieldHelpHint>` + `<StudioDocLink href="/docs/zero-trust-security-and-access-visibility#public-project-sharing">` (section added to `wikiManifest.ts` and `scripts/check_docs_taxonomy.py`), Enabled Views checklist intersected with `Standard -> Features` (defaults to `Issues List` + `Board`, disables off features, prevents unchecking last view), Default View selector constrained to checked views with `aria-live="polite"` reassignment, 7 Optional Content & Metadata `role="switch"` controls (`44x44px` hit area, Comments/Work History/Reactions/People/Attachments default OFF, Reactions auto-disabled when Comments OFF, Descriptions/Fields default ON), `<Callout variant="warning" role="note">`, and mandatory `data-testid="public-share-ack-checkbox"`.
2. **Isolated Unauthenticated Read-Only Viewer (`/share/:token`):**
   - Mounted `share/:token` and `share/:token/*` outside `<RootShellLayout />` and `<ProjectRouteContainer />` in `kanban/web/src/app/routes.tsx`; registered `/share` in `PUBLIC_PATH_PREFIXES` (`kanban/web/src/features/auth/useSessionGuard.ts`), `isPublicAuthRoute()` (`kanban/web/src/realtime/context.tsx`), and telemetry guard (`kanban/web/src/features/achievements/telemetryClient.ts`).
   - `/share/:token` fetches `GET /api/v1/public/shares/:token` with `credentials: 'omit'` and redirects via `replace` to `default_view`; visiting an unchecked view redirects cleanly to `default_view`.
   - Clean 52px header (`👍kanban`, Project Avatar/Name/Key, `👁️ Public Read-Only View` badge, `PublicViewSwitcher` hidden when `<=1` view enabled, Light/Dark/System theme toggle) with zero Sidebar, Workspace/Project switchers, `+ New Issue`, `Cmd+K`, Notifications, or user menu.
   - Strictly read-only views (`draggable={false}` on Board cards, zero create/edit/assign/transition/comment controls).
   - `PublicIssueDrawer` (`?peek=PUB-1`) completely unmounts disabled sections (`Comments`, `Work History`, `Reactions`, `People`, `Attachments`, `Descriptions`, `Fields`, never renders `Gates`), never fetches `/comments` or `/history` when OFF, rewrites `attachment://` URLs via `/api/v1/public/shares/${token}/attachments/${id}` when Attachments is ON (`SafeMarkdownPreview.tsx` `resolveAttachmentUrl`), and renders `PublicShareUnavailableView` (`"This public share link is invalid or has been revoked."`) on `404`.

## Automated Verification Evidence
- **Unit Tests & Coverage (`docs/qa/KAN-605/unit-test-results.txt`):**
  - `ProjectPublicSharePanel.test.tsx` (11/11), `PublicShareShellRoute.test.tsx` (11/11), `HeaderPills.test.tsx` (11/11): **33/33 passed**.
  - V8 Coverage across KAN-605 frontend modules: **Statements 99.18%, Branches 95.02%, Functions 98.23%, Lines 99.12%** (exceeds strict 95% global threshold on all 4 metrics).
  - Regression suites: `ProjectSettingsPage.test.tsx` (54/54), `useSessionGuard.test.tsx` (18/18), `SafeMarkdownPreview.test.tsx` (27/27), `Topbar.test.tsx` (28/28): **127/127 passed** (**160/160 total Vitest tests passing**).
- **Typecheck, Lint, Build, Taxonomy & Dash Gates (`docs/qa/KAN-605/build-check.txt`):**
  - `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`): exit 0.
  - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`): exit 0 (0 errors, 0 warnings).
  - `pnpm --dir kanban/web build` (`tsc -b && vite build`): exit 0.
  - `python3 scripts/check_docs_taxonomy.py`: exit 0 (0 violations).
  - `python3 scripts/check_no_dashes.py --all`: exit 0 (0 violations).
  - Zero JSX `style={{}}` violations across all touched files.

## Zero-Mock Live Playwright Visual & Network Isolation Proof (`docs/qa/KAN-605/screenshots/` & `playwright-proof-report.json`)
Executed against a real hermetic local PostgreSQL 16 + FastAPI `uvicorn` instance serving the production `kanban/web/dist` bundle (zero `page.route`, `context.route`, or `mockApi` calls; protected pre-production host `k.hackedyour.info` / `192.168.1.101` untouched):
- **Anonymous Network Isolation Audit (`playwright-proof-report.json`):** `0` forbidden requests to `/login`, `/api/v1/auth/*`, `/api/v1/workspaces*`, `/ws`, `/api/v1/ws`, or `/api/v1/telemetry/*` across all `31` incognito viewer requests.
- **Screenshots (15 total across Desktop `1440x900` light/dark, Tablet `768x1024`, Mobile `390x844`):**
  - `01-workspace-admin-public-share-desktop-light.png` & `02-workspace-admin-public-share-desktop-dark.png`: Workspace Admin multi-link table, live `2 Public Links Active` badge, `+ Create Share Link`, `Revoke All`, `Edit`/`Rotate`/`Revoke`.
  - `03-create-share-modal-desktop-light.png` & `03b-create-share-modal-warning-gate-desktop-light.png`: `CreatePublicShareModal` with `default_view`, Comments/Work History switches, warning callout, and mandatory acknowledgement checkbox.
  - `04-workspace-admin-public-share-tablet.png` & `05-workspace-admin-public-share-mobile.png`: Responsive tablet and mobile stacked card layouts.
  - `06-header-pills-active-badge-desktop-light.png`: Authenticated project board Topbar showing `HeaderPills` `2 Public Links Active` pill.
  - `07-project-admin-public-share-desktop-light.png`: Project Admin (non-Workspace Admin) tab with info callout, Copy/Revoke/`Revoke All`, and Create/Edit/Rotate omitted.
  - `08-public-share-viewer-board-desktop-light.png` & `09-public-share-viewer-board-desktop-dark.png`: Incognito `/share/:token` auto-redirected to `default_view` (`board`) in light and dark themes.
  - `10-public-share-drawer-restricted-desktop-light.png`: Link #1 (`Comments`/`Work History`/`People`/`Attachments` OFF) with disabled sections completely unmounted.
  - `11-public-share-drawer-full-desktop-light.png`: Link #2 (`default_view=list`, Comments/Work History/Reactions/People/Attachments ON) with proxied `attachment://` PNG rendered (`naturalWidth=320`).
  - `12-public-share-viewer-tablet.png` & `13-public-share-viewer-mobile.png`: Incognito tablet and mobile viewer layouts.
  - `14-public-share-revoked-unavailable-desktop-light.png`: Incognito reload after Project Admin 1-click Revoke displaying `PublicShareUnavailableView`.

## Artifact Inventory
- `docs/qa/KAN-605/git-diff.patch`
- `docs/qa/KAN-605/unit-test-results.txt`
- `docs/qa/KAN-605/build-check.txt`
- `docs/qa/KAN-605/playwright-proof-report.json`
- `docs/qa/KAN-605/screenshots/*.png` (15 screenshots)
- `docs/qa/KAN-605/message-to-reality-checker.md`
- `docs/qa/KAN-605/changed-files-manifest.txt` (`sha256sum -c` verified)
