# Message to Reality Checker (`KAN-620`)

- **Ticket:** `KAN-620` (`[KB-UNIFY-AGENTS-CLAUDE-MANIFESTS]`)
- **Scope Classification:** Non-UI / Non-API Ticket (Documentation, Packaging Metadata, Symlink Layout, and Contract Tests only; zero UI or HTTP/MCP API surface changes).
- **Evidence Packet Location:** `docs/qa/KAN-620/`
  - `unit-test-results.txt`: Output of `uv run pytest tests/test_workspace_layout.py scripts/tests/test_custom_agent_manifests.py kanban/tests/contracts/test_storage_and_url_contracts.py -q` (34 passed).
  - `build-check.txt`: Full output of `make check` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`).
  - `symlink-and-size-proof.txt`: Verified regular-file `AGENTS.md` (`<= 24,000` UTF-8 bytes), relative POSIX symlink `CLAUDE.md -> AGENTS.md`, absence of `GEMINI.md` across root and all 4 modules (`agent`, `database`, `kanban`, `mcp`), and presence of `docs/AGENT_RUNTIME_REFERENCE.md`.
  - `git-diff.patch`: Full diff `main..HEAD` on branch `feat/KAN-620`.
  - `changed-files-manifest.txt`: `sha256sum` manifest covering all changed files and QA artifacts.

Note: `agent/AGENTS.md` (`5,689 <= 24,000` bytes), `README.md` (`417` schemas), and `in_app_sdk.py` reflect the combined `main` wave HEAD (`KAN-620` + `KAN-621` + `KAN-616` + `KAN-619`).
