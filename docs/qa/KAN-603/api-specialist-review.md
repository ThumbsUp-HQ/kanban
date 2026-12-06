# API, DB & MCP Specialist Review: KAN-603 (`[KB-WORKSPACE-NAME-CONSOLIDATION]`)

- **Verdict:** `APPROVED`
- **Reviewer:** Backend Architect (API, DB & MCP Specialist)
- **Reviewed Commit:** `100b6308`
- **Scope:** Consolidation of workspace naming into authoritative `workspaces.name` by dropping `workspace_settings.display_name`, updating `initialize_workspace_settings()`, aligning all 3 REST workspace PATCH routes + `WorkspaceSettingsResponse` alias mirroring, updating MCP `configure_workspace`, and regenerating `openapi.json` / `schema.gen.ts`.

---

## 1. Files & Artifacts Audited

- `database/migrations/sql/p6_35_drop_workspace_settings_display_name.up.sql`, `p6_35_drop_workspace_settings_display_name.down.sql`, `database/migrations/versions/p6_35_drop_workspace_settings_display_name.py`
- `database/models/workspace_settings.py`
- `database/tests/migrations/test_p6_35_drop_workspace_settings_display_name_migration.py`
- `kanban/api/v1/admin/workspace_settings.py` and `kanban/api/v1/workspaces.py`
- `mcp/surfaces/admin/configure_workspace.py`
- `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts`
- `kanban/tests/api/test_workspace_settings.py`, `kanban/tests/api/test_workspaces_api.py`, `mcp/tests/admin/test_configure_workspace.py`
- `docs/qa/KAN-603/git-diff.patch` (1,777 lines)
- `docs/qa/KAN-603/migration-and-orm-check.txt` (11 passed)
- `docs/qa/KAN-603/unit-test-results.txt` (40 backend REST + 10 MCP + 93 frontend Vitest = 143 passed; 95% Python coverage)
- `docs/qa/KAN-603/build-check.txt` (`make check` + frontend typecheck/lint/build all exit 0)

---

## 2. Verification Matrix

### 2.1 Reversible Migration & ORM Parity - PASS
- `p6_35_drop_workspace_settings_display_name.up.sql` updates the `initialize_workspace_settings()` `SECURITY DEFINER` trigger first to stop inserting `display_name`, then drops `workspace_settings.display_name` (preventing concurrent insert races during DDL).
- `p6_35_drop_workspace_settings_display_name.down.sql` cleanly reverses the change: re-adds `display_name TEXT`, backfills `substring(w.name FROM 1 FOR 80)` from `workspaces` (with `'Workspace'` fallback for null/empty values), restores `NOT NULL` and `workspace_settings_display_name_check` (`BETWEEN 1 AND 80`), and restores the trigger function.
- `database/models/workspace_settings.py` drops the `display_name` mapped column and check constraint, achieving 100% column-level ORM parity (`test_orm_schema_parity` + `test_06_rls_catalog_gate` + `test_p6_35_drop_workspace_settings_display_name_migration_lifecycle` all pass: 11/11 in `migration-and-orm-check.txt`).
- **Merge Note:** Migration revision will be renumbered to `p6_36` on merge over KAN-604's `p6_35_project_public_shares`.

### 2.2 REST Endpoints & Backward-Compatible Alias Mirroring - PASS
- `PATCH /api/v1/workspaces/{id}` (`kanban/api/v1/workspaces.py`): validates trimmed `name` (1..200 chars, rejecting whitespace-only with `422 VALIDATION_FAILED`) and updates `workspaces.name` directly.
- `PATCH /api/v1/admin/workspace-settings` (`kanban/api/v1/admin/workspace-settings.py`): `WorkspaceSettingsUpdate` accepts `name` (1..200) and deprecated `display_name` (1..200, `deprecated=True`); `resolve_effective_workspace_name()` prefers `name` over `display_name`, validates trimmed length (1..200), and updates `workspaces.name`.
- `PATCH /api/v1/workspaces/{ref}/settings` (`kanban/api/v1/workspaces.py`): delegates to `resolve_effective_workspace_name(body)`, validates trimmed length (1..200), and updates `workspaces.name`.
- `WorkspaceSettingsResponse` (`build_workspace_settings_response`): sets `name` from `workspaces.name` and mirrors `display_name = resolved_name` (annotated `deprecated=True`).
- Verified end-to-end in `test_workspace_name_consolidation_and_alias_roundtrip_kan603` (including 122/150/200-char names, `name` precedence over `display_name`, whitespace-only 422 rejection across all 3 routes, and OpenAPI deprecation flags).

