# KAN-909 Reality-Checker Verification Packet (Round 3 Remediation)

**Ticket:** KAN-909 - `[KB-AUDIT-DOCS-01]` Remediate Wiki-Manifest Drift, 28 Factual Doc Drift Items, `IMAGE_DIMENSIONS` PNG Metadata, Broken Links & Reverse-Proxy Hardening
**Verification Date:** `2026-12-27`
**Source Commit:** `0a2496cbc562c1b1d385862d7879be5ee752fa11`
**External Wiki Commit (staged in scratch clone):** `fix/kan909-886-wiki-sync` @ `830f575` (parent `ffad214`)

## Turn-1 Primary Source Files

All 6 Turn-1 rows point to non-QA repository files with `<85`-line slices:

| File Path | Line Range | What to Verify |
| :--- | :--- | :--- |
| `scripts/sync_wiki_bundle.py` | `L1027-L1062` | Pure-stdlib 24-byte PNG magic + `IHDR` parser (`parse_png_dimensions`, `collect_image_dimensions`) emitting `IMAGE_DIMENSIONS` into `wikiManifest.ts` |
| `scripts/check_docs_taxonomy.py` | `L435-L490` | `_strip_code_from_markdown` and `check_internal_wiki_links` stripping fenced/inline code before scanning wiki link targets |
| `docs/SECURITY.md` | `L155-L180` | Removed nonexistent `deploy/standalone/Caddyfile` (`L158`); retains `deploy/caddy/Caddyfile`, `kanban/web_static.py`, and `kanban/ops/fake_env_decoy.py` |
| `docs/FEATURE_COMPARISON.md` | `L135-L145` | Strict `connect-src 'self'` baseline fallback (`L137`, matching `kanban/security/headers.py:63`), `KB_PUBLIC_ORIGIN` `wss://<authority>`, and updated competitor notes |
| `docs/ARCHITECTURE_AND_PRODUCT_SPEC.md` | `L989-L1016` | `60m` (`3,600,000 ms`, `L991, L1012`) gate ceiling, `5m` (`300,000 ms`, `L991`) verdict reserve, and `mcp_allowed_tools` SQL comment clarifying in-process aliases vs `/mcp/docs` `search`/`create`/`update` (`L1010`) |
| `kanban/web/e2e/docs/docs-parity-kan909.spec.ts` | `L130-L199` | Accurate `KANBAN_DB_PASSWORD_FILE (*_FILE DSN)` caption, separate `05-config-reference-col-3-default-dark` (`Col 3: Default`) and `06-config-reference-col-4-desc-dark` (`Col 4: Description`) mobile captures |

## Round 2 RC Defect Remediation Summary

