# Message to Reality-Checker: KAN-843

## Scope Classification
- **Ticket:** KAN-843 (`[KB-MCP-SEARCH-SCOPE] Add Multi-Project projects_matched & scope_hint Unscoped Search Guard and Benchmark Fixture Exclusion in search_tickets`).
- **Scope:** Full-stack (Alembic migration `p6_67_project_benchmark_fixture_flag`, SQLAlchemy model, REST schemas/services/routes, MCP `search_tickets` and `architect_project` via `blueprint_service`, and `ProjectSettingsPage` General tab UI + CSS).

## Definition of Done to Forensic Proof Mapping

1. **Database Migration, Model, REST Project Schemas & `architect_project` Blueprint Support**
   - Linear migration `database/migrations/versions/p6_67_project_benchmark_fixture_flag.py` (`down_revision = "p6_66_ephemeral_mcp_token_ttl_3600s"`) adds `is_benchmark_fixture BOOLEAN NOT NULL DEFAULT false` on `public.projects` (`up.sql` / `down.sql`, zero `BEGIN`/`COMMIT`). Verified by `uv run kanban-ctl db check-migrations --static-only` and `database/tests/migrations/test_p6_67_project_benchmark_fixture_flag_migration.py`.
   - `Project` in `database/models/projects.py` exposes `is_benchmark_fixture` (`database/tests/test_p1_17_models.py` verifies ORM parity and round-trip).
   - `ProjectCreate`, `ProjectPatch`, `ProjectResponse`, `ProjectAutocompleteItem` (`kanban/api/v1/schemas/projects.py`), `kanban/services/projects.py`, and `ProjectBlueprint` (`kanban/projects/blueprint_service.py` used by `/mcp/admin` `architect_project`) expose `is_benchmark_fixture: bool = False` without any hardcoded project slugs.

2. **3-Layer Anti-Enumeration, Cursor HMAC Binding, Default Fixture Exclusion & Single-Line Flow YAML**
   - `IssueSearchRequest` (`kanban/api/v1/schemas/search.py`) and `SEARCH_TICKETS_SCHEMA` (`mcp/surfaces/agent/search_tickets.py`) add terse `include_fixtures: bool = False` while keeping `/mcp/agent` schema budget strictly `<= 2,450` tokens (`mcp/tests/test_schema_budget.py`).
   - `_compute_query_hash()` (`kanban/services/search.py`) binds `|fix={int(bool(include_fixtures))}` across all cursor paths (`encode_search_cursor` and `_encode_board_scan_cursor`), rejecting cross-flag cursor reuse with `422 INVALID_CURSOR`.
   - 3-layer anti-enumeration (`FORCE ROW LEVEL SECURITY` via `kanban_app`, `effective_resource_access` `BIT_OR` explicit-`DENY` on both `Issue.id` and `Project.id`, and `caller.credential_boundary` / `ephemeral_project_id` / `X-KB-Scope-Project` / `ctx.connection_scope`) enforced on lexical and hybrid search, `projects_matched`, and `scope_hint`.
   - Default fixture exclusion omits `Project.is_benchmark_fixture.is_(True)` when `request.project is None`, `not request.include_fixtures`, and `not _ISSUE_KEY_RE.match(clean_query)`.
   - When `project` is passed or pinned by `connection_scope`, `projects_matched` and `scope_hint` are omitted (`0` extra tokens). When omitted and caller has `>1` accessible project or `>=1` accessible fixture excluded, `projects_matched` caps to top 3 keys + `_other` (`<= 4` keys for single-line `InlineSafeDumper` flow rendering) and single-line ASCII `scope_hint` is placed immediately above `items`. Verified in `docs/qa/KAN-843/sample-search-output.yaml`.

3. **Accessible Project Settings Toggle & Multi-Viewport Visual Proofs**
   - `kanban/web/src/features/settings/ProjectSettingsPage.tsx` and `ProjectSettingsPage.css` add the accessible checkbox row on the `General` tab (`id="project-benchmark-fixture"`, `data-testid="project-benchmark-fixture-checkbox"`, `<label htmlFor>`, `aria-describedby="project-benchmark-fixture-desc"`, `>=44x44px` coarse-pointer hit target, visible `:focus-visible` ring, zero inline `[style]`, zero em/en-dashes).
   - Playwright multi-viewport screenshots verified in `docs/qa/KAN-843/screenshots/`:
     - `project-settings-fixture-1440x900-light.png`
     - `project-settings-fixture-1440x900-dark.png`
     - `project-settings-fixture-1024x768.png`
     - `project-settings-fixture-390x844.png`

4. **Verification Evidence**
   - `docs/qa/KAN-843/unit-test-results.txt`: 82/82 backend + MCP pytest tests (`-W error`, 94% aggregate coverage on targeted modules), 58/58 Vitest `ProjectSettingsPage` tests, and 1/1 Playwright E2E test.
   - `docs/qa/KAN-843/build-check.txt`: static migration check, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `pnpm typecheck`, `pnpm lint`, and `pnpm build`.
   - `docs/qa/KAN-843/git-diff.patch` and `docs/qa/KAN-843/changed-files-manifest.txt`: complete diff and SHA-256 checksums for all touched files.
