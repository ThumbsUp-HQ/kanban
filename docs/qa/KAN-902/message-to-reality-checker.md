# Forensic QA Proof Packet - KAN-902

## Ticket Scope
`KAN-902` (Stage 3): Connecting Coding Agents via MCP, Using AI Agents and Runners, Automating Workflows and QA Gates, MCP Tools and Commands, and How Agent Leases, Workpads, and Secret Scanning Work.
- Worktree: `/home/adamoutler/.gemini/antigravity-cli/worktrees/faad8a44-d47f-4f44-b844-56ba426efd5c/swarm-engine-lead-2fdde4ff`
- Branch: `docs/user-first-overhaul`
- Commit: `df0e6b29`

## Verification Summary
- Delivered all 5 prefix-free Stage 3 guides (`Connecting-Coding-Agents-via-MCP.md`, `Using-AI-Agents-and-Runners.md`, `Automating-Workflows-and-QA-Gates.md`, `MCP-Tools-and-Commands.md`, `How-Agent-Leases-and-Secret-Scanning-Work.md`) and purged the 5 replaced legacy Stage 3 filenames.
- Verified all 25 MCP tool schemas (`10` agent + `3` docs + `12` admin), `codex exec -s read-only -` and `agy -p` CLI harness invocations, all `KAN-563` tokens (`KANBAN_REPO_MIRROR_DIR`, `KANBAN_OLLAMA_NUM_CTX`, `provider-num-ctx-input`, `repo_view_image`, `agent_interceptor`), and 100% of required in-app `#anchor` targets.
- Excluded `21-mcp-lod-tiers-studio.png` cleanly across markdown and updated `kanban/tests/docs/test_wiki_media_audit.py` + `kanban/tests/test_docs_agent_safety_guide.py`.
- Approved by `@fact-anchor-verifier` (#30) and `@editorial-critic` (#51).
- Verified with `pytest` (132/132 passed), `make check` (0 violations), and full `pnpm --dir kanban/web test:unit` (348 files / 5,288 tests passed).
