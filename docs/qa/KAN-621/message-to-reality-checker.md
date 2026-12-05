# Message to Reality Checker (KAN-621)

## Summary of Changes

Implemented `KAN-621` (`[KB-README-GETTING-STARTED-LLMS-TXT]`) on branch `feat/KAN-621` from `main` (Non-UI / Non-API documentation and contract-test ticket):

1. **`README.md`:**
   - Updated the top jump-link bar to include `[Getting Started](#getting-started)` while preserving `[Quick Start (60s)](#quick-start-in-60-seconds)`.
   - Wrapped `### Quick Start in 60 Seconds` and `### First-Boot Claim Flow (Zero Default Passwords)` under `## Getting Started` (preserving the exact `docker run` command, `/run/kanban/setup_token`, `/setup` claim steps, and `STOR-01..08` deployment accuracy note).
   - Added `### Point Your Agent at This Page` with a copy-ready prompt for coding agents (`Claude Code`, `OpenAI Codex`, `Gemini CLI / Antigravity`, `Cursor`) targeting `https://github.com/ThumbsUp-HQ/kanban`.
   - Added `### Connect Your Agent via /llms.txt on Your Deployment` documenting `<your-deployment-origin>/llms.txt`, `/llms-full.txt`, `/llms-skills/*.md`, UI locations (**Settings -> MCP Access** and **About -> Agent Instructions (`/llms.txt`)**), and a copy-ready onboarding prompt for `/mcp/agent`, `/mcp/docs`, `/mcp/admin`, `.agents/skills/`, and `AGENTS.md`.
2. **`deploy/dockerhub/README.md` (`12,805` UTF-8 bytes <= `24,000` limit):**
   - Mirrored `## Getting Started` with `### Point Your Agent at This Page` and `### Connect Your Agent via /llms.txt on Your Deployment` before `## Quick Start: \`docker run\``.
   - Obeys all Docker Hub validator constraints: `12,805 / 24,000` UTF-8 bytes, 100% absolute `https://` links, zero `mermaid` blocks, zero `curl` commands, and zero Unicode em/en-dashes.
3. **`scripts/tests/test_sync_dockerhub_readme.py`:**
   - Added `test_both_readmes_getting_started_and_llms_txt_onboarding` verifying both `README.md` and `deploy/dockerhub/README.md` contain `## Getting Started`, `### Point Your Agent at This Page`, `### Connect Your Agent via /llms.txt on Your Deployment`, required onboarding endpoints/paths, and pass `sync_dockerhub_readme.validate_payload`.

## Evidence Index (`docs/qa/KAN-621/`)

- `unit-test-results.txt`: `30 passed in 8.59s` across `scripts/tests/test_sync_dockerhub_readme.py`, `kanban/tests/test_feature_comparison_parity.py`, and `kanban/tests/test_wiki_bundle_sync.py` with `97%` coverage on `scripts/ci/sync_dockerhub_readme.py`.
- `build-check.txt`: `make check` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`) exited `0`.
- `reality-checker-report.md`: Canonical 6-section `# Integration Agent Reality-Based Report` (`Overall Quality Rating: A`, `Production Readiness Assessment: READY`).
- `git-diff.patch` and `changed-files-manifest.txt`: Full diff and SHA-256 verification manifest (`sha256sum -c` verified OK).

Note: `agent/AGENTS.md` (`5,689 <= 24,000` bytes), `README.md` (`417` schemas), and `in_app_sdk.py` reflect the combined `main` wave HEAD (`KAN-620` + `KAN-621` + `KAN-616` + `KAN-619`).
