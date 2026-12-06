# API Error Catalog & CI Workflow Specialist Review: KAN-607 (`[KB-HELP-LINKS-HEADER-ANCHORS-CI-GATE]`)

- **Verdict:** `APPROVED`
- **Reviewer:** Backend Architect (API Error Catalog & CI Workflow Specialist)
- **Reviewed Commit:** `5e062021`
- **Scope:** Backend RFC 7807 `PROBLEM_HELP_CATALOG` (`kanban/api/problems.py`) parity with frontend `errorHelpCatalog.ts`, hermetic `#header-anchor` enforcement in `scripts/check_docs_taxonomy.py` and `scripts/sync_wiki_bundle.py`, and CI wiring across `Makefile`, `scripts/ci/local_parallel_gate.py`, and `.forgejo/workflows/ci.yml`.

---

## 1. Files & Artifacts Audited

- `kanban/api/problems.py` (`PROBLEM_HELP_CATALOG`, `DEFAULT_PROBLEM_HELP`, `NOT_FOUND_PROBLEM_HELP`)
- `kanban/web/src/components/help/errorHelpCatalog.ts` (`ERROR_HELP_CATALOG`, `DEFAULT_ERROR_HELP`, `DocSectionHref`)
- `scripts/check_docs_taxonomy.py` and `scripts/sync_wiki_bundle.py`
- `Makefile`, `scripts/ci/local_parallel_gate.py`, `.forgejo/workflows/ci.yml`
- `docs/qa/KAN-607/taxonomy-gate-proof.txt` (live + hermetic CI mode runs, both exit 0)
- `docs/qa/KAN-607/unit-test-results.txt` (52 Python core + 11 timing/security + 5,011 Web Vitest tests across 319 files)
- `docs/qa/KAN-607/build-check.txt` (`make check` + web `typecheck`, `lint`, `build` all exit 0)

---

## 2. Verification Matrix

### 2.1 Backend `problems.py` & Frontend `errorHelpCatalog.ts` Parity - PASS
- Every entry in `PROBLEM_HELP_CATALOG` (21 problem codes), `DEFAULT_PROBLEM_HELP`, and `NOT_FOUND_PROBLEM_HELP` in `kanban/api/problems.py` matches `ERROR_HELP_CATALOG` and `DEFAULT_ERROR_HELP` in `kanban/web/src/components/help/errorHelpCatalog.ts` verbatim.
- Every `doc_href` / `docHref` specifies a verified `/docs/<chapter>#<header-anchor>` (including `HARD_WIP_LIMIT_EXCEEDED`: `/docs/enterprise-whitespace-and-kanban-board#workflow-states-and-wip-limits`).
- `errorHelpCatalog.ts` enforces `DocSectionHref` typing and guards runtime `ApiProblem.docHref` overrides via `isDocSectionHref(probHref)`.
- `scripts/check_docs_taxonomy.py::check_problems_py_doc_links()` inspects `kanban/api/problems.py` via Python `ast.parse` and validates every `/docs*` string literal against the exact rendered anchors in `wikiManifest.ts`.

### 2.2 Hermetic `#header-anchor` Enforcement & CI Gate Wiring - PASS
- `scripts/check_docs_taxonomy.py::run_taxonomy_audit()` builds the canonical chapter-anchor map directly from committed `kanban/web/src/features/docs-center/wikiManifest.ts` (`build_manifest_chapter_anchors_map()`), running hermetically in CI even when no external wiki directory is present (verified in `docs/qa/KAN-607/taxonomy-gate-proof.txt`: 0 violations, exit 0 in both live and hermetic modes).
- `_validate_single_code_doc_link()` and `_check_jsx_help_component_tags()` strictly enforce `/docs/<chapter>#<header-anchor>` on `<FieldHelpHint docHref=...>`, `<StudioDocLink href=...>`, code references, and `kanban/api/problems.py`, rejecting omitted props, bare whole-page links, dynamic `${...}` templates, unknown chapters, empty anchors, and nonexistent section anchors.
- Wired consistently across all local and Forgejo CI entrypoints:
  - `Makefile` (`check` target: `uv run python -m scripts.check_docs_taxonomy`)
  - `scripts/ci/local_parallel_gate.py` (`lint-type` shard: `uv run --no-sync python -m scripts.check_docs_taxonomy`)
  - `.forgejo/workflows/ci.yml` (`lint-type` job invokes `make check`), respecting the `KAN-627` `test_github_workflows.py` no-`.github/workflows` invariant.

### 2.3 Coverage & Build Gate - PASS
- `scripts/check_docs_taxonomy.py`: **95%** (442 stmts, 18 miss, 210 branches, 17 partial).
- `scripts/sync_wiki_bundle.py`: **96%** (202 stmts, 5 miss, 62 branches, 4 partial).
- `kanban/api/problems.py`: 84% overall (all modified catalog lines covered).
- `make check` and frontend `typecheck`, `lint`, and `build` all exit 0.

---

## 3. Quality Gate & Test Evidence Summary

- **Taxonomy Gate (`docs/qa/KAN-607/taxonomy-gate-proof.txt`):**
  - Live repository audit (manifest + wiki sync): 0 violations, exit 0
  - Hermetic CI mode audit (manifest only, no external wiki dir): 0 violations, exit 0
- **Tests (`docs/qa/KAN-607/unit-test-results.txt`):**
  - Python docs taxonomy, wiki sync, problem handler & CI policy: `52 passed in 7.11s`
  - Python timing & security invariant tests: `11 passed in 7.65s`
  - Full Web Vitest Suite: `319 test files passed, 5,011 tests passed` (110.16s)
- **Static & Build Checks (`docs/qa/KAN-607/build-check.txt`):**
  - `make check` (`ruff check`, `ruff format --check` 3,544 files, `mypy` 1,525 source files, `lint-imports` 2/2 contracts kept, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`): exit 0
  - `pnpm --dir kanban/web typecheck`: exit 0
  - `pnpm --dir kanban/web lint`: exit 0
  - `pnpm --dir kanban/web build`: exit 0 (804 modules transformed)

---

## 4. Final Sign-Off

Commit `5e062021` establishes strict end-to-end `#header-anchor` parity across `kanban/api/problems.py`, `errorHelpCatalog.ts`, and all UI help surfaces with a hermetic CI gate wired into `Makefile`, `local_parallel_gate.py`, and `.forgejo/workflows/ci.yml`, backed by >=95% script coverage and 5,074 passing tests.

**Status: `APPROVED`**
