# API, DB & Security Backend Specialist Review: KAN-623 (`[KB-WORKSPACE-HOME-PROJECT-REORDER]`)

- **Verdict:** `APPROVED`
- **Reviewer:** Backend Architect (API, DB & Security Backend Specialist)
- **Reviewed Commit:** `c8af9bda`
- **Scope:** Per-user project display order persistence (`public.user_preferences.project_order_json`), `PUT /api/v1/users/me/project-order`, unified per-caller ordering across `list_projects` and `autocomplete_projects` with backward-compatible keyset cursor pagination, and strict per-user `FORCE RLS` isolation.

---

## 1. Files & Artifacts Audited

- `database/migrations/sql/p6_36_user_project_order.up.sql`, `p6_36_user_project_order.down.sql`, `database/migrations/versions/p6_36_user_project_order.py`
- `database/models/principals.py` (`UserPreference.project_order_json`)
- `database/tests/migrations/test_p6_36_user_project_order_migration.py`
- `kanban/api/v1/user_settings.py` (`ProjectOrderPutRequest`, `ProjectOrderResponse`, `PUT /api/v1/users/me/project-order`)
- `kanban/services/projects.py` (`_user_project_order_cte`, `list_projects`, `autocomplete_projects`)
- `kanban/tests/api/test_user_project_order.py`
- `docs/qa/KAN-623/git-diff.patch`
- `docs/qa/KAN-623/unit-test-results.txt` (10 migration/ORM + 44 backend API + 105 frontend Vitest + zero-mock Playwright)
- `docs/qa/KAN-623/build-check.txt` (`make check` + frontend typecheck/lint/build all exit 0)

---

## 2. Verification Matrix

### 2.1 Reversible Migration & ORM Parity - PASS
- `p6_36_user_project_order.up.sql` adds `project_order_json JSONB NOT NULL DEFAULT '[]'::jsonb` to `public.user_preferences` with idempotent CHECK constraint `user_preferences_project_order_json_check` (`jsonb_typeof(project_order_json) = 'array' AND jsonb_array_length(project_order_json) <= 500`).
- `p6_36_user_project_order.down.sql` cleanly drops the CHECK constraint and `project_order_json` column.
- `database/models/principals.py` adds `project_order_json: Mapped[list[str]]` with `JSONB`, `nullable=False`, `default=list`, and `server_default=text("'[]'::jsonb")`.
- Verified in `test_p6_36_user_project_order_migration_lifecycle` (default `[]`, 500-item pass, `{}` object `CheckViolationError`, 501-item `CheckViolationError`, downgrade/re-upgrade) and `test_orm_schema_parity` (10/10 passed).
- **Merge Note:** Migration revision will be linearized to `p6_37` on merge over KAN-603's `p6_36`.

### 2.2 `PUT /api/v1/users/me/project-order` Validation & RLS Upsert - PASS
- Accessible to any authenticated workspace user at standard AAL1 (`Depends(get_principal)` + `Depends(get_rls_session)`), with no admin requirement and zero activity-ledger spam.
- `ProjectOrderPutRequest` (`extra="forbid"`, `max_length=2000` input bound) validates every key against `IDENTIFIER_PATTERN`, deduplicates preserving order, and caps persisted output at `MAX_PROJECT_ORDER_KEYS = 500`.
- Upserts `(principal.principal_id, principal.workspace_id, project_order_json, updated_at)` `ON CONFLICT (principal_id) DO UPDATE` under `FORCE RLS`, preserving other `user_preferences` fields (e.g., `timezone`) and returning `ProjectOrderResponse(project_keys=normalized_keys)`.
- Verified in `test_put_project_order_validation_dedupe_cap_and_aal1_access` (unauth 401, AAL1 `WORKSPACE_GUEST` 200, deduplication, 7 invalid 422 cases, 525->500 cap, `[]` reset).

### 2.3 Unified Per-User Sorting, Keyset Cursor Compatibility & RLS Isolation - PASS
- `_user_project_order_cte(caller)` builds a lateral CTE (`jsonb_array_elements_text(UserPreference.project_order_json) WITH ORDINALITY`) scoped to `(caller.principal_id, caller.workspace_id)` under `FORCE RLS`, mapping `project_key -> min(ordinality)`.
- `list_projects` left-joins `order_cte` and orders by `order_cte.c.sort_rank.asc().nulls_last(), Project.identifier.asc()`. Backward-compatible keyset pagination retains the existing identifier cursor format by resolving `cursor_rank` via scalar subquery against `order_cte` (`coalesce(..., _UNRANKED_PROJECT_RANK)`) and comparing `tuple_(effective_rank, Project.identifier) > tuple_(cursor_rank, literal(cursor_id))`.
- `autocomplete_projects` left-joins `order_cte` and orders by `order_cte.c.sort_rank.asc().nulls_last(), Project.name.asc(), Project.identifier.asc(), Project.id.asc()`.
- Verified in `test_per_user_rls_isolation_sorting_and_cursor_pagination`: independent User A vs User B ordering on both `list_projects` and `autocomplete_projects`, nonexistent stale keys (`GHOST`) ignored, newly created projects appear `NULLS LAST`, 3-page keyset cursor traversal matches exact custom order, and filtered autocomplete preserves caller's order.

### 2.4 Static Checks, Build & Coverage - PASS
- All newly introduced KAN-623 lines in `database/models/principals.py` (100% file), `kanban/api/v1/user_settings.py` (0 missed lines in lines 1416-1495; 85% file overall), and `kanban/services/projects.py` (0 missed lines in `_user_project_order_cte`, `list_projects`, and `autocomplete_projects`; 88% file overall) achieve **100% line coverage**.
- Frontend V8 coverage on new files (`WorkspaceProjectCard.tsx`, `projectOrder.ts`): **100% statements/lines/functions, 97.91% branches**.

---

## 3. Quality Gate & Test Evidence Summary

- **Migration & ORM Parity (`docs/qa/KAN-623/unit-test-results.txt`):** `10 passed in 1.39s`
- **Backend API & Per-User RLS (`docs/qa/KAN-623/unit-test-results.txt`):** `44 passed in 44.90s`
  - `kanban/tests/api/test_user_project_order.py`: 2 passed
  - `kanban/tests/api/test_projects.py`: 19 passed
  - `kanban/tests/api/test_user_personal_settings.py`: 11 passed
  - `kanban/tests/api/test_agent_onboarding_preferences.py`: 12 passed
- **Frontend Vitest (`docs/qa/KAN-623/unit-test-results.txt`):** `105 passed` (6 files, 8.07s; 11 in `WorkspaceProjectReorder_KAN623.test.tsx`)
- **Zero-Mock Playwright Live Verification:** PASSED (8 desktop/mobile light/dark screenshots captured)
- **Static & Build Checks (`docs/qa/KAN-623/build-check.txt`):**
  - `uv run ruff check .`: All checks passed!
  - `uv run ruff format --check .`: 3,563 files already formatted
  - `uv run mypy`: Success: no issues found in 1533 source files
  - `uv run lint-imports`: Contracts: 2 kept, 0 broken
  - `scripts.check_no_dashes --all`: clean
  - `check-migrations --static-only`: OK (99 migrations, single head)
  - Frontend `tsc -b --noEmit`, `eslint . --max-warnings 0`, `vite build`: all exit 0

---

## 4. Final Sign-Off

Commit `c8af9bda` delivers clean, reversible per-user project order persistence, strict AAL1 `FORCE RLS` isolation, backward-compatible keyset pagination, 100% coverage on all newly introduced KAN-623 code, and zero static analysis findings.

**Status: `APPROVED`**
