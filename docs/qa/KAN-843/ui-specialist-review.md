# UI, UX & AX Specialist Gate Review - KAN-843

- **Ticket:** `KAN-843` (`[KB-MCP-SEARCH-SCOPE]`)
- **Reviewed Commit:** `1f83397245024c247251ba26a33b69b73d4f9014`
- **Reviewer:** `ux-architect` (Native Read-Only Custom Subagent)
- **Reviewed Artifacts:**
  - `kanban/web/src/features/settings/ProjectSettingsPage.tsx`
  - `kanban/web/src/features/settings/ProjectSettingsPage.css`
  - `kanban/web/src/features/settings/__tests__/ProjectSettingsPage.test.tsx`
  - `kanban/web/e2e/kan843-project-benchmark-fixture.spec.ts`
  - `mcp/surfaces/agent/search_tickets.py`
  - `kanban/services/search.py`
  - `docs/qa/KAN-843/sample-search-output.yaml`
  - `docs/qa/KAN-843/unit-test-results.txt`
  - `docs/qa/KAN-843/build-check.txt`
  - `docs/qa/KAN-843/screenshots/project-settings-fixture-1440x900-light.png`
  - `docs/qa/KAN-843/screenshots/project-settings-fixture-1440x900-dark.png`
  - `docs/qa/KAN-843/screenshots/project-settings-fixture-1024x768.png`
  - `docs/qa/KAN-843/screenshots/project-settings-fixture-390x844.png`

---

## 1. Project Settings UI, Accessibility & CSS Architecture Audit

### 1.1 Information Architecture & Form Ergonomics (`ProjectSettingsPage.tsx`)
- **Placement & Grouping:** On the `General` project settings tab (`ProjectSettingsPage.tsx:2324-2350`), the new `.kb-settings-card.kb-general-fixture-card` sits cleanly between the Modules feature card and `<AdvancedSection>`, maintaining a logical progression from general project identity to search-indexing behavior to advanced destructive/administrative controls.
- **State Hydration & Persistence:** `ProjectDetail` defines `is_benchmark_fixture?: boolean;` (`L90`), hydrates state via `setIsBenchmarkFixture(projRes.is_benchmark_fixture ?? false)` (`L596`), and persists changes atomically inside `handleSaveGeneral` via `PATCH /api/v1/projects/{key}` (`L872`).
- **Clear Microcopy & Zero Unicode Dashes:** The control label `"Benchmark / Test Fixture Project"` and helper description `"Exclude this project from unscoped agent search results by default unless include_fixtures is true or an exact issue key (e.g. KEY-1) is queried."` explain both the default unscoped exclusion and the two explicit escape hatches (`include_fixtures=true` and exact `KEY-1` lookup) in plain ASCII prose with zero em-dashes or en-dashes.

### 1.2 WCAG 2.1 AA Accessibility, Touch Targets & CSS Compliance (`ProjectSettingsPage.css`)
- **Programmatic Label & Description Association:** `<label className="kb-checkbox-label kb-fixture-checkbox-label" htmlFor="project-benchmark-fixture">` wraps `<input type="checkbox" id="project-benchmark-fixture" className="kb-fixture-checkbox" data-testid="project-benchmark-fixture-checkbox" aria-describedby="project-benchmark-fixture-desc" ... />`, programmatically binding both the accessible name and the `id="project-benchmark-fixture-desc"` helper paragraph for screen readers.
- **Keyboard Focus Visibility:** `.kb-fixture-checkbox:focus-visible` (`ProjectSettingsPage.css:1872-1875`) applies `outline: 2px solid var(--focus-ring, #2563eb); outline-offset: 3px;`, providing a clear high-contrast keyboard focus ring across light and dark themes.
- **Coarse-Pointer & Mobile `>= 44x44px` Hit Area:** `.kb-fixture-checkbox-label` (`ProjectSettingsPage.css:1855-1863` and `@media (pointer: coarse), (max-width: 767px)` at `L1882-1888`) enforces `min-height: 44px; min-width: 44px;` with a `24x24px` checkbox control (`accent-color: var(--brand-primary, #2563eb)`), meeting WCAG 2.5.5 / mobile touch ergonomics without cramping adjacent cards.
- **Zero Inline Styles:** Zero inline `style={...}` or `[style]` attributes are introduced anywhere in the `ProjectSettingsPage.tsx` diff; all spacing, typography, focus-ring, and responsive rules reside in `ProjectSettingsPage.css` (`L1851-L1888`) using semantic CSS custom properties (`--text-secondary`, `--brand-primary`, `--focus-ring`).

---

## 2. MCP `search_tickets` AX Ergonomics, Token Budget & Security Boundaries

