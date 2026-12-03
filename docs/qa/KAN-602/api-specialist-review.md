# API, Database Migration, RLS & MCP Specialist Forensic Audit: `KAN-602` (`[KB-CONFIGURABLE-FEATURE-TOGGLES] Workspace & Project Enable/Disable Toggles for Optional Views & Tools (Issues Core Always Enabled)`)

- **Ticket:** `KAN-602`
- **Audited Commit (`main`):** `271bb65bc2bc232158e53e8711260bd3816dd230`
- **Reviewer:** `backend-architect` (Read-Only Specialist Subagent)
- **Scope:** Linear Alembic/SQL migration #97 (`p6_34_configurable_feature_toggles`), SQLAlchemy 2.0 ORM parity, `FORCE ROW LEVEL SECURITY` & `SECURITY DEFINER` feature functions, destructive lifecycle / trash purge GUC compatibility, Pydantic v2 schemas & OpenAPI contracts, zero-N+1 workspace/project feature inheritance, non-destructive `FEATURE_DISABLED` / `MODULES_DISABLED` endpoint guards, anti-enumeration ordering, MCP Admin/LOD surfaces, and `>=95%` per-file coverage verification.

---

## 1. Database Migration #97, ORM Parity & `FORCE RLS` Audit

1. **Linear Single-Head Chain & Reversible DDL (`database/migrations/versions/p6_34_configurable_feature_toggles.py`, `database/migrations/sql/p6_34_configurable_feature_toggles.up.sql`, `database/migrations/sql/p6_34_configurable_feature_toggles.down.sql`):**
   - Revises `p6_33_webauthn_discoverable_login` cleanly as migration #97 (`kanban-ctl db check-migrations --static-only`: `97` valid linear migrations).
   - `workspace_settings.features_json` (`JSONB NOT NULL`) initializes all 13 toggleable feature keys to `true` (`drafts`, `workspace_stickies`, `workspace_wiki`, `board`, `table`, `calendar`, `timeline`, `cycles`, `modules`, `project_stickies`, `project_docs`, `analytics`, `saved_views`) and enforces `chk_workspace_settings_features_json` (`jsonb_typeof(features_json) = 'object' AND (features_json ->> 'issues') IS DISTINCT FROM 'false'`).
   - `projects.feature_overrides_json` (`JSONB NOT NULL DEFAULT '{}'::jsonb`) enforces `chk_projects_feature_overrides_json` (`jsonb_typeof(feature_overrides_json) = 'object' AND NOT (feature_overrides_json ? 'issues')`) and backfills existing `projects.modules_enabled = FALSE` rows into `{"modules": false}`.
   - ORM column definitions, `server_default`s, and `CheckConstraint`s in `database/models/workspace_settings.py` and `database/models/projects.py` match PostgreSQL DDL column-for-column (`test_orm_schema_parity` and `test_codebase_metrics_parity` passing with `97` models and `97` migrations).

2. **`SECURITY DEFINER` Hardening, Dual-Write Sync & `FORCE RLS` Parity (`database/migrations/sql/p6_34_configurable_feature_toggles.up.sql`):**
   - `app_workspace_feature_enabled(UUID, TEXT)`, `app_project_feature_enabled(UUID, TEXT)`, `app_project_modules_enabled(UUID)`, and `app_issue_modules_enabled(UUID)` pin `SET search_path = pg_catalog, public`, hardcode `WHEN p_feature = 'issues' THEN TRUE`, `REVOKE ALL FROM PUBLIC`, and grant `EXECUTE` strictly to `kanban_app`, `app_rls_reader`, and `kanban_migrator`.
   - Bidirectional synchronization triggers (`projects_sync_modules_feature_biu_trg` and `workspace_settings_sync_modules_au_trg`) strip JSON `null`s (`jsonb_strip_nulls`), keep `projects.modules_enabled` synchronized with `COALESCE((feature_overrides_json ->> 'modules')::boolean, v_ws_modules)`, and prevent mutual trigger recursion via transaction-local `app.syncing_ws_features`.
   - `modules` and `issue_modules` `FORCE ROW LEVEL SECURITY` policies (`SELECT`, `INSERT`, `UPDATE`, `DELETE`) enforce `app_project_modules_enabled(project_id)` and `app_issue_modules_enabled(issue_id)`, hiding disabled module rows without deleting underlying records, while honoring `current_setting('kanban.allow_project_delete', true) = 'on'` so administrative blast-radius calculation (`compute_object_blast_radius`), two-stage deletion (`request_delete`, `execute_delete` in `kanban/services/destructive_lifecycle.py`), and retention cleanup (`_process_trash_purge_batch` in `kanban/jobs/trash_purge.py`) never leave orphaned join rows or hit FK restrictions when `modules` is disabled.
   - `kb_auth_list_user_workspaces(UUID)` projects `COALESCE(ws.features_json, v_default_features)` via a single `LEFT JOIN workspace_settings` under narrow `kb_auth_owner_select_workspace_settings`, eliminating N+1 queries on `GET /api/v1/workspaces`.
   - Verified end-to-end under `SET LOCAL SESSION AUTHORIZATION kanban_app` (including downgrade and re-upgrade) in `database/tests/migrations/test_p6_34_configurable_feature_toggles_migration.py`.

