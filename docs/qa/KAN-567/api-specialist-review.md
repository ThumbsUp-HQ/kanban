# API Specialist Gate Review - KAN-567

**Ticket:** KAN-567 (`[KB-ICON-PICKER-MODALS-SETTINGS] Wire EntityIconPicker into CreateWorkspaceModal, CreateProjectModal, WorkspaceSettingsPage & ProjectSettingsPage`)
**Reviewer:** Backend Architect (API Specialist Gate)
**Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-2-Engineer-for-KAN-567-Modals---Settings-IconPicker-self-0f1c7eb2`
**Status:** APPROVED

---

## 1. Creation Modals & Backend DTO Parity

- **Workspace Creation (`kanban/web/src/features/workspaces/CreateWorkspaceModal.tsx`):**
  - `POST /api/v1/workspaces` sends `{ name, slug, icon_type }` with `icon_type: 'letters'` by default, or `icon_type: 'emoji'` plus `icon_emoji` when an emoji is selected. No extra client-only fields (`imageBlob`, `previewUrl`, `imageFilename`) are ever serialized, matching the `KAN-565` `CreateWorkspaceRequest` `ConfigDict(extra="forbid")` schema.
  - Bootstraps `X-CSRF-Token` via `ensureSessionCsrfToken()` and sends `credentials: 'same-origin'`.
- **Project Creation (`kanban/web/src/features/projects/CreateProjectModal.tsx`):**
  - `POST /api/v1/projects` sends `{ name, identifier, description_markdown, modules_enabled, icon_type }` (plus `icon_emoji` only when `icon_type === 'emoji'`, and `skip_loaded_sequence_numbers` only when `skipLoadedSeqTouched` is true), matching `ProjectCreate` `ConfigDict(extra="forbid")` strictly.
- **Atomic Two-Step Picture Creation & Retry Safety:**
  - When `iconValue.iconType === 'image' && iconValue.imageBlob` is selected in either modal, `POST` intentionally creates the entity with `icon_type: 'letters'` first, persists the response in state (`setCreatedWorkspace(created)` / `setCreatedProject(created)`) and locks text inputs (`disabled={isSubmitting || createdWorkspace !== null}` / `createdProject !== null`), then executes `uploadWorkspaceIcon` (`PUT /api/v1/workspaces/{id}/icon`) or `uploadProjectIcon` (`PUT /api/v1/projects/{identifier}/icon`) via `apiFetch` with `FormData` (`file`) and a fresh `ensureSessionCsrfToken()` header.
  - Confirmed in `kanban/web/src/api/client.ts` (`isPlainBody`): `FormData` bodies bypass `JSON.stringify` and omit any forced `Content-Type: application/json`, letting the browser supply the multipart boundary while retaining CSRF and AAL2 step-up handling.
  - On `413` / `415` / network failure during `PUT .../icon`, both `Retry Icon Upload`, `Continue with Letters`, and subsequent form `onSubmit` calls short-circuit on `if (createdWorkspace)` / `if (createdProject)` so a duplicate `POST` is never issued. Closing/canceling after partial failure calls `finalizeWorkspaceCreation` / `finalizeProjectCreation(pending, false)` so caches stay consistent.

---

## 2. Settings Pages, Role Gating & Cache/Event Sync

- **Workspace Settings (`kanban/web/src/features/settings/WorkspaceSettingsPage.tsx`):**
  - **Role Gating:** Non-admin callers (`!isWsOrServerAdmin && !isProjectAdminOnly`) are blocked from the settings form and shown a read-only `EntityAvatar` sourced from `GET /api/v1/workspaces`; inside the General tab, `EntityIconPicker` renders only when `isWsOrServerAdmin` is true (with a read-only `EntityAvatar` fallback), and `handleWorkspaceIconChange`, `handleWorkspaceIconUpload`, and `handleWorkspaceIconReset` all fail closed when `!isWsOrServerAdmin`.
  - **Transport Operations:**
    - `letters` / `emoji` selections issue `PATCH /api/v1/admin/workspace-settings` with `{ icon_type, icon_emoji }` and rollback UI state on error.
    - `image` uploads issue `PUT /api/v1/workspaces/{workspaceRef}/icon` via `apiFetch` with `FormData` + fresh `X-CSRF-Token`.
    - Resetting from `image` back to `letters` executes `onResetImage` (`DELETE /api/v1/workspaces/{workspaceRef}/icon`), updates local state to `'letters'` before `EntityIconPicker.handleSelectLetters` invokes `onChange`, and short-circuits at `if (prev.iconType !== 'emoji' && next.iconType === 'letters')` to avoid a redundant `PATCH`.
  - **Cache & Event Propagation:** `broadcastWorkspaceUpdated` invalidates `['workspaces']`, `['system', 'status']`, and `['projects']`, and dispatches `window` custom event `kb:workspace-updated`.
- **Project Settings (`kanban/web/src/features/settings/ProjectSettingsPage.tsx`):**
  - **Role Gating:** Non-admin callers (`!isProjectAdmin`) hit the read-only gate showing `EntityAvatar`; `handleProjectIconChange`, `handleProjectIconUpload`, and `handleProjectIconReset` all guard on `canMutateProject()` (`is_project_admin === true || capabilities.includes('ADMIN')`).
  - **Transport Operations:** Uses `PATCH /api/v1/projects/{projectKey}` for `letters`/`emoji`, `PUT /api/v1/projects/{projectKey}/icon` (`FormData` + CSRF) for `image`, and `DELETE /api/v1/projects/{projectKey}/icon` for `image -> letters` reset without duplicate `PATCH`.
  - **Cache & Event Propagation:** `broadcastProjectUpdated` updates `qk.project(projectKey)` via `setQueryData`, invalidates `qk.project(projectKey)` and `qk.projects()`, and dispatches `kb:project-updated`.

---

## 3. Evidence & QA Proof Audit

- `docs/qa/KAN-567/test-results.json`: Confirms `post_project_icon_type: "letters"`, `post_project_count_across_retry: 1`, `put_project_icon_count: 2`, `put_project_csrf_header: "csrf-token-kan-567"`, `put_workspace_icon_count: 1`, `delete_project_icon_count: 1`, all three custom events (`kb:project-created`, `kb:workspace-updated`, `kb:project-updated`), zero horizontal overflow on tablet/mobile, zero inline styles, and all 11 Playwright screenshots captured.
- `docs/qa/KAN-567/unit-test-results.txt`: 4/4 Vitest test files and 137/137 tests passed (`CreateWorkspaceModal.test.tsx`, `CreateProjectModal.test.tsx`, `WorkspaceSettingsPage.test.tsx`, `ProjectSettingsPage.test.tsx`), with 100% Stmts / 100% Lines / 100% Funcs / >95% Branch coverage on `CreateWorkspaceModal.tsx` (95.29% branch) and `CreateProjectModal.tsx` (95.14% branch).
- `docs/qa/KAN-567/build-check.txt`: `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `tsc -b && vite build` (777 modules) all passed with zero errors and zero warnings.
- `docs/qa/KAN-567/message-to-reality-checker.md`: Documents verification scope, regression suites, CSS token checks, and untouched forbidden files cleanly.

---

Status: APPROVED
