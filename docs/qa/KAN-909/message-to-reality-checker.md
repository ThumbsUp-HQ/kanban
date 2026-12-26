# KAN-909 Reality-Checker Verification Packet

**Ticket:** KAN-909 - `[KB-AUDIT-DOCS-01]` Remediate Wiki-Manifest Drift, 28 Factual Doc Drift Items, `IMAGE_DIMENSIONS` PNG Metadata, Broken Links & Reverse-Proxy Hardening
**Verification Date:** `2026-12-26`

## Turn-1 Primary Source Files

All 6 Turn-1 rows point to non-QA repository files with `<85`-line slices:

| File Path | Line Range | What to Verify |
| :--- | :--- | :--- |
| `scripts/sync_wiki_bundle.py` | `L1027-L1062` | Pure-stdlib 24-byte PNG magic + `IHDR` parser (`parse_png_dimensions`, `collect_image_dimensions`) safely emitting `IMAGE_DIMENSIONS` into `wikiManifest.ts` |
| `scripts/check_docs_taxonomy.py` | `L435-L490` | `_strip_code_from_markdown` and `check_internal_wiki_links` stripping fenced/inline code before scanning wiki link targets |
| `scripts/tests/test_sync_wiki_bundle.py` | `L465-L545` | Unit tests covering valid PNG `IHDR` extraction, non-PNG/truncated/corrupt header rejection, and live `docs-images/*.png` positive dimensions |
| `docs/SECURITY.md` | `L158-L235` | Dot-segment `404` (`web_static.py`), opt-in `/.env` decoy (`fake_env_decoy.py`), Reverse-Proxy Hardening (`Strict-Transport-Security`, `server_tokens off`, denying `/api/v1/internal/`), `RemoteSandboxTierBRunner`, and `internal_hmac` |
| `README.md` | `L252-L295` | `135 Alembic single-head migrations`, `24 Tools` badge (`9` agent + `3` docs + `12` admin), and `24 Intent YAML Tools` Mermaid node |
| `kanban/tests/test_feature_comparison_parity.py` | `L390-L450` | Live registry parity (`total_tools == 24`, `agent_count == 9`), `135` SQL/Alembic migrations assertion, and `README.md` metric synchronization |

## Additional Source Ranges

