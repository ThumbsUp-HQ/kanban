# Message to Reality Checker (KAN-587)

## Summary of Changes

Implemented `KAN-587` (`[KB-DOCKERHUB-README-AND-SYNC] Author Docker Hub README (Full docker run + docker compose + Links) & Automate CI Overview Sync`) on branch `feat/KAN-587-dockerhub-readme-sync` from `main` (`c96dba24`):

1. **`deploy/dockerhub/README.md` (`10,173` UTF-8 bytes <= `24,000` limit):**
   - Platform overview (`Apache-2.0`, PostgreSQL 16 + `pgvector` with `FORCE RLS`, 24-tool 3-surface MCP `/mcp/agent`, `/mcp/docs`, `/mcp/admin` with Bearer + OAuth 2.1, Multi-Card Auth + Passkey AAL2, Clean-Room Transition Gates).
   - Full copy-pasteable `docker run -d` command (`--name thumbs-up-kanban`, `--restart unless-stopped`, `-p 8080:8080`, `-v kanban_data:/var/lib/kanban/data`, `KB_PUBLIC_ORIGIN`, `KB_WEBAUTHN_RP_ID`, and Python `urllib.request` `--health-cmd` with zero `curl`).
   - Complete `yaml.safe_load`-valid standalone `docker-compose.yml` snippet + volume summary (`pgdata`, `valkeydata`, `attachments_data`, `git_mirrors_data`, `backups_data`, `imports_data`, `STOR-01..07`) linking to `deploy/compose/docker-compose.yml`.
   - Exact 3-step First-Boot Admin Claim walkthrough (`docker logs` readiness -> `docker exec thumbs-up-kanban cat /run/kanban/setup_token` -> `${KB_PUBLIC_ORIGIN}/setup`).
   - Supported tags/targets (`latest`, `runtime-slim`, `agent-runner`, `sandbox`), ports, `/var/lib/kanban/data/*` layout, encrypted `.kbbak` backup/promotion summary, canonical `KB_*` env table, and 100% absolute `https://github.com/ThumbsUp-HQ/kanban...` links (zero relative links, zero `mermaid` blocks, zero em/en-dashes).
2. **`README.md`:**
   - Replaced stale `adamoutler/dash-dev:latest` references with `thumbs-up-kanban:latest` while preserving all `kanban/tests/test_wiki_bundle_sync.py` assertions.
3. **`scripts/ci/sync_dockerhub_readme.py` + CI Workflows (`.github/workflows/ci.yml`, `.forgejo/workflows/ci.yml`, `docs/CI.md`):**
   - Zero-external-dependency stdlib `urllib.request` script validating `<= 24,000` UTF-8 bytes and `<= 100` char short description locally first, supporting `--dry-run`, authenticating to `POST https://hub.docker.com/v2/users/login/`, and `PATCH`ing `description` + `full_description` with strict timeouts and secret/JWT scrubbing on error.
   - Wired into GitHub `docker-publish` (gated on `steps.check-auth.outputs.configured == 'true'`) and Forgejo `docker-push` (via step `env:` only, placed before `Upload logs to Dash`).

## Evidence Index (`docs/qa/KAN-587/`)

- `unit-test-results.txt`: `44 passed` across `test_sync_dockerhub_readme.py`, `test_ci_workflow.py`, `test_github_workflows.py`, and `test_wiki_bundle_sync.py` with `97%` branch/statement coverage on `scripts/ci/sync_dockerhub_readme.py`.
- `build-check.txt`: `ruff check` clean, `ruff format --check` clean, `mypy` clean (`0` errors across 3 files), `check_no_dashes.py --all` exit `0`, and `sync_dockerhub_readme.py --dry-run` exit `0`.
- `api-specialist-review.md`: API/CI Specialist (`@api-spec-4`) sign-off.
- `git-diff.patch` and `changed-files-manifest.txt`: Full diff and SHA-256 verification manifest against `c96dba24`.
