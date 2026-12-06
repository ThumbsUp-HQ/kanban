# KAN-607 Verification Proof Packet

**Ticket:** KAN-607 (`[KB-HELP-LINKS-HEADER-ANCHORS-CI-GATE] Require Verified #Header Section Anchors on Every More Info / Help Link & Enforce in Local + Remote CI/CD`)
**Branch:** `feat/KAN-607`
**Base Commit:** `9dce21bb`

## 1. Summary of Implemented Requirements

### Requirement 1: Heading Slugger Parity, Deduplication & Target Section Highlight
- **Unified Inline-Code Unwrapping:** Updated `slugifyAnchor()` in `kanban/web/src/features/docs-center/docsService.ts` and `slugify()` in `scripts/sync_wiki_bundle.py` to unwrap inline backticks (`` `code` `` -> `code`) instead of deleting backticked words. Headings such as ``3. Table View (`?layout=table`)``, ``1. `text` ``, ``4. `severity_pill` ``, and ``Envelope Encryption (`MASTER_KEK`)`` now generate deterministic, matching slugs (`#table-view-layouttable`, `#text`, `#severity-pill`, `#envelope-encryption-master-kek`).
- **Deterministic Duplicate Heading Deduplication:** Added `allocateHeadingSlug()` in `docsService.ts`, wired it across H1..H6 in `kanban/web/src/features/docs-center/DocMarkdownViewer.tsx`, and matched the exact fenced-code-block-aware deduplication algorithm in `scripts/sync_wiki_bundle.py` and `scripts/check_docs_taxonomy.py`. Regenerated `kanban/web/src/features/docs-center/wikiManifest.ts` across all 34 canonical chapters (100% synced with `thumbs-up-kanban.wiki`).
- **Target Section Visual Highlighting:** Added `activeAnchor?: string | null | undefined` to `DocMarkdownViewer.tsx`, passed it from both `HelpDrawer.tsx` and `DocsCenterPage.tsx`, and styled `.kb-doc-heading--highlighted` / `[data-anchor-active="true"]` with theme-aware semantic tokens and `scroll-margin-top` across `h1..h6` in `DocMarkdownViewer.css` and `HelpDrawer.css`.

### Requirement 2: Compile-Time `DocSectionHref` Enforcement & Full Help Link Migration
- **Strict Compile-Time Contract:** Exported `type DocSectionHref = \`/docs/\${string}#\${string}\`` and runtime type guard `isDocSectionHref()` from `docsService.ts`.
- **Component & Catalog Enforcement:**
  - `FieldHelpHintProps.docHref: DocSectionHref` is now REQUIRED (removed the bare `'/docs/custom-fields'` fallback default).
  - `StudioDocLinkProps.href: DocSectionHref`, `ErrorHelpEntry.docHref: DocSectionHref`, `RoleLabelPickerProps.docHref?: DocSectionHref`, and `ColorPresetPickerProps.docHref?: DocSectionHref` all require `#header-anchor` URLs.
  - `CustomFieldsRailSection.tsx` replaced the unverified dynamic `` `/docs/custom-fields#${def.slug}` `` fragment with a static `Readonly<Record<string, DocSectionHref>>` map targeting exact documented anchors (`#text`, `#number`, `#badge`, `#severity-pill`, `#url`, `#markdown-snippet`, `#json-table`, `#editable-types`).
  - Migrated all feature help links across 38 TSX feature files plus all 17 entries in `kanban/web/src/components/help/errorHelpCatalog.ts` and `kanban/api/problems.py` (`PROBLEM_HELP_CATALOG`, `DEFAULT_PROBLEM_HELP`, `NOT_FOUND_PROBLEM_HELP`) to verified `#header-anchor` headings in `wikiManifest.ts`.

### Requirement 3: Hermetic Static Lint & Local + Remote CI/CD Wiring
- **Hermetic Manifest-Backed Auditor (`scripts/check_docs_taxonomy.py`):**
  - Parses `WIKI_CHAPTERS` and `SLUG_ALIASES` directly from committed `kanban/web/src/features/docs-center/wikiManifest.ts` using the exact renderer slugger (`extract_renderer_anchors`), so clean checkouts and CI runners never skip validation when the external wiki checkout is absent. When `thumbs-up-kanban.wiki` is present, it additionally verifies 100% chapter/heading sync parity.
  - Fails non-zero on: omitted `docHref`/`href` on `<FieldHelpHint>` or `<StudioDocLink>`, whole-page `/docs/<slug>` links without `#<header-anchor>`, unverified dynamic `${...}` or concatenated fragments, invalid chapter slugs or missing `#<header-anchor>` headings, and broken `doc_href` values in `ERROR_HELP_CATALOG`, `DEFAULT_ERROR_HELP`, or `kanban/api/problems.py` (audited via Python AST).
- **CI/CD Gate Wiring:**
  - `Makefile` (`check:` target): runs `uv run python -m scripts.check_docs_taxonomy`.
  - `scripts/ci/local_parallel_gate.py`: added `uv run python -m scripts.check_docs_taxonomy` to `lint_cmd`.
  - `.forgejo/workflows/ci.yml`: `lint-type` executes `make check` (which runs `check_docs_taxonomy`), and `py-unit-fast` executes `kanban/tests/docs` (including positive/negative gate tests in `kanban/tests/docs/test_check_docs_taxonomy.py`).
  - **Note on `.github/workflows/ci.yml`:** Per KAN-627 and the enforced policy test `kanban/tests/ci/test_github_workflows.py`, zero files are permitted under `.github/workflows/` (all remote CI runs via `.forgejo/workflows/ci.yml`). That policy test passes untouched.

## 2. Verification Results & Coverage

