# API & Security Specialist Review - KAN-577

- **Ticket:** `KAN-577` (`[KB-EDITABLE-CUSTOM-FIELDS] Add Per-Issue Editable Structured Custom Fields (Text, URL, Number, Select, Multi-Select, Date, Boolean) with DB Migration, RLS, RBAC & Issue Drawer/Modal UI`)
- **Reviewer:** `api-spec-2` (API & Security Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan577-9cd1cae6`
- **Branch:** `feat/KAN-577-editable-custom-fields`
- **Commit SHA:** `d7332cf92b589c022fd24c4b275e00d7256aa02a`
- **Verdict:** **APPROVED**

## Scope Audited

1. **Linear Database Migration `p6_29_editable_custom_fields`, ORM Parity & `FORCE RLS` (`database/migrations/`, `database/models/custom_field.py`):**
   - Verified linear single-head migration `p6_29_editable_custom_fields` (`Revises: p6_28_dedupe_list_user_workspaces`, `OK: All 91 migrations valid`) with clean reversible `.down.sql`.
   - Extended `custom_field_definitions` with `field_kind` (`'scripted'` | `'editable'`), `is_required`, `show_in_create_modal`, `default_value` (`<= 16384` bytes), `sort_order`, nullable `tier`/`script_source`, and `custom_field_definitions_kind_invariant_check` (`scripted` requires `tier IN ('wasm', 'nsjail') AND script_source IS NOT NULL`; `editable` requires `tier IS NULL AND script_source IS NULL AND wasm_module_sha256 IS NULL AND output_format IN ('text', 'url', 'number', 'select', 'multi_select', 'date', 'boolean')`).
   - Created `issue_custom_field_values` (leaving `custom_field_values` strictly for per-caller TTL-cached scripted outputs) with `UNIQUE (issue_id, field_id)`, `octet_length(value_json::text) <= 16384`, composite scope-safe FKs `fk_icfv_issue_scope` `(issue_id, workspace_id, project_id)` and `fk_icfv_field_scope` `(field_id, workspace_id, project_id)`, and `BEFORE INSERT OR UPDATE` trigger `issue_custom_field_values_validate_biu` enforcing immutable scope keys and `field_kind = 'editable'`.
   - Enabled `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` on `issue_custom_field_values` (`SELECT` requires `workspace_id = app_current_workspace_id() AND app_has_object_capability(issue_id, 1)`; `INSERT`/`UPDATE`/`DELETE` require `workspace_id = app_current_workspace_id() AND app_has_object_capability(issue_id, 4)`).
   - Verified full ORM parity (`IssueCustomFieldValue` and `CustomFieldDefinition`, `100%` coverage) across `test_p1_17_models.py`, `test_p1_14_rls_catalog.py`, and `test_p6_29_editable_custom_fields_migration.py`.

2. **Strict Per-Type Validation, Unicode Guard, Secret Push Protection & Read Scrubbing (`kanban/custom_fields/output_formats.py`, `values_service.py`, `service.py`):**
   - Definition CRUD preserves `PROJECT_ADMIN`/`SERVER_ADMIN` + `AAL2` enforcement.
   - Verified strict per-type validators: `url` (`http`/`https` only, rejects `javascript:`/`data:`/`vbscript:`/`//...`/whitespace and embedded credentials `username`/`password`/`@` in `netloc`, `<= 2048` chars, optional `allowed_host_suffixes`), `text` (`<= 2000` chars, `strip_invisible_and_control_chars`, ReDoS `_NESTED_QUANTIFIER_RE` guard on `pattern`), `number` (rejects `bool`, `NaN`, and `Infinity`, enforces `min_value`/`max_value`), `select` & `multi_select` (whitelist against configured options, deduplicates, cap `<= 50`, CSS/markup injection guard `_BADGE_DISALLOWED_CSS`), `date` (`^\d{4}-\d{2}-\d{2}$` + `date.fromisoformat`, `min_date`/`max_date`), and `boolean` (strict `bool`).
   - Enforces recursive UTF-16 lone surrogate rejection (`422 INVALID_UTF8_SURROGATE`), `enforce_secret_push_protection` on `text`/`url` writes and `default_value`, and `scrub_editable_field_value` (`scrub_text`) on outbound reads.

3. **REST Value Endpoints, RBAC, Concurrency & Issue Integration (`kanban/api/v1/custom_field_execution.py`, `kanban/services/issues.py`):**
   - `PUT /api/v1/issues/{issue_key}/custom-fields/{field_ref}` and `PATCH /api/v1/issues/{issue_key}/custom-fields` are wrapped in `timing_floor(floor_ms=25.0)` and enforce lease/fencing checks, `409 ISSUE_ARCHIVED`, `409 TRANSITION_HELD`, `Capability.EDIT`, `GranularPermission.FIELD_MODIFY_CUSTOM_FIELDS`, `422 CUSTOM_FIELD_NOT_EDITABLE` on scripted fields, `ObjectRecord.updated_at` updates, and `ISSUE_FIELD_CHANGED` activity ledger records.
   - `POST /api/v1/issues/{issue_key}/custom-fields/{field_id}/execute` rejects editable fields with `422 CUSTOM_FIELD_NOT_EXECUTABLE`.
   - `GET /api/v1/issues/{issue_key}/custom-fields` returns both `editable` and `scripted` items (with `field_kind`), and `IssueCreate`, `IssuePatch` (with ETag concurrency verification), and `IssueResponse` (`lod != "summary"`) integrate `custom_fields` cleanly.
   - Synchronized `kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`, `README.md`, `database/GEMINI.md`, and `kanban/tests/test_feature_comparison_parity.py` (`npm run check:api` exit `0`).

## Verification Results

- **Backend & DB Pytest + Coverage:** `91 passed` in custom fields / RBAC / ETag suite (`kanban/api/v1/custom_field_execution.py`: `98%`, `kanban/api/v1/custom_fields.py`: `100%`, `kanban/api/v1/schemas/custom_fields.py`: `96%`, `kanban/custom_fields/output_formats.py`: `97%`, `kanban/custom_fields/service.py`: `95%`, `kanban/custom_fields/values_service.py`: `96%`, `kanban/custom_fields/executor.py`: `95%`, combined `96%`) + `17 passed` in DB RLS catalog, ORM model parity (`database/models/custom_field.py`: `100%`), migration lifecycle, and feature parity tests.
- **Static & Architecture Gates:** `check-migrations --static-only` (`OK: All 91 migrations valid`), `uv run lint-imports` (`Contracts: 2 kept, 0 broken`), `uv run ruff check .` (`All checks passed!`), `uv run ruff format --check .` (`3313 files already formatted`), `uv run mypy` (`Success: no issues found in 1510 source files`), and `python3 scripts/check_no_dashes.py --all` (`0`).
