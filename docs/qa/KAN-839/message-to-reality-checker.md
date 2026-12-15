## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `.gitignore` | `L41-L43` | Config (Track `security/openvex.json` via `!/security/openvex.json`) |
| `security/openvex.json` | `L1-L8` | Primary Source (OpenVEX v0.2.0 Baseline) |
| `scripts/ci/run_trivy_gate.py` | `L1-L694` | Primary Source (Trivy & OpenVEX Gate Runner) |
| `.forgejo/workflows/ci.yml` | `L443-L450` | CI Wiring (`docker-build` Trivy Gate Step) |
| `docs/CI.md` | `L29-L46, L121-L132` | Operator & CI Documentation |
| `scripts/tests/test_trivy_gate.py` | `L1-L614` | Unit, Security & Workflow Wiring Tests |

---

# Message to Reality-Checker - KAN-839

## Non-UI Scope Declaration
`N/A - Non-UI Ticket`: `KAN-839` implements an automated Forgejo CI vulnerability gate (`scripts/ci/run_trivy_gate.py`), an OpenVEX v0.2.0 baseline (`security/openvex.json`), `.forgejo/workflows/ci.yml` `docker-build` step wiring, `docs/CI.md` documentation, and unit tests (`scripts/tests/test_trivy_gate.py`). No frontend UI files under `kanban/web/` were modified, so visual browser screenshots are not applicable.

## Architecture & PR-Isolated Trivy Cache Design
1. **OpenVEX v0.2.0 Baseline & Fail-Closed Validator (`security/openvex.json`, `validate_openvex_document`, `validate_openvex_file`):**
   - `security/openvex.json` declares `"@context": "https://openvex.dev/ns/v0.2.0"`, `"author"`, `"timestamp"`, `"version": 1`, and `"statements": []`.
   - `scripts/ci/run_trivy_gate.py` validates `--openvex` offline (`--validate-openvex`) and before every Trivy scan, rejecting any `not_affected` statement missing an explicit `justification` enum (`component_not_present`, `vulnerable_code_not_present`, `vulnerable_code_not_in_execute_path`, `vulnerable_code_cannot_be_controlled_by_adversary`, or `inline_mitigations_already_exist`), non-empty `impact_statement`, or timezone-aware ISO-8601 `timestamp`.
2. **SHA256-Pinned Trivy Lockfile & Container Gate (`run_trivy_gate`, `build_trivy_fs_cmd`, `build_trivy_image_cmd`):**
   - Pure Python 3.12 stdlib runner invoking `ghcr.io/aquasecurity/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36` (`Apache-2.0`) with `--scanners vuln --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1 --vex /workspace/security/openvex.json` and `--security-opt=no-new-privileges:true`.
   - Scans `uv.lock` and `pnpm-lock.yaml` in `fs` mode (never enabling `--scanners secret` over `tests/` fixtures), then scans `kanban:runtime-slim-${GITHUB_SHA}` and `kanban:standalone-${GITHUB_SHA}` in `image` mode. Any non-zero Trivy exit code propagates immediately.
3. **PR-Isolated Cache vs. Trusted-Push `flock` Serialization (`resolve_sandbox_mode`, `_trusted_db_lock`, `_ephemeral_workspace_cache`):**
   - `CI_RUNNER_SANDBOX_MODE=trusted-push` mounts `kanban-ci-trivy-cache:/root/.cache/trivy` and serializes `trivy image --download-db-only` via `flock` on `/locks/trivy-db.lock` (using local `/locks` / `CI_LOCK_DIR` or `kanban-ci-locks:/locks` fallback container), then runs scans with `--skip-db-update`.
   - `CI_RUNNER_SANDBOX_MODE=ephemeral-pr` (and unset local runs) isolates the cache strictly to a temporary workspace directory (`.ci-tmp/trivy-cache-*`) removed on exit and never mounts `kanban-ci-trivy-cache` or `/locks`. Refuses `trusted-push` whenever `GITHUB_EVENT_NAME=pull_request`.
4. **Forgejo `docker-build` Integration (`.forgejo/workflows/ci.yml`, `docs/CI.md`):**
   - Executes `scripts/ci/run_and_log.sh trivy-vuln-gate -- python3 scripts/ci/run_trivy_gate.py --runtime-image "kanban:runtime-slim-${GITHUB_SHA}" --standalone-image "kanban:standalone-${GITHUB_SHA}"` immediately after `SEC-INFRA-006` zero-secrets verification and before `List built images` / `Upload logs to Dash` (`if: always()`).

## Definition of Done Traceability
- [x] **File Existence & Implementation:** `security/openvex.json`, `scripts/ci/run_trivy_gate.py`, `.forgejo/workflows/ci.yml`, and `docs/CI.md` exist and implement lockfile + container `CRITICAL,HIGH` fixable CVE gating with PR cache isolation.
- [x] **Unit Tests Implemented & Passing:** `scripts/tests/test_trivy_gate.py` + `scripts/tests/test_ci_workflow.py` (`31 passed`, `97%` branch+statement coverage on `scripts/ci/run_trivy_gate.py`), plus `scripts/tests`, `tests/deploy/test_sec_infra_006.py`, `tests/deploy/test_sec_infra_007.py`, and `kanban/tests/ci` (`163 passed`, `-W error`) recorded verbatim in `docs/qa/KAN-839/unit-test-results.txt`.
- [x] **Build / Type / Lint Clean:** `make check` (`ruff check`, `ruff format --check`, `mypy` across 1769 files, `lint-imports`, `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, `check-migrations`), `uv run python -m scripts.ci.run_trivy_gate --validate-openvex`, and `actionlint` all exit `0` in `docs/qa/KAN-839/build-check.txt`.
- [x] **Forensic Proof Packet Complete:** `git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `api-specialist-review.md`, `ui-specialist-review.md`, `message-to-reality-checker.md`, and `changed-files-manifest.txt` (`sha256sum -c` verified).
