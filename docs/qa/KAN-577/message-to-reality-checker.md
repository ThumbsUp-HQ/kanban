# KAN-577 Forensic Verification Proof Packet

## Summary of Implementation

`KAN-577` (`[KB-EDITABLE-CUSTOM-FIELDS]`) adds first-class per-issue editable structured custom fields (`text`, `url`, `number`, `select`, `multi_select`, `date`, `boolean`) alongside existing scripted/computed custom fields (`wasm` / `nsjail`), preserving strict multi-tenant PostgreSQL `FORCE ROW LEVEL SECURITY`, `PROJECT_ADMIN`/`SERVER_ADMIN` + `AAL2` definition governance, granular issue-field RBAC (`Capability.EDIT` + `GranularPermission.FIELD_MODIFY_CUSTOM_FIELDS`), archived/pending-gate issue immutability (`409`), secret push protection + read-time secret scrubbing, OpenAPI + TypeScript schema parity, and responsive Light/Dark/Mobile UI across the Admin Custom Fields Studio, Quick-Create Issue Modal, and Issue Drawer Properties Rail.

## Key Security & Architecture Invariants Verified

1. **Linear Database Migration `p6_29_editable_custom_fields` & ORM Parity (`100%` model coverage):**
   - Generated linearly after `p6_28_dedupe_list_user_workspaces` (`uv run --no-sync python -m database.migrations.cli check-migrations --static-only` -> `OK: All 91 migrations valid. Single head: p6_29_editable_custom_fields`).
   - Extended `custom_field_definitions` with `field_kind` (`'scripted' | 'editable'`), `is_required`, `show_in_create_modal`, `default_value` (`JSONB` <= 4096 bytes), `sort_order`, nullable `tier` / `script_source`, and strict `custom_field_definitions_kind_invariant` table `CHECK` constraint.
   - Created `issue_custom_field_values` (`UNIQUE (issue_id, field_id)`, `octet_length(value_json::text) <= 16384`, composite `(id, workspace_id, project_id)` foreign keys enforcing same-workspace and same-project integrity between `issue_id` and `field_id`), keeping `custom_field_values` strictly isolated for per-caller (`user_access_hash`) TTL-cached scripted outputs.
   - Enabled `ALTER TABLE issue_custom_field_values ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` with `SELECT` requiring `workspace_id = app_current_workspace_id() AND app_has_object_capability(issue_id, 1)` and `INSERT`/`UPDATE`/`DELETE` requiring `workspace_id = app_current_workspace_id() AND app_has_object_capability(issue_id, 4)`.
   - Added `IssueCustomFieldValue` to `database/models/custom_field.py` and `database/models/__init__.py` (`database/GEMINI.md` updated to 94 models and head `p6_29_editable_custom_fields`).

2. **Backend Validation, Secret Scanning, RBAC & Value Endpoints (`>=95%` coverage across all modules):**
   - Definition CRUD (`POST`/`PATCH`/`DELETE /api/v1/projects/{project_key}/custom-fields`) remains gated by `PROJECT_ADMIN`/`SERVER_ADMIN` + `AAL2`.
   - Strict per-type validators in `kanban/custom_fields/output_formats.py`:
     - `url`: `http`/`https` schemes only, max 2048 chars, valid netloc, optional `allowed_host_suffixes`, rejects `javascript:`/`data:`/`vbscript:`/`file:`/`blob:`/protocol-relative `//...` and embedded `user:pass@host` credentials.
     - `text`: max 2000 chars, `strip_invisible_and_control_chars`, optional ReDoS-safe regex `pattern`.
     - `number`: finite `int`/`float`, explicitly rejects `bool` (`isinstance(v, bool)`), `NaN`, `Infinity`, enforces `min_value`/`max_value` and `maximum_fraction_digits`.
     - `select` / `multi_select`: strict option allowlist (`<= 50` options, semantic `color_token`), deduplicates `multi_select` while preserving order and enforcing `max_selections`.
     - `date`: strict ISO-8601 `YYYY-MM-DD` calendar date with optional `min_date`/`max_date`.
     - `boolean`: strict `bool` (`true`/`false` only; rejects `0`/`1`/`"true"`).
   - UTF-16 lone surrogates (`0xD800..0xDFFF`) rejected with `422 INVALID_UTF8_SURROGATE`; `enforce_secret_push_protection` enforced on `text`/`url` writes (`422 SECRET_DETECTED_IN_PAYLOAD`); `scrub_text` applied on read.
   - Added `PUT /api/v1/issues/{issue_key}/custom-fields/{field_ref}` and `PATCH /api/v1/issues/{issue_key}/custom-fields` enforcing `Capability.EDIT`, `GranularPermission.FIELD_MODIFY_CUSTOM_FIELDS`, archived (`409 ISSUE_ARCHIVED`) and pending-gate (`409 TRANSITION_HELD`) locks, `ISSUE_FIELD_CHANGED` audit ledger events, and rejecting `scripted` fields (`422 CUSTOM_FIELD_NOT_EDITABLE`).
   - Updated `POST /api/v1/issues/{issue_key}/custom-fields/{field_id}/execute` to reject `editable` fields (`422 CUSTOM_FIELD_NOT_EXECUTABLE`) and `GET /api/v1/issues/{issue_key}/custom-fields` to return both `editable` and `scripted` fields ordered by `sort_order`.
   - Added `custom_fields` support on `IssueCreate`, `IssuePatch`, `IssueResponse` (`lod != "summary"`), and `compute_issue_etag`.
   - Synced `kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts` (`test_export_openapi.py` and `npm --prefix kanban/web run check:api` exit 0), `README.md`, and `kanban/tests/test_feature_comparison_parity.py`.