| Round 2 RC Finding | Fix Applied & Verified |
| :--- | :--- |
| **Stale `connect-src 'self' wss:` baseline fallback** | Fixed `docs/FEATURE_COMPARISON.md:137`, `docs/ARCHITECTURE_AND_PRODUCT_SPEC.md:448`, and `thumbs-up-kanban.wiki/Feature-Comparison.md:137` to state strict `connect-src 'self'` baseline (`wss://<authority>` only when `KB_PUBLIC_ORIGIN` configured). `README.md:12`, `deploy/dockerhub/README.md:13`, and `kanban/tests/test_feature_comparison_parity.py` verified in sync. |
| **Wiki constant drifts (`repo_tools.py`, `in_app_sdk.py`, `base.py`, `ollama.py`)** | Updated `Automating-Workflows-and-QA-Gates.md` (`800` lines, `64 KiB` output, `5 MiB` image max, `16` images / `16 MiB`, `MAX_TURNS_LIMIT = 12`, `MAX_TOOL_CALLS_LIMIT = 80`, `256 KiB` total output) and `Using-AI-Agents-and-Runners.md` (`MAX_CHAT_IMAGES = 16`, `MAX_IMAGE_BASE64_CHARS = 7,000,000`, `read_timeout_s` `1.0..3600.0`). |
| **`/mcp/docs` vs `mcp_allowed_tools` naming clarity** | Verified `agent/tools/mcp_read_tools.py:32`, `agent/harnesses/in_app_sdk.py:2442`, and `mcp/scoping.py:1034` retain in-process read aliases (`search_tickets`, `read_ticket`, `search_knowledge`, `read_doc`) while external `/mcp/docs` exposes consolidated `search`, `create`, `update`. Clarified in `docs/ARCHITECTURE_AND_PRODUCT_SPEC.md:1010`, `Automating-Workflows-and-QA-Gates.md:153`, `Using-AI-Agents-and-Runners.md:159`, and `Workspace-Project-and-Admin-Settings.md:495`. |
| **Nonexistent `deploy/standalone/Caddyfile` reference** | Removed from `docs/SECURITY.md:158` and `Security-Architecture-and-Threat-Model.md:151`. |
| **Migration count drift (`135` vs `136`)** | Updated `Multi-Container-and-5-Network-Architecture.md:30` to `136 Alembic single-head migrations` matching `p6_69_harden_system_settings_and_rls_gucs`. |
| **Line citation fix (`60m`/`5m` ceilings)** | Corrected `message-to-reality-checker.md` citation to `docs/ARCHITECTURE_AND_PRODUCT_SPEC.md` `L991, L1012`. |
| **Proof packet scope & freshness** | Regenerated strictly ticket-scoped `git-diff.patch` (excludes unrelated `drain_cancelled_gate_queue.py` and giant generated `wikiManifest.ts`; includes `docs/FEATURE_COMPARISON.md`), full `make check` (`build-check.txt`) and `pytest -v` (`unit-test-results.txt`) pinned to `0a2496cbc562c1b1d385862d7879be5ee752fa11`, complete `wiki-sync-proof.txt` + `wiki-diff.patch`, and refreshed `changed-files-manifest.txt`. |
| **Screenshot framing & captions** | Fixed `03-*` label (`KANBAN_DB_PASSWORD_FILE (*_FILE DSN)`), replaced misleading `05-config-reference-cols-3-4-dark-mobile.png` with separate `05-config-reference-col-3-default-dark-mobile.png` and `06-config-reference-col-4-desc-dark-mobile.png`, and clamped mobile outline boxes inside `390px` viewport in `annotate.ts`. |

## QA Proof & Visual Artifacts

- `docs/qa/KAN-909/git-diff.patch` - Strictly ticket-scoped diff (`fb53c50c..0a2496cbc`, 128 lines; generated `wikiManifest.ts` documented in `wiki-sync-proof.txt`).
- `docs/qa/KAN-909/wiki-diff.patch` - Full 6-file external wiki diff (`fix/kan909-886-wiki-sync` @ `830f575`) ready for `@integrator` apply & push.
- `docs/qa/KAN-909/wiki-sync-proof.txt` - Sync output (`32` chapters, `184` PNGs), `check_docs_taxonomy` (`0 violations`), and exact integrator push steps.
- `docs/qa/KAN-909/unit-test-results.txt` - `87` tests passed (`73` parity/wiki/taxonomy/media/onboarding + `14` `test_sync_wiki_bundle.py`, `EXIT=0`) pinned to `0a2496cbc562c1b1d385862d7879be5ee752fa11`.
- `docs/qa/KAN-909/build-check.txt` - Full `make check` (all 7 steps incl. `check-migrations --static-only`, `136` migrations) + `pnpm --dir kanban/web build`, both `EXIT=0`.
- `docs/qa/KAN-909/test-results.json` - Ticket-isolated Playwright E2E JSON report (`docs-parity-kan909.spec.ts`, `EXIT=0`).
- `docs/qa/KAN-909/api-specialist-review.md` - `N/A - Documentation & Wiki Sync Ticket`.
- `docs/qa/KAN-909/ui-specialist-review.md` - Docs Center UI review record.
- Recaptured annotated Playwright screenshots (`14` valid PNGs):
  - `docs/qa/KAN-909/screenshots/01-mcp-tools-24-surface1-light-{desktop,tablet-portrait,mobile}.png`
  - `docs/qa/KAN-909/screenshots/02-mcp-tools-24-surface1-dark-{desktop,tablet-portrait,mobile}.png`
  - `docs/qa/KAN-909/screenshots/03-config-reference-secret-files-light-{desktop,tablet-portrait,mobile}.png`
  - `docs/qa/KAN-909/screenshots/04-config-reference-secret-files-dark-{desktop,tablet-portrait,mobile}.png`
  - `docs/qa/KAN-909/screenshots/05-config-reference-col-3-default-dark-mobile.png`
  - `docs/qa/KAN-909/screenshots/06-config-reference-col-4-desc-dark-mobile.png`
