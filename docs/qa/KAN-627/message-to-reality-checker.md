# Verification Packet: KAN-627 - Gitignored TOOLS.md Separation & Zero GitHub Actions Enforcement

## Summary of Changes
1. **Out-of-Repo Tooling Isolation (`.gitignore`, `.dockerignore`, `AGENTS.md`):**
   - Excluded `/TOOLS.md` and `/.local/` in `.gitignore` and `TOOLS.md` + `.local` in `.dockerignore` so workstation-specific deployment triggers, credentials, and mirror scripts never enter Git tracking or Docker build contexts.
   - Added a concise `Local-Only Operational & Deployment Tooling (TOOLS.md)` bullet in `AGENTS.md` instructing agents to read optional gitignored `./TOOLS.md` when present locally while strictly enforcing the **Protected Pre-Production `👍kanban` Instance** policy (`k.hackedyour.info` / `192.168.1.101`).
   - Added `"TOOLS.md"` to `DEFAULT_EXCLUDED_PATHS` and `".local"` to `ignore_dirs` in `kanban/tests/platform/test_brand_terminology_audit.py` plus `".local"` in `IGNORED_WALK_DIRS` in `scripts/tests/test_ci_workflow.py` so local gitignored files never cause false-positive scanner failures.
2. **In-Tree Elimination & Prohibition of GitHub Actions (`.github/workflows/ci.yml`, `docs/CI.md`, CI Contract Tests):**
   - Deleted `.github/workflows/ci.yml` (retaining `.github/actionlint.yaml` for `inferrence1` runner label validation).
   - Updated `kanban/tests/ci/test_github_workflows.py`, `scripts/tests/test_ci_workflow.py`, `scripts/tests/test_sync_dockerhub_readme.py`, and `docs/CI.md` to fail closed if any `.github/workflows/*` file is ever added, while keeping all 13 Forgejo CI job contracts, Dash log upload fallback checks, and RFC 1918 private IP scans intact.

## Verification Evidence
- **Unit & CI Contract Suites (`docs/qa/KAN-627/unit-test-results.txt`):** `54 passed` (`0` failures) across `kanban/tests/ci/test_github_workflows.py`, `scripts/tests/test_ci_workflow.py`, `scripts/tests/test_sync_dockerhub_readme.py`, `kanban/tests/platform/test_brand_terminology_audit.py`, and `tests/test_workspace_layout.py`, achieving **`98%` aggregate coverage** (`97% - 99%` across every touched module, exceeding the `>=95%` mandate).
- **Lint, Format, Mypy, Layer Contracts, Dash Hygiene & Migrations (`docs/qa/KAN-627/build-or-typecheck.txt`):** `make check` (`ruff check .`, `ruff format --check .`, `mypy` across `1509` source files, `lint-imports` `2 kept, 0 broken`, `check_no_dashes --all`, `check-migrations --static-only`) + explicit `check_no_dashes AGENTS.md docs/CI.md` all exited `0`.
- **Visual Proof:** `N/A - Non-UI Ticket` (confirmed in `docs/qa/KAN-627/ui-specialist-review.md`).
- **Specialist Approvals:** Unconditional `APPROVED` in both `docs/qa/KAN-627/api-specialist-review.md` (`backend-architect`) and `docs/qa/KAN-627/ui-specialist-review.md` (`ux-architect`).
