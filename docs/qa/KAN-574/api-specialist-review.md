# API Specialist Gate Review - KAN-574

**Ticket:** KAN-574 (`[KB-SWITCHER-AUTOCOMPLETE-API] Fast Single-Query Project & Workspace Substring Autocomplete Endpoints`)
**Reviewed Commit / Branch:** `main` at `71100727` (`/home/adamoutler/kanban`)
**Reviewer Persona:** Backend Architect (`api-specialist`)
**Verdict:** APPROVED
**Status:** APPROVED

---

## Executive Summary

The implementation of `GET /api/v1/projects/autocomplete` and parameterized substring filtering on `GET /api/v1/workspaces` passes all Backend/API architecture, RLS isolation, SQL query efficiency, input validation, and OpenAPI schema parity checks. No blocking defects or security regressions were found.

---

## Detailed Verification Checklist

### 1. `GET /api/v1/projects/autocomplete` Architecture, Security & Performance
- **Route Ordering (`kanban/api/v1/projects.py:72-96`):** `@router.get("/autocomplete", response_model=ProjectAutocompleteResponse, ...)` is registered before `@router.get("/{project_ref}", ...)`, preventing Starlette from capturing `"autocomplete"` as a `project_ref`.
- **Auth & RLS Enforcement (`kanban/api/v1/projects.py:40-41, 77-84`):** Uses `Caller = Annotated[PrincipalContext, Depends(get_principal)]` and `Session = Annotated[AsyncSession, Depends(get_rls_session)]`, enforcing PostgreSQL `FORCE ROW LEVEL SECURITY` (`kanban_app`) and `Workspace` boundary validation.
- **Soft-Delete Exclusion (`kanban/services/projects.py:383-393`):** Joins `ObjectRecord` on `ObjectRecord.id == Project.id` and `ObjectRecord.object_type == ObjectKind.PROJECT`, filtering `Project.workspace_id == caller.workspace_id` and `ObjectRecord.deleted_at.is_(None)`.
- **`CredentialBoundary` & Ephemeral Scoping (`kanban/services/projects.py:357-401`, matched to `kanban/security/boundary.py:160-167`):**
  - Fails closed when `boundary.scope_tier == "project"` and `boundary.project_allowlist` is empty (`items=[], has_more=False, total_count=0`).
  - Filters `Project.id == caller.ephemeral_project_id` when `caller.ephemeral_project_id` is set.
  - Filters `Project.id.in_(boundary.project_allowlist)` when `boundary.project_allowlist` is non-empty.
- **Single-SQL-Query `COUNT(*) OVER()` (`kanban/services/projects.py:361-440`):**
  - Projects lightweight columns only (`id`, `workspace_id`, `identifier`, `name`, `icon_type`, `icon_emoji`, `icon_sha256`, `func.count().over().label("total_count")`) with zero N+1 `serialize_project()` calls.
  - Deterministic ordering (`Project.name.asc(), Project.identifier.asc(), Project.id.asc()`) with `.limit(limit)` (`ge=1, le=500`, default `200`).
  - Verified in `test_project_autocomplete_155_projects_single_query_and_pagination` and `docs/qa/KAN-574/contract-sample.json`: 155 seeded projects execute with `project_select_sql_count: 1` for both `limit=150` (`returned_count: 150`, `total_count: 155`, `has_more: true`) and `limit=200` (`returned_count: 155`, `total_count: 155`, `has_more: false`).
- **Response Schemas (`kanban/api/v1/schemas/projects.py:229-265`):**
  - `ProjectAutocompleteItem` and `ProjectAutocompleteResponse` both set `ConfigDict(extra="forbid")`.
  - Item fields match contract: `id`, `workspace_id`, `identifier`, `name`, `icon_type`, `icon_emoji`, `icon_url` (built via `build_entity_icon_url("projects", row.id, coerce_icon_type(row.icon_type), row.icon_sha256)`).

