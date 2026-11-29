# KAN-561 Implementation & Verification Summary for Reality Checker

Branch: `feat/kan-561`
Scope: Enable commenting and attachment/SVG uploads on non-archived `Done` issues across split-pane, drawer, and full views; unify browser attachment uploads on `apiFetch`; harden `.svg` sniffing, sanitization, CSP, and serving headers; release `IssueLease` on async gate transitions into `completed` states.

## Key Changes Implemented

1. **Split-Pane Slots, `Done` `?peek=` Persistence & Permissions (Frontend)**
   - `kanban/web/src/app/AppShell.tsx` & `kanban/web/src/features/drawer/slots.tsx`: Provided `IssueSurfaceSlotsContext.Provider` around `<main id="main">` / `<Outlet />`, added `archived_at` and `issue_permissions` to `IssueDetail`, and passed `currentUserId` to `<ActivitySlot />` in `IssueSurface.tsx`.
   - `kanban/web/src/features/views/viewRegistry.tsx` & `filterBulk.css`: Preserved `?peek=<KEY>` when inspecting a `Done` issue filtered out of the active list (`hc: 1`) using `issues` / `qk.issue` fallback and displayed a non-blocking filter banner with a `Show all states` button (strictly scoped to lines 1259-1438; lines 1441-1533 left untouched).
   - `kanban/web/src/features/activity/ActivitySection.tsx`: Gated `CommentComposer` on `!issue.archived_at && hasIssuePermission(issue, 'issue:comment')` so non-archived `Done` issues remain commentable while archived or `VIEW`-only issues show a clear read-only notice.

2. **Unified `apiFetch` Upload Transport & `.svg` UX (Frontend)**
   - `kanban/web/src/editor/clipboard/autoConvertPaste.ts` & `kanban/web/src/features/activity/activityApi.ts`: Replaced direct `fetch` / brittle CSRF helper with `apiFetch` (handling `FormData`, CSRF cookie bootstrap + one-time `403 CSRF_REJECTED` retry), forwarded optional `issueId`, and normalized canonical `attachment://att_<id>` URIs.
   - `kanban/web/src/features/activity/CommentComposer.tsx`, `SafeMarkdownPreview.tsx`, `MediaViewport.tsx`, `IssueSurface.tsx`: Enabled file/SVG uploads while preview tab is active, added upload-in-progress submit lock with `aria-live="polite"`, drag-and-drop highlighting, standalone `<svg>` text paste upload, dismissible `role="alert"` banners for `ApiProblem.detail`, `.svg` -> `image/svg+xml` classification for inline `<MediaViewport>`, media load fallback card with `?download=1`, and fenced ` ```svg ` blob preview rendering.

3. **`Done` Comment/Upload ACLs, `.svg` Security & Lease Cleanup (Backend + Caddy)**
   - `kanban/api/v1/attachments.py`: Pre-stream project check allows `Capability.COMMENT | Capability.EDIT` (`issue:comment | field:attach_files`), issue-targeted uploads enforce `VIEW` anti-enumeration `404` -> `archived_at` `409 ISSUE_ARCHIVED` -> `COMMENT + issue:comment` (no `EDIT` or `IssueLease` required on `Done`), non-issue uploads still enforce `EDIT + field:attach_files`, dev HMAC fallback restricted to `PYTEST_CURRENT_TEST`, and SVG responses emit `Content-Security-Policy: default-src 'none'; sandbox` + `Vary: Sec-Fetch-Dest`.
   - `kanban/attachments/sniff.py`, `raster.py`, `content/svg_sanitizer.py`: Safe XML preamble parsing (`_strip_svg_preamble`), `DEFAULT_MAX_SVG_BYTES` (`2 MiB`) enforcement -> `413 PAYLOAD_TOO_LARGE`, benign external-less DOCTYPE handling with strict entity/DTD/PI rejection (`422 SVG_UNSAFE`), and CSS hex-escape decoding before `url()`/`@import` checks.
   - `kanban/services/issues.py`, `services/comments.py`, `workflows/async_gate.py`: Object-scoped `evaluate_granular_permissions(..., object_id=issue.id)`, `409 ISSUE_ARCHIVED` guard on comments, and `release_issue_lease()` invoked before mutating `issue.state_id` into `completed` states.
   - `kanban/security/headers.py` & `deploy/caddy/Caddyfile`: Preserved valid W3C CSP3 `img-src 'self' blob: data:;` (per `KANBA-164..170` browser scheme-source grammar) while switching Caddy `Content-Security-Policy` to `?Content-Security-Policy` and `SecurityHeadersMiddleware` route-CSP passthrough so upstream SVG `Content-Security-Policy: default-src 'none'; sandbox` is preserved.

## Observed Verification Results (Post-Final-Edit)

- **Backend Pytest + Coverage (`KB_TEST_DB_PREFIX=kanban_test_kan561`):**
  - `145 passed in 99.36s` (0 failed, 0 skipped across `test_attachments_api.py`, `test_sniff_and_raster.py`, `test_svg_sanitizer.py`, `test_comments.py`, `test_headers.py`, `test_caddy_and_trusted_proxies.py`, `test_client_ip.py`, `test_granular_rbac_api.py`, `test_async_gate.py`).
  - Line/branch coverage: `attachments.py` **95%**, `raster.py` **95%**, `sniff.py` **97%**, `svg_sanitizer.py` **96%**, `headers.py` **98%**, `comments.py` **95%**.
- **Frontend Vitest + V8 Coverage:**
  - `8 test files passed (259 tests passed)` (`99.55% Stmts`, `95.00% Branch`, `100% Funcs`, `99.65% Lines` across `autoConvertPaste.ts`, `MediaViewport.tsx`, `ActivitySection.tsx`, `CommentComposer.tsx`, `SafeMarkdownPreview.tsx`, `activityApi.ts`, `slots.tsx`).
- **Playwright E2E (`kanban/web/e2e/done-ticket-comment-svg.spec.ts`, `E2E_PORT=4179`):**
  - `4 passed, 2 skipped` (desktop-only split test skipped on tablet/mobile projects) in `39.9s`.
  - Five screenshots captured and visually inspected in `docs/qa/KAN-561/screenshots/`.
- **Static & Build Checks:**
  - `ruff check kanban/`: 0 issues.
  - `mypy`: Success (0 issues across 13 files).
  - `lint-imports`: 2 contracts kept, 0 broken.
  - `scripts.check_no_dashes --all`: exit 0.
  - Zero inline JSX `style={{` in git diff.
  - `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `pnpm --dir kanban/web build`: exit 0, zero warnings.

## Evidence Packet Paths

- Raw Pytest / Vitest / Playwright output: `docs/qa/KAN-561/unit-test-results.txt`
- Build & static checks log: `docs/qa/KAN-561/build-check.txt`
- Full git diff: `docs/qa/KAN-561/git-diff.patch`
- Changed files list: `docs/qa/KAN-561/changed-files-manifest.txt`
- Annotated Playwright screenshots (`docs/qa/KAN-561/screenshots/`):
  - `desktop-split-done-svg-light-1440x900.png`
  - `desktop-split-done-svg-dark-1440x900.png`
  - `desktop-drawer-done-svg-light-1440x900.png`
  - `tablet-768x1024.png`
  - `mobile-390x844.png`