3. **Frontend Studio, Properties Rail & Quick-Create Modal (`>=95%` global & per-file coverage, zero inline styles):**
   - Preserved all `KAN-507` `FieldHelpHint` adjacent-sibling `<label>` invariants in `CustomFieldDefinitionEditor.tsx` and `KAN-579` rectangular `markdown_snippet` rendering in `CustomFieldValue.tsx` / `custom-fields.css`.
   - `CustomFieldDefinitionEditor.tsx`: added `Field Mode` selector (`Editable Value` vs `Scripted / Computed`), hiding script/Wasm/nsjail/escalation panels when `editable` and rendering type-specific metadata builders (including `Select` / `Multi-Select` options builder with semantic color tokens and live badge previews, `Required on issue creation`, `Show in Create Issue modal`, and `Sort Order`).
   - `CustomFieldsRailSection.tsx` & `PropertiesRail.tsx`: rendered editable custom fields in `.prop-row` without `🧪`/`↻` (clickable `https://` anchor + `Edit` trigger for `url`, `<select>` + colored badge for `select`, removable colored chips + `+ Add...` for `multi_select`, click-to-edit for `text`/`number`, native `<input type="date">` and `<input type="checkbox">`), enforcing strict read-only rendering with zero edit buttons/selects when `canEdit={false}` (`VIEWER`, missing `field:modify_custom_fields`, archived, or pending gate).
   - `QuickCreateIssueModal.tsx` & `draftsStore.ts`: rendered required editable fields below State/Priority and optional editable fields inside `Advanced Properties`, passing `custom_fields` on issue creation and preserving partial custom field values in work-in-progress drafts.
   - `kanban/web/src/styles/tokens.css` untouched, zero JSX `style={{...}}`, 100% canonical theme tokens (`cssTokensAudit.test.ts` 7/7 passed).

## Zero-Mock Live ASGI + PostgreSQL Playwright Screenshots (`docs/qa/KAN-577/screenshots/`)

Captured against a live Uvicorn `create_app()` + `RLSSessionFactory` (`kanban_app` with `FORCE RLS`) + `OutboxRelay` + built SPA bundle (`kanban/web/dist`):
- `01-admin-editable-custom-field-editor-light.png` (`1440x900` Light: `Editable Value` active, `Criticality` `Select` options builder with live colored badges)
- `02-admin-editable-custom-field-editor-dark.png` (`1440x900` Dark)
- `03-admin-editable-custom-field-editor-mobile.png` (`390x844` Mobile)
- `04-quick-create-modal-custom-fields-light.png` (`1440x900` Light: required `Website URL *` & `Criticality *` + expanded `Advanced Properties` with optional `IP Address`, `Affected Systems`, `Impact Score`, `Target Go Live`, `Customer Facing`)
- `05-quick-create-modal-custom-fields-dark.png` (`1440x900` Dark)
- `06-quick-create-modal-custom-fields-mobile.png` (`390x844` Mobile)
- `07-issue-drawer-rail-editable-light.png` (`1440x900` Light: Issue `SEC-1` Properties Rail with clickable `https://docs.thumbsup.dev/runbooks/auth` link, `Criticality` select + `Critical` badge, monospace `IP Address` `10.42.0.19`, `Affected Systems` chips, `96 pts`, `12/15/2026`, `Customer Facing` checkbox)
- `08-issue-drawer-rail-editable-dark.png` (`1440x900` Dark)
- `09-issue-drawer-rail-editable-mobile.png` (`390x844` Mobile)
- `10-issue-drawer-rail-readonly-viewer-light.png` (`1440x900` Light logged in as `VIEWER` `@secviewer`: clickable URL link, colored badges, monospace IP address, and verified 0 edit buttons/selects)
