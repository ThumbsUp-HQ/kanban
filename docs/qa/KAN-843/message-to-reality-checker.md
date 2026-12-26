# Message to Reality-Checker: KAN-843

## Scope Classification
- **Ticket:** KAN-843 (`[KB-MCP-SEARCH-SCOPE] Add Multi-Project projects_matched & scope_hint Unscoped Search Guard and Benchmark Fixture Exclusion in search_tickets`).
- **Scope:** Full-stack (Alembic migration `p6_67_project_benchmark_fixture_flag`, SQLAlchemy model, REST schemas/services/routes, MCP `search_tickets` and `architect_project` via `blueprint_service`, and `ProjectSettingsPage` General tab UI + CSS).

## Turn-1 Primary Source Files

| File | Scope / Line Ranges | Purpose |
| :--- | :--- | :--- |
| `database/models/projects.py` | `L108-L120` | Expose `is_benchmark_fixture` boolean column on `Project` ORM model. |
| `kanban/services/search.py` | `L1355-L1385`, `L1557-L1581` | `_format_projects_matched`, `_build_scope_hint`, and default benchmark fixture exclusion when `project` is omitted. |
| `mcp/surfaces/agent/search_tickets.py` | `L234-L250`, `L360-L389` | `_attach_scope_metadata` and `_build_search_payload` (`projects_matched`, `scope_hint`, `include_fixtures`). |
| `docs/qa/KAN-843/sample-search-output.yaml` | `L1-L27` | Verified single-line `projects_matched` flow YAML and `scope_hint` output sample. |
| `docs/qa/KAN-843/unit-test-results.txt` | `L1-L80` | 82/82 backend + MCP pytest tests (`-W error`), 58/58 Vitest `ProjectSettingsPage` tests, and 1/1 Playwright E2E test. |
| `docs/qa/KAN-843/build-check.txt` | `L1-L68` | Static migration check, `ruff`, `mypy`, `lint-imports`, `pnpm typecheck`, `pnpm lint`, and `pnpm build`. |

Inspect Rows 1-3 (non-QA source slices) first for direct source verification against the shipped codebase.

### Secondary Modified Files

| File | Scope / Line Ranges | Purpose |
| :--- | :--- | :--- |
| `database/migrations/versions/p6_67_project_benchmark_fixture_flag.py` | `L1-L28` | Alembic migration chained onto `p6_66_ephemeral_mcp_token_ttl_3600s`. |
| `database/migrations/sql/p6_67_project_benchmark_fixture_flag.up.sql` | `L1-L5` | Add `is_benchmark_fixture BOOLEAN NOT NULL DEFAULT false` to `public.projects`. |
| `database/migrations/sql/p6_67_project_benchmark_fixture_flag.down.sql` | `L1-L5` | Drop `is_benchmark_fixture` column on downgrade. |
| `kanban/api/v1/schemas/projects.py` | `L48-L115`, `L162-L180`, `L285-L305` | Expose `is_benchmark_fixture` on project create/patch/response/autocomplete schemas. |
| `kanban/api/v1/schemas/search.py` | `L75-L110` | Add `include_fixtures`, `projects_matched`, and `scope_hint` fields. |
| `kanban/api/v1/search.py` | `L1-L95` | Wire `X-KB-Scope-Project` header handling into search service. |
| `kanban/projects/blueprint_service.py` | `L145-L165`, `L610-L660` | Support `is_benchmark_fixture` in `ProjectBlueprint` for `architect_project`. |
| `kanban/services/projects.py` | `L255-L270`, `L355-L370`, `L650-L675` | Persist and return `is_benchmark_fixture` in project service. |
| `kanban/services/search.py` | `L178-L200`, `L1410-L1445`, `L1635-L1735`, `L1870-L1885` | Enforce 3-layer anti-enumeration, cursor `|fix=` HMAC binding, and lexical/hybrid `projects_matched`. |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `L82-L98`, `L590-L606`, `L865-L880`, `L2322-L2355` | Accessible General tab `project-benchmark-fixture` checkbox. |
| `kanban/web/src/features/settings/ProjectSettingsPage.css` | `L1860-L1902` | Coarse-pointer `>=44x44px` hit target and `:focus-visible` ring styles. |
| `database/tests/migrations/test_p6_67_project_benchmark_fixture_flag_migration.py` | `L1-L92` | Migration lifecycle test for `p6_67`. |
| `kanban/tests/api/test_search.py` | `L887-L975`, `L976-L1060` | Search scope, cursor tamper, and `era`/`CredentialBoundary`/RLS anti-enumeration tests. |
| `mcp/tests/agent/test_search_tickets.py` | `L783-L875`, `L876-L968` | MCP `search_tickets` `projects_matched`, `scope_hint`, and `include_fixtures` tests. |
| `kanban/web/src/features/settings/__tests__/ProjectSettingsPage.test.tsx` | `L5240-L5320` | Vitest tests for `ProjectSettingsPage` benchmark fixture checkbox. |
| `kanban/web/e2e/kan843-project-benchmark-fixture.spec.ts` | `L1-L95` | Playwright multi-viewport E2E test for `ProjectSettingsPage`. |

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
