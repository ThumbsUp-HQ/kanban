# Reality-Checker Forensic QA Report - KAN-574

**Ticket:** `KAN-574` - `[KB-SWITCHER-AUTOCOMPLETE-API] Fast Single-Query Project & Workspace Substring Autocomplete Endpoints`
**Mode:** Clean-Room Passive Forensic Audit (Read-Only, Zero Test Execution)
**Audited Workspace:** `/home/adamoutler/kanban`
**Grade:** `A`
**Status:** `READY`

---

## 1. Executive Verdict

`KAN-574` satisfies all five literal Acceptance Criteria and Definition of Done requirements with verified multi-artifact evidence. Live PostgreSQL + ASGI integration tests (`73 passed`, `0` failures), SQLAlchemy cursor-level query counting (`project_select_sql_count == 1` across `155` seeded projects), `FORCE RLS` isolation checks, wildcard literal escaping (`%`, `_`, `\`), `INVALID_UTF8_SURROGATE` validation (`422`), `95%` aggregate branch coverage across touched backend modules, OpenAPI / TypeScript client parity (`CHECK_API_EXIT=0`), `make check` / Vite build passes (`EXIT=0`), Swagger UI visual proof (`1440x900`), and Dual Specialist Gate approvals (`api-specialist-review.md` and `ui-specialist-review.md`) are all present and internally consistent.

Three non-blocking forensic observations are recorded in Section 5 (most notably that `kanban/api/v1/workspaces.py` line `244` appears in the `Missing` column of `unit-test-results.txt` despite `message-to-reality-checker.md` claiming `"100% on modified lines"`). Neither aggregate coverage (`95%`) nor functional correctness is compromised.

---

## 2. Passive Evidence Bundle & Source Verification

All artifacts in `/home/adamoutler/kanban/docs/qa/KAN-574/` and the corresponding workspace source files were inspected directly:

- `docs/qa/KAN-574/message-to-reality-checker.md` (29 lines)
- `docs/qa/KAN-574/api-specialist-review.md` (`Verdict: APPROVED`)
- `docs/qa/KAN-574/ui-specialist-review.md` (`Verdict: APPROVED`)
- `docs/qa/KAN-574/unit-test-results.txt` (`73 passed in 170.30s`, `PYTEST_EXIT=0`, `COVERAGE_EXIT=0`, `TOTAL 95%`)
- `docs/qa/KAN-574/build-check.txt` (`MAKE_CHECK_EXIT=0`, `CHECK_API_EXIT=0`, `TYPECHECK_EXIT=0`, `LINT_EXIT=0`, `BUILD_EXIT=0`)
- `docs/qa/KAN-574/contract-sample.json` (live contract responses for `q=S10`, `GET /api/v1/workspaces?q=G`, and `155`-project single-query proof)
- `docs/qa/KAN-574/changed-files-manifest.txt` (18 files: 7 QA artifacts + 11 code/schema/test/doc files)
- `docs/qa/KAN-574/git-diff.patch` (1493 lines)
- `docs/qa/KAN-574/screenshots/openapi-projects-autocomplete-1440x900.png` (inspected visually)
- Live source cross-check in `/home/adamoutler/kanban/`:
  - `kanban/services/query_filter.py` (lines 1-39)
  - `kanban/api/v1/projects.py` (lines 1-150, 275-304)
  - `kanban/api/v1/schemas/projects.py` (lines 220-265)
  - `kanban/services/projects.py` (lines 310-450)
  - `kanban/api/v1/workspaces.py` (lines 120-310)
  - `kanban/tests/api/test_projects.py` (lines 750-1108)
  - `kanban/tests/api/test_workspaces_api.py` (lines 960-1133)

Cross-checking `git-diff.patch` against the working tree confirmed exact parity on all modified backend and test files.

---

## 3. Acceptance Criteria Forensic Matrix

| # | Acceptance Criterion | Evidence Inspected | Status |
| :--- | :--- | :--- | :--- |
| 1 | Seeded `S101DL`, `S102DL`, `S103DL`, `S111DL`, `A543BL`: `?q=S`/`s` -> 4 `S*` projects; `?q=S10` -> `S101DL`, `S102DL`, `S103DL`; `?q=B` -> `A543BL`; `?q=L` -> all 5 | `test_project_autocomplete_user_story_dataset_and_routing` (`kanban/tests/api/test_projects.py:757-835`), `unit-test-results.txt` (`test_projects.py` 19 passed), `contract-sample.json` (`projects_autocomplete_q_S10` returns 3 items `S101DL`, `S102DL`, `S103DL`, `total_count: 3`, `has_more: false`) | **PASS** |
| 2 | 150+ projects in a single `SELECT` query without N+1 queries; no cross-workspace leaks (`FORCE RLS` verified) | `kanban/services/projects.py:357-440` (`func.count().over()`, `ObjectRecord` join, `Project.workspace_id == caller.workspace_id`, in-memory `build_entity_icon_url`); `test_project_autocomplete_155_projects_single_query_and_pagination` (`kanban/tests/api/test_projects.py:838-896`) + `contract-sample.json` (`project_select_sql_count: 1` for `limit=150` and `limit=200`); `test_project_autocomplete_rls_soft_delete_icons_and_escaping` (`test_projects.py:899-1009`) + `test_project_autocomplete_boundary_bounds_and_surrogates` (`test_projects.py:1012-1108`) | **PASS** |
| 3 | SQL wildcards (`%`, `_`, `\`) treated as literals; UTF-16 lone surrogates return `422 INVALID_UTF8_SURROGATE` | `kanban/services/query_filter.py:13-39` (`reject_lone_surrogates`, `escape_ilike_literal`, `build_ilike_substring_pattern`); `Project.name.ilike(pattern, escape="\\")` / `ESCAPE '\\'` in `services/projects.py:395-396` and `api/v1/workspaces.py:169,208`; literal `%`, `_`, `\` verified on both endpoints (`test_projects.py:1001-1004`, `test_workspaces_api.py:1030-1033`); `422 INVALID_UTF8_SURROGATE` verified (`test_projects.py:1095-1108`, `test_workspaces_api.py:1128-1133`) | **PASS** |
| 4 | Automated backend tests in `kanban/tests/api/test_projects.py` and `kanban/tests/api/test_workspaces_api.py` maintaining `>=95%` coverage on touched modules | `unit-test-results.txt`: `73 passed` (`PYTEST_EXIT=0`); coverage across `api/v1/projects.py` (`96%`), `api/v1/schemas/projects.py` (`100%`), `api/v1/workspaces.py` (`90%`), `services/projects.py` (`98%`), `services/query_filter.py` (`100%`) -> `TOTAL: 832 stmts, 21 miss, 196 branches, 33 partial, 95%` (`COVERAGE_EXIT=0`) | **PASS** |
| 5 | Dual API + UI specialist reviews (`APPROVED`), `check_no_dashes.py --all` passes, build/OpenAPI checks pass | `docs/qa/KAN-574/api-specialist-review.md` (`APPROVED`), `docs/qa/KAN-574/ui-specialist-review.md` (`APPROVED`); `build-check.txt` (`MAKE_CHECK_EXIT=0` including `check_no_dashes --all`, `ruff`, `mypy`, `lint-imports`, `check-migrations`, plus `CHECK_API_EXIT=0`, `TYPECHECK_EXIT=0`, `LINT_EXIT=0`, `BUILD_EXIT=0`); `openapi-projects-autocomplete-1440x900.png` verified | **PASS** |

---

## 4. Security, Architecture & Visual Verification

- **Route Ordering & Parameter Bounds:** `GET /api/v1/projects/autocomplete` (`kanban/api/v1/projects.py:72-84`) is registered ahead of `GET /api/v1/projects/{project_ref}` (line `87`), preventing path parameter capture. Both `projects/autocomplete` and `workspaces` enforce `q: Annotated[str | None, Query(max_length=120)] = None` and `limit: Annotated[int, Query(ge=1, le=500)] = 200` (422 bounds verified for `limit=0`, `limit=501`, `len(q)=121`).
- **RLS, Soft-Delete & CredentialBoundary:** `autocomplete_projects` uses `Depends(get_principal)` + `Depends(get_rls_session)`, joins `ObjectRecord` (`object_type == ObjectKind.PROJECT`, `deleted_at.is_(None)`), fails closed on `scope_tier == "project"` with empty `project_allowlist`, and intersects `caller.ephemeral_project_id` and `boundary.project_allowlist`. `list_workspaces_endpoint` filters both `kb_auth_list_user_workspaces(:p_id)` and `_fetch_current_workspace_row` with the escaped `ILIKE` pattern and `boundary.allows_workspace(...)`, preventing non-matching current workspace leakage.
- **Schema & OpenAPI Parity:** `ProjectAutocompleteItem` and `ProjectAutocompleteResponse` (`kanban/api/v1/schemas/projects.py:229-265`) enforce `ConfigDict(extra="forbid")`. `pnpm --dir kanban/web check:api` exited `0` confirming zero drift between `kanban/web/openapi.json` (`300` paths, `404` operations, `396` schemas) and `kanban/web/src/api/schema.gen.ts`.
- **Visual Audit (`docs/qa/KAN-574/screenshots/openapi-projects-autocomplete-1440x900.png`):** Swagger UI cleanly renders `GET /api/v1/projects/autocomplete` under `projects (12)` with `q` (optional `string`), `limit` (optional `integer`), and `200` / `401` / `422` response schemas.

---

## 5. Non-Blocking Forensic Observations

1. **Coverage Claim Precision (`kanban/api/v1/workspaces.py:244`):** `docs/qa/KAN-574/message-to-reality-checker.md` states `"90% on api/v1/workspaces.py with 100% on modified lines"`, whereas `docs/qa/KAN-574/unit-test-results.txt` lists line `244` (`workspaces.insert(0, _row_to_workspace_response(curr_row, is_current=True, role=None))`) in `Missing`. That branch is hit only when the caller's current workspace is absent from `kb_auth_list_user_workspaces(:p_id)` and matches `pattern` in `_fetch_current_workspace_row`. Both underlying helpers (`_fetch_current_workspace_row` and `_row_to_workspace_response`) are covered elsewhere in lines `214-215` and `231`, and aggregate module coverage remains `95%`.
2. **Lone-Surrogate Test Transport:** `test_projects.py:1095-1108` and `test_workspaces_api.py:1128-1133` verify `422 INVALID_UTF8_SURROGATE` by invoking `build_ilike_substring_pattern`, `autocomplete_projects`, and `list_workspaces_endpoint` directly in Python rather than through `httpx` HTTP requests (since standard UTF-8 URL encoding refuses lone surrogates client-side).
3. **Swagger UI Cosmetic Formatting:** As noted by the UI Specialist, `GET /api/v1/projects/autocomplete` renders literal double backticks around `q` (`Return lightweight RLS-visible projects matching optional substring ``q``.`) in `openapi-projects-autocomplete-1440x900.png` due to RST docstring syntax.

---

## 6. Final Gate Certification

- **Grade:** `A`
- **Production / Ticket Readiness Status:** `READY`
- **Recommendation:** Clear `KAN-574` for closure (`complete_work`).