---

## 2. REST API Contracts, Authorization, Anti-Enumeration & Non-Destructive Guards

1. **Core `issues: true` Invariant & Tri-State Inheritance (`kanban/api/v1/schemas/features.py`, `kanban/services/features.py`):**
   - `WorkspaceFeatures` and `ProjectEffectiveFeatures` pin `issues: Literal[True] = True` (`const: true` in `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts`) with `ConfigDict(extra="forbid")`.
   - `WorkspaceFeaturesPatch` and `ProjectFeatureOverridesPatch` reject `issues=False` with `422` via `@field_validator("issues")`, while accepting `issues=True` or `None` as a safe no-op.
   - `apply_project_overrides_patch` implements clean 3-state semantics (`True` = force enable, `False` = force disable, `None` = pop key to inherit workspace default), and `compute_effective_project_features` evaluates `override[k] if k in overrides else workspace_features[k]`.

2. **Workspace & Project Endpoints (Zero N+1 & Intact Admin `AAL2`):**
   - `GET /api/v1/admin/workspace-settings` and `PATCH /api/v1/admin/workspace-settings` (`kanban/api/v1/admin/workspace_settings.py`) preserve router-level `Depends(require_admin_aal2)` and `Depends(require_workspace_or_server_admin)`, returning `features` and recording `WORKSPACE_SETTINGS_CHANGED` diffs in `activity_records`.
   - `GET /api/v1/workspaces` (`kanban/api/v1/workspaces.py`) returns `features: WorkspaceFeatures` for each accessible workspace in a single SQL call, and `GET/PATCH /api/v1/workspaces/{workspace_ref}/settings` supports `current`, enforces `SERVER_ADMIN` / `WORKSPACE_ADMIN` (`403 INSUFFICIENT_CAPABILITY` for regular members), and logs `WORKSPACE_SETTINGS_CHANGED` activity on feature updates.
   - `ProjectResponse` (`serialize_project`, `list_projects`) and `ProjectAutocompleteItem` (`autocomplete_projects`) in `kanban/services/projects.py` and `kanban/api/v1/schemas/projects.py` expose `feature_overrides` and `effective_features` while fetching `ws_features` once per request (zero N+1 queries).
   - Declarative project blueprints (`plan`, `apply`, `get`) in `kanban/projects/blueprint_service.py` support `feature_overrides` with deterministic SHA-256 plan hashing (`plan_sha256`).

