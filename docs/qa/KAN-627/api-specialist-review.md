# Backend & CI/Ops Architecture Specialist Review - KAN-627 (`[KB-OPS-MIRROR-TOOLS]`)

- **Ticket:** `KAN-627` (`[KB-OPS-MIRROR-TOOLS] Separate Local Deployment Tooling via Gitignored TOOLS.md & Enforce Zero GitHub Actions on Public Mirror`)
- **Specialist Role:** `backend-architect` (`2c74cee6-9432-490a-8c16-8f111c05876d`, Read-Only Sub-Agent Audit)
- **Verdict:** **APPROVED**
- **Grade:** **A**

---

## 1. Scope & Architectural Boundary Audit

| Target Artifact | Inspected State | Verdict |
| :--- | :--- | :--- |
| `.gitignore` | Declares `/TOOLS.md` and `/.local/` (lines 4-5) under `# Local agent, MCP & out-of-repo deployment tooling` so workstation-specific deployment triggers, mirror helpers, and sensitive operational notes are never staged or committed to `ThumbsUp-HQ/kanban`. | PASS |
| `.dockerignore` | Declares `TOOLS.md` and `.local` (lines 22-23) so Docker BuildKit build contexts exclude local operational tooling and scratch directories across `runtime-slim`, `agent-runner`, `sandbox`, and `standalone` stages. | PASS |
| `AGENTS.md` | Adds a concise `Local-Only Operational & Deployment Tooling (TOOLS.md)` bullet under `## Architecture & Mission` (line 18) referencing optional gitignored `./TOOLS.md` and `/.local/`, explicitly preserving the **Protected Pre-Production `👍kanban` Instance** policy (forbidding deployments against `k.hackedyour.info` / `192.168.1.101` unless explicitly requested by the user). Stays well below the `24,000` UTF-8 byte ceiling (`tests/test_workspace_layout.py`) and contains zero Unicode em-dashes (`U+2014`) or en-dashes (`U+2013`). | PASS |
| `.github/workflows/ci.yml` | Deleted (`file does not exist` verified). Retains `.github/actionlint.yaml` (`self-hosted-runner.labels: [inferrence1]`) so `actionlint` continues to validate `.forgejo/workflows/ci.yml` cleanly while guaranteeing zero GitHub Actions execution on `github.com/ThumbsUp-HQ/kanban`, forks, or accidental UI toggles. | PASS |
| `kanban/tests/ci/test_github_workflows.py` | Implements fail-closed `assert_zero_github_workflows(WORKFLOWS_DIR)` (`test_zero_github_actions_workflows_present`), negative `tmp_path` guard test (`test_negative_github_workflow_detected_by_guard` covering absent dir, empty dir, and prohibited `ci.yml`), `test_actionlint_config_declares_forgejo_runner`, `test_dash_upload_graceful_fallback` (`DASH_TOKEN` / `DASH_ENDPOINT` empty overrides), and `test_zero_private_network_leaks` (RFC 1918 scan across `.github/`). | PASS |
| `scripts/tests/test_ci_workflow.py` | Adds `".local"` to `IGNORED_WALK_DIRS` (line 97) to prevent local `.local/` scratch files from tripping 100% shard-mapping checks; preserves all 13 Forgejo CI job contracts (`FORGEJO_JOB_IDS`, `coverage-gate` >=95%, `docker-push`, `flock` serialization, SHA-pinned actions); adds `test_github_workflows_absent_and_local_tooling_gitignored` verifying `.github/workflows` absence, `.gitignore`, `.dockerignore`, and `AGENTS.md` dash-free contract; updates `test_ci_doc_has_required_sections` to validate `FORGEJO_JOB_IDS`, `GitHub Actions`, and `TOOLS.md`. | PASS |
| `scripts/tests/test_sync_dockerhub_readme.py` | Updates `test_ci_workflows_wire_sync_dockerhub_readme_safely` (lines 105-120) to assert `not GITHUB_WORKFLOW.exists()` while preserving full verification that `.forgejo/workflows/ci.yml` `docker-push` wires `sync_dockerhub_readme.py` safely via `env:` secrets (`DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN`, zero `secrets.` interpolation in `run:`) followed by `Upload logs to Dash`. | PASS |
| `kanban/tests/platform/test_brand_terminology_audit.py` | Adds `"TOOLS.md"` to `DEFAULT_EXCLUDED_PATHS` (line 72) and `".local"` to `ignore_dirs` in `collect_repo_files` (line 254) so workstation-local gitignored operational docs never cause false-positive brand scanner failures during local `make check-parallel` runs. | PASS |
| `docs/CI.md` | Cleanly documents the single-CI self-hosted Forgejo pipeline (`inferrence1`), the code-only public GitHub mirror with zero `.github/workflows/` files and `actions/permissions` disabled, out-of-repo `TOOLS.md` separation, updated `actionlint -config-file .github/actionlint.yaml` invocation, and single-workflow action-pinning instructions. Contains zero `U+2014` or `U+2013` characters. | PASS |

---

## 2. Security & Reliability Invariants Verified

1. **Defense-in-Depth Against Unintended Public GitHub Actions Execution:** Even if repository-level GitHub Actions permissions (`enabled: false`) were ever toggled on GitHub or inherited by a public fork, zero workflow files exist under `.github/workflows/`, and two independent CI test suites (`kanban/tests/ci/test_github_workflows.py` and `scripts/tests/test_ci_workflow.py`) fail closed on any `.github/workflows/*` addition.
2. **Zero Infrastructure / Credential Leakage:** Sensitive or host-specific Jenkins deployment URLs, credentials, and mirror scripts are strictly excluded from Git tracking (`.gitignore`), container build contexts (`.dockerignore`), and public documentation, while `.github/` continues to be scanned for RFC 1918 private network addresses.
3. **Pre-Production Safety Guardrail Preserved:** `AGENTS.md` explicitly binds `./TOOLS.md` usage to the **Protected Pre-Production `👍kanban` Instance** rule so autonomous agents never trigger unrequested deployments against `k.hackedyour.info` / `192.168.1.101`.
4. **ASCII Typography & Documentation Hygiene:** Verified zero `U+2014` or `U+2013` characters across `AGENTS.md` and `docs/CI.md`.

**Final Specialist Determination:** **APPROVED** for `KAN-627` closure and Dual-Gate Reality-Checker verification.
