# API Contract Alignment Specialist Review: KAN-605 (`[KB-PUBLIC-PROJECT-SHARE-UI-AND-VIEWER]`)

- **Verdict:** `APPROVED`
- **Reviewer:** Backend Architect (API Contract Alignment Specialist)
- **Reviewed Commit:** `0461e08c`
- **Scope:** Frontend-to-backend API contract parity with KAN-604 (`/api/v1/projects/{project_ref}/public-shares/*` and `/api/v1/public/shares/{token}/*`), incognito `/share/:token` isolation from auth/WS/telemetry, and `show_attachments`-gated attachment URL rewriting.

---

## 1. Files & Artifacts Audited

- `kanban/web/src/features/public-share/publicShareApi.ts`
- `kanban/web/src/features/settings/ProjectPublicSharePanel.tsx` and `kanban/web/src/features/settings/CreatePublicShareModal.tsx`
- `kanban/web/src/features/public-share/PublicShareShellRoute.tsx` and `kanban/web/src/features/public-share/PublicIssueDrawer.tsx`
- `kanban/web/src/features/activity/SafeMarkdownPreview.tsx`
- `kanban/web/src/features/auth/useSessionGuard.ts`
- `kanban/web/src/realtime/context.tsx`
- `kanban/web/src/features/achievements/telemetryClient.ts`
- `docs/qa/KAN-605/unit-test-results.txt` (160 Vitest tests passed across 7 files; 99.18% stmts / 95.02% branches V8 coverage)
- `docs/qa/KAN-605/build-check.txt` (`tsc -b --noEmit`, `eslint . --max-warnings 0`, `vite build`, docs taxonomy/dashes audit all exit 0)

---

## 2. Verification Matrix

### 2.1 KAN-604 API Contract & Governance Alignment - PASS
- **Admin Governance Routes (`publicShareApi.ts`, `ProjectPublicSharePanel.tsx`, `CreatePublicShareModal.tsx`):**
  - Uses `apiFetch` (preserving CSRF tokens and transparent `WebSudoModalHost` AAL2 step-up replay, with `isAal2StepUpCancelled` clean cancellation handling):
    - `GET /api/v1/projects/{projectKey}/public-shares?include_revoked=true|false`
    - `POST /api/v1/projects/{projectKey}/public-shares` sending `name`, `description`, `shared_views`, `default_view`, `metadata_policy` (clamping `show_reactions: false` whenever `show_comments: false`), and `acknowledged_public_exposure: true`
    - `PATCH /api/v1/projects/{projectKey}/public-shares/{shareId}`
    - `POST /api/v1/projects/{projectKey}/public-shares/{shareId}/rotate`
    - `POST /api/v1/projects/{projectKey}/public-shares/{shareId}/revoke`
    - `POST /api/v1/projects/{projectKey}/public-shares/revoke-all`
  - Role-gated UI matches KAN-604 governance split (`isWorkspaceAdmin` for create/edit/rotate; `PROJECT_ADMIN` for inspect/copy/revoke/revoke-all).
- **Unauthenticated Public Share Routes (`publicShareApi.ts`):**
  - Uses raw `fetch` with `credentials: 'omit'` (never transmits session cookies) across all KAN-604 endpoints: `/api/v1/public/shares/{token}`, `/issues` (with `state_id`, `cycle_id`, `module_id`, `limit`), `/issues/{issueKey}`, `/issues/{issueKey}/comments`, `/issues/{issueKey}/history`, `/cycles`, `/modules`, `/docs`, `/stickies`, `/views`, `/analytics`, and `/attachments/{id}`.
  - TypeScript interfaces align field-for-field with KAN-604's `extra="forbid"` Pydantic DTOs, and `PublicIssueDrawer.tsx` never calls `/comments` when `show_comments === false` or `/history` when `show_history === false`.

### 2.2 Incognito `/share/:token` Auth, WebSocket & Telemetry Isolation - PASS
- `kanban/web/src/features/auth/useSessionGuard.ts`: includes `'/share'` in `PUBLIC_PATH_PREFIXES`, bypassing `/api/v1/setup/status`, `/api/v1/auth/session`, and `/api/v1/auth/me`.
- `kanban/web/src/realtime/context.tsx`: `isPublicAuthRoute()` returns `true` for `/share` and `/share/*`, disabling `sessionQuery` and preventing any `/ws` or `/sse` connection.
- `kanban/web/src/features/achievements/telemetryClient.ts`: `enqueueTelemetryEvent()` short-circuits immediately on `/share` and `/share/*`, preventing any `POST /api/v1/telemetry/metrics` calls.
- Verified in `PublicShareShellRoute.test.tsx` (zero auth/workspace/WS/telemetry network calls).

### 2.3 Attachment URL Rewriting (`SafeMarkdownPreview.tsx`) - PASS
- `buildPublicShareAttachmentUrl(token, rawAttachmentId)` strips `attachment://` and `att_` prefixes and emits `/api/v1/public/shares/${encodeURIComponent(token)}/attachments/${encodeURIComponent(cleanId)}`.
- `SafeMarkdownPreview.tsx` passes `resolveAttachmentUrl` to `MediaViewport`, `PdfAttachmentCard`, and `attachment://` anchor links.
- Both `PublicIssueDrawer.tsx` and `PublicShareShellRoute.tsx` (issue descriptions, comments, modules, docs, stickies) pass `disableMedia={!policy.show_attachments}` and `resolveAttachmentUrl={policy.show_attachments ? resolveAttachmentUrl : undefined}`, guaranteeing attachments route exclusively through the public share proxy and only when `show_attachments` is enabled.

---

## 3. Quality Gate & Test Evidence Summary

- **Frontend Vitest (`docs/qa/KAN-605/unit-test-results.txt`):** `160 passed` across 7 test files
  - `src/app/HeaderPills.test.tsx`: 11 passed
  - `src/features/settings/__tests__/ProjectPublicSharePanel.test.tsx`: 11 passed
  - `src/features/public-share/__tests__/PublicShareShellRoute.test.tsx`: 11 passed
  - `src/features/settings/__tests__/ProjectSettingsPage.test.tsx`: 54 passed
  - `src/features/auth/useSessionGuard.test.tsx`: 18 passed
  - `src/features/activity/SafeMarkdownPreview.test.tsx`: 27 passed
  - `src/app/Topbar.test.tsx`: 28 passed
- **V8 Coverage (KAN-605 modules):** **99.18% statements, 95.02% branches, 98.23% functions, 99.12% lines**
  - `publicShareApi.ts`: 100% stmts, 96% branches
  - `ProjectPublicSharePanel.tsx`: 100% stmts, 98.16% branches
  - `CreatePublicShareModal.tsx`: 99.13% stmts, 91.22% branches
  - `PublicIssueDrawer.tsx`: 100% stmts, 95.86% branches
  - `PublicShareShellRoute.tsx`: 97.98% stmts, 94.69% branches
  - `HeaderPills.tsx`: 100% stmts, 95.52% branches
- **Build & Static Checks (`docs/qa/KAN-605/build-check.txt`):**
  - `tsc -b --noEmit`: exit 0
  - `eslint . --max-warnings 0`: exit 0
  - `vite build`: exit 0 (815 modules transformed)
  - Docs taxonomy & dashes audit: 0 violations

---

## 4. Final Sign-Off

Commit `0461e08c` aligns cleanly with KAN-604's governance and public share API contracts, enforces complete incognito isolation from auth/WS/telemetry, gates attachment proxy URL rewriting strictly on `show_attachments`, and passes all 160 tests with 99.18% statement coverage.

**Status: `APPROVED`**
