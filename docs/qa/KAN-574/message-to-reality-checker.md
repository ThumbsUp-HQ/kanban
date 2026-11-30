# Message to Reality Checker - KAN-574

## Ticket
- `KAN-574`: `[KB-SWITCHER-AUTOCOMPLETE-API] Fast Single-Query Project & Workspace Substring Autocomplete Endpoints`

## Implemented Changes
1. **Shared Surrogate & `ILIKE` Escape Validator (`kanban/services/query_filter.py`)**:
   - Implemented `reject_lone_surrogates`, `escape_ilike_literal`, and `build_ilike_substring_pattern`.
   - Rejects UTF-16 lone surrogates (`0xD800 <= ord(ch) <= 0xDFFF`) before UTF-8 encoding or SQL execution by raising `ProblemException(code="INVALID_UTF8_SURROGATE", status=422, title="Invalid UTF-8 Surrogate")`.
   - Trims `q` and escapes `\`, `%`, `_` (`\` first) before wrapping in `%...%` for SQL `ILIKE ... ESCAPE '\'`.

2. **Fast Single-Query Project Autocomplete (`kanban/api/v1/projects.py`, `kanban/services/projects.py`, `kanban/api/v1/schemas/projects.py`)**:
   - Added `ProjectAutocompleteItem` and `ProjectAutocompleteResponse` (`ConfigDict(extra="forbid")`).
   - Registered `GET /api/v1/projects/autocomplete` before `GET /api/v1/projects/{project_ref}` with `q` (`max_length=120`) and `limit` (`ge=1, le=500, default=200`), `Depends(get_principal)`, and `Depends(get_rls_session)`.
   - Implemented single-query `autocomplete_projects` joining `ObjectRecord` (`ObjectRecord.id == Project.id`, `ObjectRecord.object_type == ObjectKind.PROJECT`, `ObjectRecord.deleted_at.is_(None)`), enforcing `FORCE RLS`, `caller.ephemeral_project_id`, and `caller.credential_boundary` (`project_allowlist` / `scope_tier == "project"`), computing `total_count` via `func.count().over()`, ordering deterministically (`name, identifier, id`), and computing `icon_url` in memory via `build_entity_icon_url` with zero N+1 queries.

3. **Workspace Substring Filter (`kanban/api/v1/workspaces.py`)**:
   - Updated `list_workspaces_endpoint` with `q: Annotated[str | None, Query(max_length=120)] = None` and `limit: Annotated[int, Query(ge=1, le=500)] = 200`, keeping direct Python invocation backwards-compatibility.
   - Enforces lone surrogate validation, escaped `ILIKE :pat ESCAPE '\'` across `name` or `slug` on both `kb_auth_list_user_workspaces(:p_id)` and the current-workspace fallback query (preventing non-matching current workspace prepending), `caller.credential_boundary.allows_workspace(...)`, and `[:limit]`.

4. **OpenAPI, TypeScript Client & README Parity (`kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`, `README.md`, `kanban/tests/test_feature_comparison_parity.py`)**:
   - Regenerated `openapi.json` and `schema.gen.ts` (`300` paths, `404` operations, `396` schemas) and updated README/parity assertions.

## Verification Artifacts
- Unit & Coverage Results (`73` passed in `test_projects.py`, `test_workspaces_api.py`, `test_entity_icons.py`, `test_workspace_settings.py`, `test_export_openapi.py`, `test_feature_comparison_parity.py`; `95%` aggregate branch coverage across touched modules; `100%` on `schemas/projects.py` and `query_filter.py`, `98%` on `services/projects.py`, `96%` on `api/v1/projects.py`, `90%` on `api/v1/workspaces.py` with `100%` on modified lines): `docs/qa/KAN-574/unit-test-results.txt`
- Static & Production Build Log (`make check`, `check:api`, `typecheck`, `lint`, `build` all exit `0`): `docs/qa/KAN-574/build-check.txt`
- Live ASGI + PostgreSQL Contract Sample & 155-Project Single-Query Proof (`project_select_sql_count == 1`): `docs/qa/KAN-574/contract-sample.json`
- OpenAPI Swagger UI Screenshot (`1440x900`): `docs/qa/KAN-574/screenshots/openapi-projects-autocomplete-1440x900.png`
- 3-dot Git Diff & Manifest: `docs/qa/KAN-574/git-diff.patch`, `docs/qa/KAN-574/changed-files-manifest.txt`