| File Path | Line Range | Summary of Changes |
| :--- | :--- | :--- |
| `scripts/sync_wiki_bundle.py` | `L23-L55`, `L405-L470`, `L1275-L1300` | Linked git worktree `thumbs-up-kanban.wiki` discovery (`git_common_repo_root`), `KB_MCP_MODE` / `KANBAN_SANDBOX_ADDR` / `*_FILE` config reference rows, and `export const IMAGE_DIMENSIONS` output |
| `scripts/check_docs_taxonomy.py` | `L22-L55` | Worktree-aware `detect_default_wiki_dir()` matching `sync_wiki_bundle.py` while honoring `KANBAN_WIKI_PATH` |
| `scripts/tests/test_sync_wiki_bundle.py` | `L546-L561` | `test_worktree_git_common_repo_root_detection` verifying linked-worktree wiki path resolution |
| `docs/ARCHITECTURE_AND_PRODUCT_SPEC.md` | `L720-L758` | `24` total MCP tools (`9` `/mcp/agent` + `3` `/mcp/docs` + `12` `/mcp/admin`), 3-param `search_tickets(query, limit, cursor)` Query DSL, `update_ticket(workpad=...)` snippet patching, `begin_work(identifier, plan)`, `45s` gate wait, `3,600,000 ms` (`60m`) gate ceiling + `300,000 ms` (`5m`) verdict reserve, and backticked inline URLs |
| `docs/ARCHITECTURE_DELTA.md` | `L14-L19`, `L216-L220`, `L281-L299`, `L424-L476` | `24` Total Tools (`9` agent + `3` consolidated docs `search`/`create`/`update` + `12` admin), `332` paths / `439` operations / `469` schemas, `<= 2,450` agent token budget, resolved `sandbox` stage / hybrid search / workflow model exports |
| `docs/CUTOVER.md` | `L3`, `L25` | Replaced stale internal cluster hostnames and bare sample URLs with generic inline-code `https://legacy-tracker.example.com/kanban/` examples |
| `docs/DESIGN_LANGUAGE.md` | `L38` | Wrapped example Markdown link syntax (`[!NOTE]` followed by `(javascript:...)`) in inline code backticks (file is `53` lines total) |
| `docs/FEATURE_COMPARISON.md` | `L95-L168` | `/mcp/agent` `9` tools, `wss://<authority>` CSP precision (`KB_PUBLIC_ORIGIN`), and symmetric `Telemetry & Usage Data Collection` scoring |
| `deploy/dockerhub/README.md` | `L1-L65` | Synchronized `24` MCP tools (`9 + 3 + 12`) and `135` Alembic migrations (`scripts/ci/sync_dockerhub_readme.py`) |
| `kanban/web/src/features/docs-center/wikiManifest.ts` | `L1-L35`, `L435-L490` | Regenerated offline Docs Center manifest (`32` chapters, `184` PNG entries in `IMAGE_DIMENSIONS`, `0` taxonomy drift violations) |
| `kanban/web/e2e/docs/docs-parity-kan909.spec.ts` | `L1-L85` | Playwright E2E spec verifying `/docs/mcp-tools-and-commands` (`24` tools / `9` `/mcp/agent`) and `/docs/configuration-value-reference` (`*_FILE`, `KB_MCP_MODE`, `KANBAN_SANDBOX_ADDR`) |
| `kanban/tests/docs/test_wiki_media_audit.py` | `L140-L185` | Updated media audit assertions for `24` MCP tools and `Configuration-Value-Reference.md` |
| `kanban/tests/docs/test_first_run_onboarding.py` | `L110-L150` | Updated onboarding doc assertions for 4-level `/llms.txt` casting and `24` MCP tools |
| `kanban/tests/test_wiki_bundle_sync.py` | `L1-L75` | Asserts `IMAGE_DIMENSIONS` export presence and zero manifest drift |

## QA Proof & Visual Artifacts

- `docs/qa/KAN-909/git-diff.patch` - Full unified git diff of repository code, documentation, manifest, and test changes.
- `docs/qa/KAN-909/wiki-diff.patch` - Full unified diff across external wiki checkout (`/home/adamoutler/kanban/thumbs-up-kanban.wiki`, 15 files including `_Sidebar.md:33` -> `(Configuration-Value-Reference)` and materialized `Configuration-Value-Reference.md`) ready for `merge-ci` commit & push.
- `docs/qa/KAN-909/wiki-sync-proof.txt` - Synchronization proof recording `sync_wiki_bundle` + `check_docs_taxonomy` (`0 violations`) and pushed external wiki SHA `ffad214fa93bc54a1514e842167241cecfa4a979`.
- `docs/qa/KAN-909/unit-test-results.txt` - `132 passed` across parity, wiki sync, media audit, onboarding, taxonomy, and Docker Hub README suites (`96%` coverage on `scripts/sync_wiki_bundle.py`, `95%` on `scripts/check_docs_taxonomy.py`).
- `docs/qa/KAN-909/build-check.txt` - Explicit `$ <command>` invocations and individual `EXIT=0` codes for `sync_wiki_bundle`, `check_docs_taxonomy`, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `pnpm typecheck`, `pnpm lint`, `pnpm build`, `check_no_dashes --all`, and `secret_scan_gate.py` (`--full-history` and `--staged`).
- `docs/qa/KAN-909/test-results.json` - Ticket-isolated Playwright E2E JSON report strictly from `docs-parity-kan909.spec.ts` (`6 passed` across `desktop`, `tablet-portrait`, and `mobile`).
- `docs/qa/KAN-909/api-specialist-review.md` - `N/A - Documentation & Wiki Sync Ticket` (zero REST/WS/MCP implementation files touched).
- `docs/qa/KAN-909/ui-specialist-review.md` - Specialist UI review record for offline Docs Center manifest & screenshots.
- Annotated Playwright screenshots (valid IHDR PNGs across desktop `1440x900`, tablet-portrait `768x1024`, and mobile `390x844`, light and dark themes + mobile cols 3-4 scroll):
  - `docs/qa/KAN-909/screenshots/01-mcp-tools-24-surface1-light-desktop.png`
  - `docs/qa/KAN-909/screenshots/01-mcp-tools-24-surface1-light-tablet-portrait.png`
  - `docs/qa/KAN-909/screenshots/01-mcp-tools-24-surface1-light-mobile.png`
  - `docs/qa/KAN-909/screenshots/02-mcp-tools-24-surface1-dark-desktop.png`
  - `docs/qa/KAN-909/screenshots/02-mcp-tools-24-surface1-dark-tablet-portrait.png`
  - `docs/qa/KAN-909/screenshots/02-mcp-tools-24-surface1-dark-mobile.png`
  - `docs/qa/KAN-909/screenshots/03-config-reference-secret-files-light-desktop.png`
  - `docs/qa/KAN-909/screenshots/03-config-reference-secret-files-light-tablet-portrait.png`
  - `docs/qa/KAN-909/screenshots/03-config-reference-secret-files-light-mobile.png`
  - `docs/qa/KAN-909/screenshots/04-config-reference-secret-files-dark-desktop.png`
  - `docs/qa/KAN-909/screenshots/04-config-reference-secret-files-dark-tablet-portrait.png`
  - `docs/qa/KAN-909/screenshots/04-config-reference-secret-files-dark-mobile.png`
  - `docs/qa/KAN-909/screenshots/05-config-reference-cols-3-4-dark-mobile.png`

