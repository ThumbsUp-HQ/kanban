# Forensic QA Proof Packet - KAN-902

## Ticket Scope
`KAN-902` (Stage 3): Connecting Coding Agents via MCP, Using AI Agents and Runners, Automating Workflows and QA Gates, MCP Tools and Commands, and How Agent Leases, Workpads, and Secret Scanning Work.
- Worktree: `/home/adamoutler/.gemini/antigravity-cli/worktrees/faad8a44-d47f-4f44-b844-56ba426efd5c/swarm-engine-lead-2fdde4ff`
- Branch: `docs/user-first-overhaul`
- Main Repo Commit Range: `5f61c53ff237c17c841ad8b2e7b7f655b63e9eee..783196cf`

## Dual-Repo Diff Packaging
`docs/qa/KAN-902/git-diff.patch` combines the main repository unified diff (`scripts/sync_wiki_bundle.py`, `kanban/ops/llms_txt.py`, `llms.txt`, `kanban/tests/api/test_llms_txt.py`, `test_wiki_media_audit.py`, `test_check_docs_taxonomy.py`, `test_docs_agent_safety_guide.py`, `wikiManifest.ts`, `21-mcp-lod-tiers-studio.png` removal) with the `thumbs-up-kanban.wiki/` unified diff covering all 5 new prefix-free Stage 3 guides, the 5 deleted legacy Stage 3 files, and `images/21-mcp-lod-tiers-studio.png` removal.

## Verification Summary
- Delivered all 5 prefix-free Stage 3 guides (`Connecting-Coding-Agents-via-MCP.md`, `Using-AI-Agents-and-Runners.md`, `Automating-Workflows-and-QA-Gates.md`, `MCP-Tools-and-Commands.md`, `How-Agent-Leases-and-Secret-Scanning-Work.md`) and removed the 5 replaced legacy Stage 3 filenames.
- Verified all 25 MCP tool schemas (`10` agent + `3` docs + `12` admin), `codex exec -s read-only -` and `agy -p` CLI harness invocations, all `KAN-563` tokens (`KANBAN_REPO_MIRROR_DIR`, `KANBAN_OLLAMA_NUM_CTX`, `provider-num-ctx-input`, `repo_view_image`, `agent_interceptor`), and 100% of required in-app `#anchor` targets.
- Reconciled `kanban/ops/llms_txt.py`, static `llms.txt`, and `kanban/tests/api/test_llms_txt.py` to match the live codebase (`25 low-token MCP tools`, `/docs/automating-workflows-and-qa-gates`).
- Registered `"agents" -> "using-ai-agents-and-runners"` in `_WIKI_SLUG_ALIAS_PAIRS`, added all 5 superseded Stage 3 slugs to `superseded_and_pruned` and asserted all Stage 3 short aliases (`mcp`, `mcp-server`, `mcp-tools`, `agents`, `ai`, `runners`, `workflows`, `qa-gates`, `leases`) in `test_check_docs_taxonomy.py`, and wired `self.test_kan_902_stage3_guides_purges_and_aliases()` into `TestWikiMediaAndLinkAudit.test_bundled_manifest_fallback_all_checks` (`test_wiki_media_audit.py`).
- Observed validation results in `build-check.txt` and `unit-test-results.txt`:
  - `uv run python scripts/sync_wiki_bundle.py`: exit 0
  - `uv run python -m scripts.check_docs_taxonomy`: exit 0 (0 violations)
  - `uv run python -m scripts.check_no_dashes --all`: exit 0 (0 violations)
  - Python DoD suite (`test_wiki_media_audit.py`, `test_docs_agent_safety_guide.py`, `test_llms_txt.py`, `test_check_docs_taxonomy.py`, `test_wiki_bundle_sync.py`): `70 passed in 11.41s`
  - Web DocsCenter suite (`pnpm --dir kanban/web test:unit src/features/docs-center`): `3 passed (3)` files / `158 passed (158)` tests
- Specialist Reviews:
  - UI Specialist Review: N/A - Non-UI Documentation Ticket
  - API Specialist Review: N/A - Non-API Ticket