### 2.1 Compact `InlineSafeDumper` YAML Layout (`sample-search-output.yaml`)
- **Single-Line Flow Dictionary Alignment:** `_format_projects_matched()` (`kanban/services/search.py:1338-1347`) caps multi-project match breakdowns at `_MAX_FLOW_PROJECTS_MATCHED = 4` keys (`_TOP_PROJECTS_MATCHED = 3` highest-count projects plus aggregated `_other`), matching `InlineSafeDumper`'s 4-key flow threshold so `projects_matched` serializes on a single line:
  `projects_matched: {KAN: 20, PUB: 10, P3: 2, _other: 4}`
- **Actionable Single-Line Scope Hint:** Immediately above `items:`, unscoped responses emit a concise, plain-ASCII `scope_hint`:
  `scope_hint: Unscoped search across 5 active projects (1 fixture excluded); pass project='<KEY>' to scope or include_fixtures=true.`
- **Zero Token Overhead When Project-Scoped:** When `project` is explicitly supplied or pinned by `ctx.connection_scope` (`_resolve_effective_project_arg` in `mcp/surfaces/agent/search_tickets.py`), `_attach_scope_metadata(..., project_scoped=True)` omits both `projects_matched` and `scope_hint`, preserving zero extra output tokens on scoped queries.

### 2.2 Schema Token Budget & Anti-Enumeration Hygiene
- **Tool Schema Budget (`<= 2,450` Tokens):** `SEARCH_TICKETS_SCHEMA` adds only `"include_fixtures": {"type": "boolean"}` (`mcp/surfaces/agent/search_tickets.py:51`), keeping `/mcp/agent` `tools/list` within the strict `<= 2,450` token ceiling (`mcp/tests/test_schema_budget.py` passing).
- **Zero Cross-Tenant / Unauthorized Project Enumeration:** `projects_matched`, active project counts, and excluded fixture counts are computed strictly after PostgreSQL RLS, ERA explicit-DENY filtering, and `CredentialBoundary` checks, and HMAC pagination cursors bind `fix=0|1` into `_compute_query_hash` so cursor tampering across fixture-filter modes is rejected.

---

## 3. Visual Inspection of Playwright Screenshots (`docs/qa/KAN-843/screenshots/`)

1. **`project-settings-fixture-1440x900-light.png` (Desktop `1440x900`, Light Theme):**
   - Verified rendered `General` Project Settings view. The `Benchmark / Test Fixture Project` card sits cleanly below `Enable Modules for this project` and above `Advanced Project Options` with balanced `1.25rem` card padding, crisp `#2563eb` checked indicator, indented muted helper copy (`padding-left: 1.85rem`), and strong light-surface text contrast.
2. **`project-settings-fixture-1440x900-dark.png` (Desktop `1440x900`, Dark Theme):**
   - Verified dark-mode surface elevation, border separation, bright primary label text, readable secondary description copy, and `#2563eb` checked control contrast against the dark card background with zero visual bleed or border collision.
3. **`project-settings-fixture-1024x768.png` (Tablet `1024x768`, Light Theme):**
   - Verified tablet breakpoint with collapsed icon rail; card width, checkbox row alignment, helper description wrapping, and `Save Settings` primary CTA remain uncluttered with generous vertical whitespace.
4. **`project-settings-fixture-390x844.png` (Mobile `390x844`, Light Theme):**
   - Verified narrow mobile viewport (`390x844`). The fixture card spans cleanly within viewport bounds (`scrollWidth <= innerWidth`, zero horizontal overflow), the label/checkbox row maintains its `>= 44px` touch target height (confirmed by Playwright bounding-box assertion in `kan843-project-benchmark-fixture.spec.ts:138-145`), helper text wraps cleanly onto three readable lines, and the full-width `Save Settings` button remains unobstructed below.

---

## 4. Automated Test, Migration & Build Verification

- **Backend Unit & Contract Suite (`unit-test-results.txt`):** `82 passed` (`94%` combined coverage across target modules, including `100%` on `kanban/schemas/projects.py` and `kanban/schemas/search.py`, `99%` on `mcp/surfaces/agent/search_tickets.py` and `database/models/projects.py`, and `94%` on `kanban/services/search.py`).
- **Frontend Unit & E2E Suite (`unit-test-results.txt`):** Vitest `ProjectSettingsPage.test.tsx` `58 passed`; Playwright `kan843-project-benchmark-fixture.spec.ts` `1 passed` across light/dark desktop, tablet, and mobile viewports.
- **Migration & Static Gates (`build-check.txt`):** `kanban-ctl db check-migrations --static-only` (`134` migrations valid, single head `p6_67_project_benchmark_fixture_flag`), `ruff check`, `ruff format --check`, `mypy` (`1883` source files), `lint-imports` (`2 kept, 0 broken`), `tsc -b --noEmit`, `eslint . --max-warnings 0`, `vite build`, and `python -m scripts.check_no_dashes --all` all exited `0`.

Verdict: APPROVED