### 2. `GET /api/v1/workspaces`, Shared `query_filter` & Input Hardening
- **Shared Query Helper (`kanban/services/query_filter.py:13-39`):**
  - `reject_lone_surrogates` rejects UTF-16 lone surrogate code points (`0xD800-0xDFFF`) with HTTP `422` `INVALID_UTF8_SURROGATE` prior to SQL execution (`100%` line/branch coverage).
  - `escape_ilike_literal` escapes `\`, `%`, and `_` in safe order (`\\`, `\%`, `\_`).
  - `build_ilike_substring_pattern` validates surrogates, trims whitespace, returns `None` for empty/whitespace-only input, and wraps escaped literals in `%...%`.
- **Workspace Endpoint (`kanban/api/v1/workspaces.py:143-246`):**
  - Adds `q: Annotated[str | None, Query(max_length=120)] = None` and `limit: Annotated[int, Query(ge=1, le=500)] = 200`, preserving Python defaults for direct invocation (verified in `test_case_10_workspaces_boundary_fallback_and_surrogates`).
  - Preserves `response_model=list[WorkspaceResponse]`, `session_factory is None` fallback, `kb_auth_list_user_workspaces(:p_id)` RPC, `CredentialBoundary.allows_workspace(...)`, and current-workspace fallback without altering DB functions.
  - Uses `ESCAPE '\'` alongside `build_ilike_substring_pattern(q)` in both `_fetch_current_workspace_row` and the `kb_auth_list_user_workspaces` query (`ORDER BY name ASC, slug ASC, id ASC` when `pattern` is present), and applies `workspaces[:limit]`.
- **Acceptance Criteria Verified in Live DB Tests (`kanban/tests/api/test_projects.py:757-1108`, `kanban/tests/api/test_workspaces_api.py:970-1133`, `docs/qa/KAN-574/contract-sample.json`):**
  - `q=S` / `q=s` -> `S101DL`, `S102DL`, `S103DL`, `S111DL`.
  - `q=S10` -> `S101DL`, `S102DL`, `S103DL`.
  - `q=B` -> `A543BL`.
  - `q=L` -> all 5 sorted (`A543BL`, `S101DL`, `S102DL`, `S103DL`, `S111DL`).
  - `GET /api/v1/workspaces?q=G` -> matches `"General"` and `"Engineering"` (`is_current` preserved).
  - Literal `%`, `_`, `\` escaping verified on both endpoints against PostgreSQL 16.
  - Bounds (`limit=0`, `limit=501`, `q` length `121` -> `422`) and lone surrogates (`\ud800`, `abc\udfffxyz` -> `422 INVALID_UTF8_SURROGATE`) verified.

### 3. OpenAPI, Metrics Parity, Build & Test Coverage
- **OpenAPI & Client Type Parity (`docs/qa/KAN-574/build-check.txt`):**
  - `pnpm --dir kanban/web check:api` passed (`EXIT=0`), confirming `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` are synchronized with zero diff.
  - `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, and `pnpm --dir kanban/web build` all passed (`EXIT=0`).
  - `make check` passed (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`: 88 migrations, single head `p6_26_entity_icons_and_general_ws`).
- **Metrics Parity (`README.md:176`, `kanban/tests/test_feature_comparison_parity.py:181-190`):**
  - Updated and asserted at `300` paths, `404` operations, and `396` schemas.
- **Test & Coverage Evidence (`docs/qa/KAN-574/unit-test-results.txt`):**
  - `73 passed` across `test_projects.py`, `test_workspaces_api.py`, `test_entity_icons.py`, `test_workspace_settings.py`, `test_export_openapi.py`, and `test_feature_comparison_parity.py` (`PYTEST_EXIT=0`).
  - Combined branch coverage across modified backend files is `95%` (`832` stmts, `21` missed, `196` branches, `33` partial; `query_filter.py` `100%`, `schemas/projects.py` `100%`, `services/projects.py` `98%`, `api/v1/projects.py` `96%`, `api/v1/workspaces.py` `90%`).

---

## Gate Verdict

**APPROVED** - Ready for UI Specialist Gate and `reality-checker` final forensic gate.