### 2.3 MCP `configure_workspace` Parity - PASS
- `mcp/surfaces/admin/configure_workspace.py` adds `"name"` to `_ALLOWED_SETTING_KEYS`, raises `_MAX_NAME_LEN` to `200`, validates both `name` and deprecated `display_name` (1..200 non-whitespace chars), normalizes `display_name` to `name` before calling `PATCH /api/v1/admin/workspace-settings` (preferring `name` when both are supplied), and projects `res.get("name") or res.get("display_name")` to `workspace`.
- Verified in `mcp/tests/admin/test_configure_workspace.py::test_configure_workspace_name_consolidation_and_alias_kan603` (10/10 passed).

### 2.4 OpenAPI / TypeScript Schema Regeneration, Coverage & `make check` - PASS
- `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` regenerated cleanly with `display_name` marked `deprecated: true` / `@deprecated` and `maxLength: 200` on `WorkspaceSettingsUpdate`.
- Frontend `WorkspaceSettingsPage.tsx` and `Sidebar.tsx` consume `name` cleanly (removing the redundant `Display Name` input and fixing `dedupeWorkspaces` to merge strictly by `id`/`slug`).

---

## 3. Quality Gate & Test Evidence Summary

- **Migration, ORM & RLS Gate (`docs/qa/KAN-603/migration-and-orm-check.txt`):** `11 passed in 1.40s`
- **Backend REST & MCP Tests (`docs/qa/KAN-603/unit-test-results.txt`):**
  - `test_workspace_settings.py` + `test_workspaces_api.py` + `test_entity_icons.py` + `test_feature_toggles_kan602.py`: `40 passed in 53.88s`
  - `mcp/tests/admin/test_configure_workspace.py`: `10 passed in 12.28s`
  - Frontend Vitest (`Sidebar.test.tsx` + `WorkspaceSettingsPage.test.tsx`): `93 passed` (2 files, 7.18s)
- **Python Coverage on Touched Files:** **95% total** (803 stmts, 26 miss, 298 branches, 33 partial)
  - `database/models/workspace_settings.py`: 100%
  - `kanban/api/v1/admin/workspace_settings.py`: 97%
  - `mcp/surfaces/admin/configure_workspace.py`: 97%
  - `kanban/api/v1/workspaces.py`: 93%
- **Static & Build Checks (`docs/qa/KAN-603/build-check.txt`):**
  - `uv run ruff check .`: All checks passed!
  - `uv run ruff format --check .`: 3,546 files already formatted
  - `uv run mypy`: Success: no issues found in 1520 source files
  - `uv run lint-imports`: Contracts: 2 kept, 0 broken
  - `scripts.check_no_dashes --all`: clean
  - `check-migrations --static-only`: OK (98 migrations, single head)
  - Frontend `tsc -b --noEmit`, `eslint . --max-warnings 0`, `vite build`: all exit 0

---

## 4. Final Sign-Off

Commit `100b6308` cleanly consolidates workspace naming into `workspaces.name` across PostgreSQL, SQLAlchemy ORM, all 3 REST PATCH endpoints, MCP `configure_workspace`, and generated OpenAPI/TypeScript schemas with full backward compatibility, 95% coverage, and zero static analysis findings.

**Status: `APPROVED`**
