# API & Backend Architecture Specialist Gate Review - KAN-843

- **Ticket:** KAN-843 (`[KB-MCP-SEARCH-SCOPE] Add Multi-Project projects_matched & scope_hint Unscoped Search Guard and Benchmark Fixture Exclusion in search_tickets`)
- **Reviewed Commit:** `1f83397245024c247251ba26a33b69b73d4f9014`
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-843-7c39dc95`
- **Reviewer:** `backend-architect` (Native Read-Only Subagent)

---

## 1. Scope & Architectural Contract Audit

### 1.1 Linear Single-Head Migration (`p6_67_project_benchmark_fixture_flag`) & ORM Parity
- **Alembic Revision & SQL Pairs (`database/migrations/versions/p6_67_project_benchmark_fixture_flag.py:15-28`, `database/migrations/sql/p6_67_project_benchmark_fixture_flag.{up,down}.sql`):**
  - `revision = "p6_67_project_benchmark_fixture_flag"` chains linearly onto `down_revision = "p6_66_ephemeral_mcp_token_ttl_3600s"`.
  - `.up.sql` executes `ALTER TABLE public.projects ADD COLUMN IF NOT EXISTS is_benchmark_fixture BOOLEAN NOT NULL DEFAULT false;` (fast Postgres metadata-only default addition with zero table rewrite and zero `BEGIN`/`COMMIT`/`ROLLBACK` statements).
  - `.down.sql` executes `ALTER TABLE public.projects DROP COLUMN IF EXISTS is_benchmark_fixture;`.
  - Static migration validation (`build-check.txt`) confirms all 134 migrations are valid with single head `p6_67_project_benchmark_fixture_flag`, and `database/tests/migrations/test_p6_67_project_benchmark_fixture_flag_migration.py` verifies live upgrade -> `NOT NULL DEFAULT false` assertion -> downgrade -> re-upgrade lifecycle.
- **SQLAlchemy Model & API/Blueprint Parity (`database/models/projects.py:111-113`, `kanban/api/v1/schemas/projects.py:54-59,104-106,169-172,293-296`, `kanban/services/projects.py:260,361,489,561,656-666`, `kanban/projects/blueprint_service.py:153,283-285,336-340,616,650,1005`):**
  - `Project.is_benchmark_fixture` is mapped as `Boolean, nullable=False, server_default=text("false")`, matching DDL column parity (`test_p1_17_models.py`).
  - Exposed cleanly across `ProjectCreate`, `ProjectPatch` (with audit `changes["is_benchmark_fixture"]` tracking in `update_project`), `ProjectResponse`, `ProjectAutocompleteItem`, OpenAPI/TypeScript schemas (`openapi.json`, `schema.gen.ts`), and `ProjectBlueprint` (`compute_plan`, `apply_blueprint`, `get_blueprint` backing `/mcp/admin` `architect_project`).
  - Zero hardcoded project identifiers (e.g., `"GATELAB"`, `"TEST"`) exist anywhere in SQL, service logic, or MCP handlers.

### 1.2 3-Layer Anti-Enumeration Across `items`, `total`, `projects_matched`, and `scope_hint`
- **Defense-in-Depth Enforcement (`kanban/services/search.py:1209-1455,1520-1635`):**
  1. **Layer 1 (`FORCE ROW LEVEL SECURITY`):** All queries execute on the caller's RLS-bound `AsyncSession` (`get_rls_session` as `kanban_app`).
  2. **Layer 2 (`EffectiveResourceAccess` `BIT_OR` Explicit-`DENY`):** `_caller_era_predicates()` enforces `COALESCE(BIT_OR(allow_mask), 0) & 1 == 1` and `COALESCE(BIT_OR(deny_mask), 0) & 1 == 0` over `app_effective_principal_set_for(...)` for both `caller.principal_id` and `caller.agent_principal_id` (when OBO agent principal is active) on **both** `Issue.id` and `Project.id`, as well as inside `_list_accessible_projects_for_caller()` and `_resolve_issue_search_scope()`.
  3. **Layer 3 (`CredentialBoundary`, `ephemeral_project_id`, `scoped_project_id`, `X-KB-Scope-Project`, and `ctx.connection_scope`):**
     - `_caller_has_view_scope()` and `_caller_allows_workspace()` enforce `Capability.VIEW` and workspace allowlists before any SQL query executes.
     - `_extract_boundary_project_constraints()` and `_is_project_allowed_by_caller()` intersect `ephemeral_project_id`, `scoped_project_id`, `project_allowlist` / `allowed_project_ids`, and `project_key_allowlist` / `allowed_project_keys`, failing closed (`deny_all = True`) when a `project`-tier boundary has empty allowlists or disjoint constraints.
     - `kanban/api/v1/search.py:77-83` promotes `X-KB-Scope-Project` into `effective_body.project` when `body.project` is omitted, and `mcp/surfaces/agent/search_tickets.py:351-372` promotes pinned `ctx.connection_scope` project keys/IDs into `effective_project` (`project_scoped = True`).
- **Zero Cross-Scope Metadata Leakage:**
  - Both lexical (`proj_count_stmt` over `issue_query`) and hybrid (`filtered_cands` filtered via `filter_stmt` with `*extra_predicates`) compute `projects_matched` and `total_count` strictly after all 3 authorization layers and fixture exclusion predicates.
  - `_list_accessible_projects_for_caller()` applies the same 3-layer filter, so a caller confined to a single project via `CredentialBoundary` or `ephemeral_project_id` evaluates `len(accessible_projects) == 1` and omits `projects_matched` and `scope_hint` (`None`), while `_build_scope_hint()` emits only numeric counts of accessible projects/fixtures and never names unauthorized project slugs.

### 1.3 Default Fixture Exclusion & Escape Hatches
- **Exclusion Rule (`kanban/services/search.py:1536-1540`):**
  - `exclude_fixtures = request.project is None and not request.include_fixtures and key_match_tuple is None` appends `Project.is_benchmark_fixture.is_(False)` to `extra_predicates` (enforced across both lexical and hybrid search paths).
  - Escape hatches verified:
    1. Explicit `project` (or `X-KB-Scope-Project` / pinned `connection_scope`) queries fixture projects directly without requiring `include_fixtures=True`.
    2. `include_fixtures=True` includes accessible fixture projects in `items`, `total`, and `projects_matched`.
    3. Exact issue key queries matching `_ISSUE_KEY_RE` (e.g., `query="FXL-1"`) bypass fixture exclusion and resolve with exact-key score `100.0`.

### 1.4 HMAC Cursor Binding Across Relevance & Board-Triage Modes
- **Tamper-Resistant Query Hash (`kanban/services/search.py:180-190,1502-1516`):**
  - `_compute_query_hash()` binds `|fix={int(bool(include_fixtures))}` into the SHA-256 query hash `q_hash`.
  - `q_hash` is verified by both `decode_search_cursor()` (lexical and hybrid relevance cursors) and `_decode_board_scan_cursor()` (empty-query board-triage cursors). Replaying a cursor minted under `include_fixtures=False` with `include_fixtures=True` (or vice versa) deterministically fails closed with `422 INVALID_CURSOR` (`VALIDATION_FAILED` at the MCP surface).

### 1.5 MCP Schema Budget, Compact Flow YAML & Layering Invariants
- **Token Budget (`mcp/surfaces/agent/search_tickets.py:51`, `mcp/tests/test_schema_budget.py`):**
  - `"include_fixtures": {"type": "boolean"}` adds minimal schema bytes with zero verbose property descriptions, keeping `/mcp/agent` `tools/list` well under the `<= 2,450` token ceiling.
- **Zero Scoped Overhead & Single-Line Flow Dict (`kanban/services/search.py:1338-1347`, `mcp/surfaces/agent/search_tickets.py:274-289,337-344`):**
  - When `project` is passed or pinned by `connection_scope`, `_attach_scope_metadata()` omits both `projects_matched` and `scope_hint` (`0` extra tokens).
  - When unscoped across multiple accessible projects (or with `>= 1` accessible fixture excluded), `_format_projects_matched()` sorts by `(-count, identifier)` and caps to `<= 4` keys (`top 3 + {"_other": remaining}`), matching `InlineSafeDumper._MAX_FLOW_DICT_LEN = 4` so `projects_matched: {KAN: 20, PUB: 10, P3: 2, _other: 4}` renders on a single line immediately above single-line ASCII `scope_hint` and `items` (verified in `docs/qa/KAN-843/sample-search-output.yaml`).
- **Import Layering & Sacred Persona Invariant:**
  - `uv run lint-imports` passed (`Contracts: 2 kept, 0 broken`: `agent -> mcp -> kanban -> database` and `mcp forbidden from importing database`).
  - Zero edits to `Reality Checker` system prompt or agent definition files.

---

## 2. Test & Verification Evidence Audit

- `docs/qa/KAN-843/unit-test-results.txt`:
  - **82 passed** across migration lifecycle, ORM parity, `/api/v1/search/issues` (5 active projects + fixture + unauthorized project, 3-layer ERA explicit-`DENY` + `CredentialBoundary` + `ephemeral_project_id` + `X-KB-Scope-Project` + hybrid mode + relevance/board-scan cursor tampering), `/mcp/agent` `search_tickets`, `/mcp/admin` `architect_project`, and `/mcp/agent` schema token budget (`<= 2,450`), plus **58 passed** Vitest `ProjectSettingsPage` tests and **1 passed** multi-viewport Playwright E2E spec.
- `docs/qa/KAN-843/build-check.txt`:
  - Static migration single-head check, `ruff check`, `ruff format --check`, `mypy` (1,883 source files), `lint-imports` (2/2 contracts kept), `tsc -b --noEmit`, `eslint --max-warnings 0`, `vite build`, and `check_no_dashes` all passed cleanly.

Verdict: APPROVED