- **Docs Taxonomy & Anchor Gate (`taxonomy-gate-proof.txt`):**
  - Live repo mode (manifest + external wiki sync): `0 violations` (`EXIT_CODE=0`).
  - Hermetic CI mode (`KANBAN_WIKI_PATH=/nonexistent`): `0 violations` (`EXIT_CODE=0`).
  - Negative cases verified in `kanban/tests/docs/test_check_docs_taxonomy.py`: whole-page `/docs/custom-fields`, bogus `/docs/custom-fields#nonexistent`, omitted `docHref`, dynamic `${def.slug}`, and broken `kanban/api/problems.py` anchors all fail non-zero.
- **Static & Build Gate (`build-check.txt`):**
  - `make check` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`): `EXIT_MAKE_CHECK=0`.
  - `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`): `EXIT_TYPECHECK=0`.
  - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`): `EXIT_LINT=0`.
  - `pnpm --dir kanban/web build` (`tsc -b && vite build`): `EXIT_BUILD=0`.
- **Automated Unit & Integration Tests (`unit-test-results.txt`):**
  - Python core suite (`test_check_docs_taxonomy.py`, `test_sync_wiki_bundle.py`, `test_problems.py`, `test_aal2_policy.py`, `test_github_workflows.py`): **52 passed** (`EXIT_PYTEST_CORE=0`).
  - Python coverage on newly authored/rewritten gate & sync scripts: `scripts/check_docs_taxonomy.py` **95%**, `scripts/sync_wiki_bundle.py` **96%**.
  - Python timing & STRIDE security suite (`test_timing.py`, `test_stride_rls_and_invariants.py`): **11 passed** (`EXIT_PYTEST_SEC=0`).
  - Full Web Vitest suite (all **319 test files**, **5,011 tests**): **319/319 files passed, 5,011/5,011 tests passed** (`EXIT_VITEST_FULL=0`).
  - Core touched web files (`docsService.ts`, `DocMarkdownViewer.tsx`, `HelpDrawer.tsx`, `DocsCenterPage.tsx`, `FieldHelpHint.tsx`, `StudioDocLink.tsx`, `errorHelpCatalog.ts`, `RoleLabelPicker.tsx`, `ColorPresetPicker.tsx`): **98.93% statements, 100% functions, 99.33% lines** across 130 targeted tests.

## 3. Zero-Mock Live Playwright Visual Proof (`screenshots/`)

Captured against a live local `uvicorn kanban.app:create_app` instance backed by a real cloned PostgreSQL database (`kanban_template` with FORCE RLS), real `/setup` + RFC 6238 TOTP MFA enrollment, real `POST /api/v1/projects/KANBA/issues` work item creation, and production `kanban/web/dist` bundle (zero `page.route` or API mocks).

Flow executed in every viewport/theme: navigate to `/projects/KANBA/issues?layout=table` -> open `Columns (8/12)` configurator -> click `?` (`pinned-columns-help`) -> click `More info ->` (`/docs/enterprise-whitespace-and-kanban-board#table-view-layouttable`, targeting a heading containing inline backticks ``3. Table View (`?layout=table`)``) -> assert `HelpDrawer` opens scrolled mid-chapter (`scrollTop > 0`) with `data-anchor-active="true"` and `.kb-doc-heading--highlighted` visible in the drawer viewport:

- `screenshots/00-field-help-popover-more-info-light-1440x900.png`: Table View with `KANBA-1`/`KANBA-2`, Configure Columns popover, and Pinned Columns `?` popover displaying `More info ->`.
- `screenshots/01-help-drawer-backtick-anchor-light-1440x900.png`: Light 1440x900, `scrollTop=6678 / 13292`, `headingFound=true`, `anchorActive="true"`, `hasHighlightClass=true`, `headingVisibleInDrawer=true`.
- `screenshots/02-help-drawer-backtick-anchor-dark-1440x900.png`: Dark 1440x900, `scrollTop=6678 / 13292`, `headingFound=true`, `anchorActive="true"`, `hasHighlightClass=true`, `headingVisibleInDrawer=true`.
- `screenshots/03-help-drawer-backtick-anchor-light-390x844.png`: Light 390x844 mobile, `scrollTop=6360 / 12347`, `headingFound=true`, `anchorActive="true"`, `hasHighlightClass=true`, `headingVisibleInDrawer=true`.
- `screenshots/04-help-drawer-backtick-anchor-dark-390x844.png`: Dark 390x844 mobile, `scrollTop=6360 / 12347`, `headingFound=true`, `anchorActive="true"`, `hasHighlightClass=true`, `headingVisibleInDrawer=true`.

## 4. Artifact Manifest

All proof files in `docs/qa/KAN-607/` and all 116 modified repository files are checksummed in `docs/qa/KAN-607/changed-files-manifest.txt` and verified via `sha256sum -c docs/qa/KAN-607/changed-files-manifest.txt`:
- `docs/qa/KAN-607/git-diff.patch`
- `docs/qa/KAN-607/taxonomy-gate-proof.txt`
- `docs/qa/KAN-607/unit-test-results.txt`
- `docs/qa/KAN-607/build-check.txt`
- `docs/qa/KAN-607/screenshots/00-field-help-popover-more-info-light-1440x900.png`
- `docs/qa/KAN-607/screenshots/01-help-drawer-backtick-anchor-light-1440x900.png`
- `docs/qa/KAN-607/screenshots/02-help-drawer-backtick-anchor-dark-1440x900.png`
- `docs/qa/KAN-607/screenshots/03-help-drawer-backtick-anchor-light-390x844.png`
- `docs/qa/KAN-607/screenshots/04-help-drawer-backtick-anchor-dark-390x844.png`
- `docs/qa/KAN-607/message-to-reality-checker.md`
- `docs/qa/KAN-607/changed-files-manifest.txt`
