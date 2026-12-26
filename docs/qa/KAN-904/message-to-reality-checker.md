# Forensic QA Proof Packet - KAN-904

## Ticket Scope
`KAN-904` (Stage 5 & Final 5-Stage Cutover): Rewrite/consolidate all Stage 5 Security/API/Architecture guides, prune the 3 internal QA/delta files and `21-mcp-lod-tiers-studio.png`, ship the clean 5-Stage `_Sidebar.md`, register all 32 slugs in `CHAPTER_TAXONOMY` and all legacy/short aliases in `_WIKI_SLUG_ALIAS_PAIRS`, enforce `forbid_title_prefixes=True` by default in `scripts/check_docs_taxonomy.py`, regenerate `wikiManifest.ts`, and visually certify `/docs` and `?` HelpDrawer across desktop, tablet, and mobile.
- Worktree: `/home/adamoutler/.gemini/antigravity-cli/worktrees/faad8a44-d47f-4f44-b844-56ba426efd5c/swarm-engine-lead-2fdde4ff`
- Branch: `docs/user-first-overhaul`
- Main Repo Commit Range: `5f61c53ff237c17c841ad8b2e7b7f655b63e9eee..b2e5b850`

## Dual-Repo Diff Packaging
`docs/qa/KAN-904/git-diff.patch` combines the main repository unified diff (`scripts/sync_wiki_bundle.py`, `scripts/check_docs_taxonomy.py`, `docsService.ts`, `LinkGraphAction.tsx` + `.test.tsx`, `wikiManifest.ts`, and Python/Vitest tests) with the `thumbs-up-kanban.wiki/` unified diff covering `_Sidebar.md`, `Home.md`, all 9 Stage 5 chapters, the 10 replaced Stage 5 files, the 3 pruned internal audit files, and `images/21-mcp-lod-tiers-studio.png` removal.

## Verification Summary
- Delivered all 9 Stage 5 prefix-free guides (`REST-API-and-OpenAPI-Guide.md`, `Database-Row-Level-Security-and-Access-Model.md`, `Security-Architecture-and-Threat-Model.md`, `Workload-OIDC-and-Service-Authentication.md`, `Multi-Container-and-5-Network-Architecture.md`, `Object-Graph-and-Link-Auditing-Architecture.md`, `Real-Time-Updates-and-WebSockets.md`, `Markdown-Sanitization-and-Media-Security.md`, `Sandboxed-Custom-Scripts-and-JSON-Limits.md`), purged the 10 replaced Stage 5 files + 3 internal audit pages + `21-mcp-lod-tiers-studio.png` (from both `thumbs-up-kanban.wiki/images/` and `kanban/web/public/docs-images/`).
- Reconciled `LinkKind` counts (`16` typed relationships across `10` `ObjectKind` values) and `7-class` link auditing (`Object-Graph-and-Link-Auditing-Architecture.md`, `Home.md`, `LinkGraphAction.tsx` -> `#the-16-typed-object-relationships`, and `SECTION_ANCHOR_ALIASES` in `docsService.ts` mapping `#the-13-typed-object-relationships` -> `#the-16-typed-object-relationships`).
- Deployed clean 5-Stage `_Sidebar.md` (32 chapters across `Overview`, `Getting Started & Switching`, `Boards, Sprints & Docs`, `AI & Coding Agents`, `Self-Hosting, SSO & Administration`, and `Security, API & Architecture`).
- Updated `scripts/sync_wiki_bundle.py` with all 32 `CHAPTER_TAXONOMY` entries and complete legacy-to-new + 17 short-alias `_WIKI_SLUG_ALIAS_PAIRS` (including `oidc -> sso-ldap-passkeys-and-2fa` and `admin-settings -> workspace-project-and-admin-settings`); flipped `forbid_title_prefixes: bool = True` by default in `scripts/check_docs_taxonomy.py` (with `--allow-title-prefixes` opt-out) and regenerated `wikiManifest.ts`.
- Added Stage 5 regression coverage in `test_check_docs_taxonomy.py` and `DocsCenter.test.tsx` verifying 5-Stage `WIKI_CATEGORIES`/`WIKI_CHAPTERS` ordering, all Stage 5 legacy aliases, and pruned internal audit exclusion.
- Visual Playwright verification captured, Pillow-annotated, and inspected across all 13 screenshots in `docs/qa/KAN-904/screenshots/` with zero offline/sync warning toasts:
  - Stage 5 sidebar & drawer navigation (`desktop-1440x900-stage5-sidebar.png`, `tablet-768x1024-stage5-drawer.png`, `mobile-390x844-stage5-drawer.png`): Visible Stages 3-5 chapter titles with prefix-free H1 (`How Permissions and Database Row-Level Security Work`).
  - Home & pagination (`desktop-1440x900-home.png`, `desktop-1440x900-home-pagination.png`, `tablet-768x1024-home.png`, `mobile-390x844-home.png`): Clean 5-Stage sidebar, prefix-free H1, `7-class link auditing`, and `Next Chapter -> Getting Started with 👍kanban`.
  - Diagram & image chapter (`desktop-1440x900-using-ai-agents.png`, `tablet-768x1024-using-ai-agents.png`, `mobile-390x844-using-ai-agents.png`): Rendered Mermaid diagram and board screenshot across desktop/tablet/mobile.
  - `?` HelpDrawer alias resolution (`desktop-1440x900-help-drawer-alias.png`, `tablet-768x1024-help-drawer-alias.png`, `mobile-390x844-help-drawer-alias.png`): `/settings/profile` `?` trigger -> `HelpDrawer` resolved via `SLUG_ALIASES` (`studio-configuration-reference` -> `Workspace, Project, and Admin Settings Guide` `#personal-settings-configuration-table`).
- Observed validation results in `build-check.txt` and `unit-test-results.txt`:
  - `uv run python scripts/sync_wiki_bundle.py`: exit 0
  - `uv run python -m scripts.check_docs_taxonomy`: exit 0 (0 violations)
  - `uv run python -m scripts.check_no_dashes --all`: exit 0 (0 violations)
  - `make check`: exit 0 (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`)
  - `pnpm --dir kanban/web run build`: exit 0 (built in `1.74s`)
  - `pnpm --dir kanban/web exec eslint . --max-warnings 0`: exit 0
  - Full 17-module Python suite: `151 passed in 52.91s` (`scripts/check_docs_taxonomy.py` 95%, `scripts/sync_wiki_bundle.py` 98%, combined 96%)
  - Web DocsCenter, HelpDrawer, LinkGraph & Navigation suite: `9 passed (9)` files / `300 passed (300)` tests
- Specialist Reviews:
  - UI Specialist Review (`ux-architect`): Attached and APPROVED in `ui-specialist-review.md`.
  - API Specialist Review: N/A - Non-API Ticket (`api-specialist-review.md`).
