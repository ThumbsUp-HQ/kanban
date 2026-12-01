# API & Security Specialist Review - KAN-578

- **Ticket:** `KAN-578` (`[KB-WORKSPACE-WIKI-UI] Add Authenticated Workspace-Level Wiki (/wiki) UI, Workspace Docs Tree/Page Endpoints, and Fix Workspace-Doc Auth & Fail-Open Capabilities`)
- **Reviewer:** `api-spec-2` (API & Security Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan578-10d28c03`
- **Branch:** `feat/KAN-578-workspace-wiki`
- **Commit SHA:** `48eed60684d7d3046c32627264d4a42753e2e466`
- **Verdict:** **APPROVED**

## Scope Audited

1. **Workspace-Docs REST Endpoints & OpenAPI Parity (`kanban/api/v1/docs.py`, `kanban/services/docs.py`):**
   - `GET /api/v1/workspaces/docs/tree`: Wrapped in `timing_floor(floor_ms=25.0)` and `get_rls_session`. Executes a single query joining live `Page` rows to live workspace-level `Doc` rows (`Doc.project_id.is_(None)`, `ObjectRecord.deleted_at.is_(None)`), enforcing per-page `Capability.VIEW` evaluation and restricted-ancestor masking (`restricted=True` with zero id/title/slug leakage only when readable descendants exist).
   - `POST /api/v1/workspaces/docs/pages`: Wrapped in `timing_floor(floor_ms=25.0)` and `get_rls_session`, returning `201` with `ETag` and `Location` headers. Enforces `_require_workspace_doc_write`, selects the oldest editable live workspace-level `Doc` (`Capability.EDIT`), or auto-creates a default `"Workspace Wiki"` root `Doc` (`project_id=None`) when none exists.
   - OpenAPI specification (`kanban/web/openapi.json`), generated TypeScript types (`kanban/web/src/api/schema.gen.ts`), `README.md`, and `kanban/tests/test_feature_comparison_parity.py` (`304` paths, `408` operations) are synchronized (`check:api` exit `0`).

2. **Workspace-Doc Write Authorization & Fail-Closed Confinement (`kanban/services/docs.py`, `kanban/security/permissions.py`):**
   - Fixed `create_doc` (`body.project_id is None`) via `_require_workspace_doc_write`: fails closed with `403 INSUFFICIENT_CAPABILITY` for `WORKSPACE_GUEST`, project-only `VIEWER`/`MEMBER`, unbound or non-`ACTIVE` principals, OBO agents (`agent_principal_id`) lacking workspace write, `caller.read_only`, token scopes without `Capability.EDIT`, `ephemeral_project_id`, `scoped_project_id`, `scope_tier == "project"`, and project-restricted or non-`EDIT` `CredentialBoundary`.
   - Fixed `_check_boundary_project_allowlist` (`kanban/security/permissions.py:165-174`) so tokens bearing a project-restricted `CredentialBoundary` (`scope_tier == "project"`, `project_allowlist`, or `allowed_project_ids`) fail closed (`False` -> `Capability.NONE` -> `404` anti-enumeration on direct read, empty list on `tree`/`list_docs`) on workspace-level `doc` and `page` objects (`project_id IS NULL`).
   - Fixed `list_docs` (`kanban/services/docs.py:571-603`) to join `ObjectRecord.canonical_key` and return canonical `"docs/<slug>"` keys instead of `ltree` `hierarchy_path`.
   - Input normalization and secret push protection (`_clean_title`, `_clean_body`, `enforce_secret_push_protection`) remain enforced on all workspace doc/page writes. Zero DB schema migrations introduced.

3. **Frontend Capability Alignment (`DocsWorkspaceView.tsx` & `/wiki` Routes):**
   - Verified `/wiki` and `/wiki/:pageId` are registered strictly inside `RootShellLayout` outside `PUBLIC_PATH_PREFIXES`, and the fail-open `['EDIT', 'ADMIN']` fallback in `DocsWorkspaceView.tsx` was replaced with fail-closed server-capability derivation (`false` while loading or for `VIEWER`/`WORKSPACE_GUEST`).

## Verification Results

- **Backend Pytest + Coverage:** `65 passed` (`kanban/api/v1/docs.py`: `97%`, `kanban/security/permissions.py`: `96%`, `kanban/services/docs.py`: `95%`, `kanban/tests/api/test_workspace_docs.py`: `100%`).
- **Static & Architecture Gates:** `uv run ruff check` (`All checks passed!`), `uv run ruff format --check` (`5 files already formatted`), `uv run mypy` (`Success: no issues found in 5 source files`), `uv run lint-imports` (`Contracts: 2 kept, 0 broken`), and `python3 scripts/check_no_dashes.py --all` (`0`).