## Audit Remediation Checklist

| Audit Item | Resolution & Verified Evidence |
| :--- | :--- |
| 4 `check_docs_taxonomy` wiki-manifest drift violations | Updated external wiki chapters (`Home.md`, `MCP-Tools-and-Commands.md`, `Connecting-Coding-Agents-via-MCP.md`, `Feature-Comparison.md`, plus 10 sibling pages), materialized `Configuration-Value-Reference.md`, fixed `_Sidebar.md:33`, and ran `uv run python -m scripts.sync_wiki_bundle` -> `check_docs_taxonomy` exits `0` (`0 violations`). |
| `IMAGE_DIMENSIONS` PNG metadata in `wikiManifest.ts` | Added pure-stdlib PNG `IHDR` parser (`parse_png_dimensions`, `collect_image_dimensions`) in `scripts/sync_wiki_bundle.py`, emitting `IMAGE_DIMENSIONS` keyed by basename for all `184` PNGs in `kanban/web/public/docs-images/` with unit tests in `scripts/tests/test_sync_wiki_bundle.py`. |
| 28 factual drift items (`25->24` MCP tools, `update_workpad` retirement, 3-param `search_tickets`, `60m`/`5m` gate budgets, `135` migrations, `RemoteSandboxTierBRunner`, `internal_hmac`, `*_FILE` DSNs, Caddy SPA fallback, `/.env` decoy, dot-segment `404`, 4-level `/llms.txt`) | Updated `README.md`, `deploy/dockerhub/README.md`, `docs/{SECURITY,ARCHITECTURE_AND_PRODUCT_SPEC,ARCHITECTURE_DELTA,CUTOVER,DESIGN_LANGUAGE,FEATURE_COMPARISON}.md`, 15 wiki files, `wikiManifest.ts`, and `kanban/tests/test_feature_comparison_parity.py`. |
| 14 link-hygiene & reverse-proxy hardening items | Fixed `_Sidebar.md:33` broken slug, wrapped bare API/example Markdown payloads (`attachment://`, `url`, `javascript:...`, `https://`) in backticks, replaced stale `kanban.hackedyour.info` / internal cluster host strings, and added `Reverse-Proxy Hardening` section to `docs/SECURITY.md`. |

- **Merged Migration Count Note:** KAN-909 updated the migration count from 131 to 135; KAN-912 (p6_69_harden_system_settings_and_rls_gucs), merged in the same wave commit, incremented the actual migration count on disk to 136.