3. **Non-Destructive `FEATURE_DISABLED` Guards & Zero Cross-Tenant Enumeration:**
   - Every disabled-feature check executes strictly AFTER object/project lookup and `require_capability` / `FORCE RLS` visibility checks, ensuring unauthorized or cross-tenant callers receive standard `404 NOT_FOUND` without leaking feature toggle configuration:
     - **Ad-Hoc Views & Saved Views (`kanban/services/views.py`):** `POST /projects/{ref}/issues:query` always allows `layout="list"` (`issues` core) and gates `board`, `table`, `calendar`, and `timeline` via `require_project_feature`; `list_project_views`, `create_view`, and `get_view_or_404` gate `saved_views` (`404 FEATURE_DISABLED`).
     - **Cycles & Burndown (`kanban/services/cycles.py`, `kanban/services/burndown.py`):** All cycle CRUD, start/complete/rollover, issue-cycle assignment, and `/api/v1/cycles/{id}/burndown` check `Capability` first, then `_ensure_cycles_enabled` (`404 FEATURE_DISABLED`).
     - **Modules (`kanban/services/modules.py`):** Resolves `ObjectRecord.project_id`, verifies `Project` visibility and `Capability.VIEW` first, and raises `404 MODULES_DISABLED` when `effective.modules` is `False`.
     - **Flow Analytics (`kanban/api/v1/flow_metrics.py`):** Inside `timing_floor(floor_ms=25.0)`, runs `get_project_or_404` + `Capability.VIEW` before `require_project_feature(..., "analytics")`.
     - **Stickies & AI Promotion (`kanban/services/stickies.py`, `kanban/api/v1/sticky_promo_ai.py`):** Enforces `workspace_stickies` vs `project_stickies` across CRUD/snooze/unarchive, filters disabled-project stickies out of `GET /api/v1/stickies` via `func.app_project_feature_enabled(Sticky.project_id, "project_stickies").is_(True)`, and checks target `workspace_wiki` / `project_docs` (`check_doc_target=True`) before sticky promotion or AI preview.
     - **Docs, Wiki & Pages (`kanban/services/docs.py`):** Enforces `workspace_wiki` (`project_id IS NULL`) and `project_docs` (`project_id IS NOT NULL`) across doc/page/tree/version endpoints and prevents root-doc auto-creation when `project_docs` is disabled.
     - **Entity Resolver (`kanban/resolve/service.py`):** Raises `422 FEATURE_DISABLED` (for `cycle`) and `422 MODULES_DISABLED` (for `module`) with structured `FieldError` after project context resolution.

---

## 3. MCP Surface Alignment

- **Structured Error Code & Progressive Disclosure (`mcp/errors.py`, `mcp/internal_client.py`, `mcp/surfaces/admin/manage_cycles_and_modules.py`):** Maps `FEATURE_DISABLED` / `feature-disabled` to `McpErrorCode.FEATURE_DISABLED` with actionable `fix_hint` and `cli_example` pointing agents to `configure_workspace` and `architect_project`.
- **Admin Configuration & LOD Projection (`mcp/surfaces/admin/configure_workspace.py`, `mcp/lod.py`):** `configure_workspace` validates `settings.features` against the 14-key allowlist (rejecting `issues: false`, unknown keys, and non-booleans with `VALIDATION_FAILED`) and includes `features` in both `summary` and `full` YAML tiers; `project_project` projects `feature_overrides` and `effective_features` at `standard` and `full` LOD tiers.

---

## 4. Test Execution, Coverage & Static Gate Verification

- **QA Proof Artifacts (`docs/qa/KAN-602/unit-test-results.txt`, `docs/qa/KAN-602/build-check.txt`):**
  - Migration, ORM parity & CI workflow shard gate: `38 passed` (including `100%` `**/test_*.py` shard coverage for `kanban/tests/api/test_feature_toggles_kan602.py`).
  - Feature comparison & codebase metrics parity: `8 passed` (`309` paths, `414` operations, `415` schemas, `97` models, `97` migrations).
  - API, RLS, Blueprint & MCP Admin suite: `63 passed` (`test_feature_toggles_kan602.py`, `test_workspace_settings.py`, `test_projects.py`, `test_configure_workspace.py`).
  - Per-file backend coverage: **all 25 touched Python files achieved `>= 95%` coverage** (`95%` to `100%`, `96%` aggregate across `5,684` statements and `2,090` branches).
  - Static & build checks: `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `license_gate`, `check-migrations --static-only`, `pnpm check:api`, `tsc -b --noEmit`, `eslint --max-warnings 0`, `vite build`, and `check_no_dashes` all exited `0`. Zero new external dependencies introduced.

Verdict: APPROVED
