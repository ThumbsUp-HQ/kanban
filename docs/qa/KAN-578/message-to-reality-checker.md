# KAN-578 Verification Proof Packet

- **Ticket:** `KAN-578` (`[KB-WORKSPACE-WIKI-UI] Add Authenticated Workspace-Level Wiki (/wiki) UI, Workspace Docs Tree/Page Endpoints, and Fix Workspace-Doc Auth & Fail-Open Capabilities`)
- **Branch:** `feat/KAN-578-workspace-wiki`
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan578-10d28c03`

## Summary of Implementation & Security Hardening

1. **Backend Workspace-Docs Endpoints (`kanban/api/v1/docs.py`, `kanban/services/docs.py`):**
   - Added `GET /api/v1/workspaces/docs/tree` (single SQL query joined to live workspace `Doc` rows where `Doc.project_id IS NULL` and `deleted_at IS NULL`, wrapped in `timing_floor(floor_ms=25.0)` and `get_rls_session`, omitting restricted subtrees that have zero readable descendants so no page-count topology leaks).
   - Added `POST /api/v1/workspaces/docs/pages` (`201 Created`, `ETag` + `Location` headers, `timing_floor(floor_ms=25.0)`, `get_rls_session`), reusing the oldest editable workspace `Doc` (`project_id IS NULL`) or auto-creating a default `"Workspace Wiki"` root `Doc` if none exists.
   - Synced `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` (`check:api` exit `0`), and updated `README.md` + `kanban/tests/test_feature_comparison_parity.py` (`304` paths, `408` operations, `398` schemas).

2. **Backend Authorization & Boundary Hardening (`kanban/services/docs.py`, `kanban/security/permissions.py`):**
   - Fixed `create_doc` when `body.project_id is None` via `_require_workspace_doc_write`: strictly rejects `WORKSPACE_GUEST`, project-level `VIEWER`/`MEMBER`, unbound principals, inactive principals, OBO `agent_principal_id` lacking workspace write, `read_only=True`, read/comment-only token scopes, `ephemeral_project_id`, `scoped_project_id`, `scope_tier == "project"`, and project-restricted or non-`EDIT` `CredentialBoundary` tokens with uniform `403 INSUFFICIENT_CAPABILITY`.
   - Fixed `_check_boundary_project_allowlist` in `kanban/security/permissions.py` so any project-restricted `CredentialBoundary` (`scope_tier == "project"`, `project_allowlist`, or `allowed_project_ids`) fails closed (`Capability.NONE` -> `404` anti-enumeration) on workspace-level `doc` and `page` objects (`project_id IS NULL`).
   - Fixed `list_docs` in `kanban/services/docs.py` to select `ObjectRecord.canonical_key` (`"docs/<slug>"`) instead of `Doc.hierarchy_path`.

3. **Frontend Authenticated `/wiki` Route & Fail-Closed Capabilities (`kanban/web/src/`):**
   - Added authenticated `/wiki` and `/wiki/:pageId` (plus `/workspace/docs*` redirects) inside `RootShellLayout` in `routes.tsx`, strictly outside `PUBLIC_PATH_PREFIXES` (`useSessionGuard.ts` untouched) and leaving `/docs` (`DocsCenterPage`) intact.
   - Added `📚 Wiki` (`data-testid="sidebar-workspace-wiki"`, `to="/wiki"`) in `Sidebar.tsx` strictly inside `Workspace navigation` directly after `Stickies`, updated `computeCurrentSection` in `AppShell.tsx` -> `'Wiki'` for `/wiki*`, and registered `Go to Workspace Wiki` in `CommandPalette.tsx`.
   - Added `scope?: 'project' | 'workspace'` to `DocsWorkspaceView.tsx`, `DocsTreeNav.tsx`, `PageEditorPane.tsx`, and `OutlineAndVersionsRail.tsx` (preserving `KAN-579`'s `<SafeMarkdownPreview />` in `OutlineAndVersionsRail.tsx`), plus `fetchWorkspaceDocsTree()` and `createWorkspacePage()` in `docsApi.ts` and `qk.workspaceDocsTree()` in `queryKeys.ts` (invalidated on `kb:workspace-switched`).
   - Removed the fail-open `['EDIT', 'ADMIN']` capability fallback in `DocsWorkspaceView.tsx`; `deriveDocsCapabilities` computes `canEdit` and `canDelete` strictly fail-closed (`false` while loading or for `VIEWER`/`WORKSPACE_GUEST`), hiding formatting toolbar (`MarkdownEditor.tsx`), `+ New Doc`, subpage/move buttons, `+ Link Issue`, and version `Restore` buttons in read-only mode.
   - Added mobile `@media (max-width: 768px)` wrap rules on `.docs-metadata-bar` in `DocsWorkspaceView.css` so breadcrumbs and action pills stack cleanly at `390x844` with zero JSX `style={{...}}` and `tokens.css` untouched.

4. **Zero-Mock Live Playwright Screenshots (`docs/qa/KAN-578/screenshots/`):**
   - `wiki-editor-light-1440x900.png` (`1440x900` Light: authenticated `/wiki/:pageId` 3-pane workspace wiki editor + Sidebar `📚 Wiki` active).
   - `wiki-editor-dark-1440x900.png` (`1440x900` Dark: `/wiki/:pageId` workspace wiki editor).
   - `wiki-editor-mobile-390x844.png` (`390x844` Mobile: `/wiki/:pageId` responsive mobile sheet bar + stacked metadata bar).
   - `wiki-viewer-readonly-light-1440x900.png` & `wiki-viewer-readonly-dark-1440x900.png` (`1440x900` Light/Dark: read-only `VIEW`-only user with static title and zero create/edit/delete/toolbar/restore/link affordances).
   - `sidebar-wiki-link-light.png` (Sidebar `Workspace navigation` showing `📚 Wiki` directly below `Stickies`).
   - `docs-center-intact-light-1440x900.png` (`1440x900` Light: `/docs` Documentation Center completely intact).
