## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `.forgejo/workflows/ci.yml` | `L5-L458` | Primary Source |
| `scripts/ci/with_ci_base.sh` | `L4-L31, L43-L65, L74-L80, L116-L123, L128-L153` | Primary Source |
| `scripts/tests/test_ci_workflow.py` | `L208-L223, L228-L239` | Test |
| `tests/deploy/test_sec_infra_007.py` | `L1-L199` | Test |

---

# Forensic Verification Proof Packet: KAN-696 (SEC-INFRA-007)

## Summary of Remediation
Hardened `.forgejo/workflows/ci.yml`, `scripts/ci/with_ci_base.sh`, and `scripts/tests/test_ci_workflow.py` to close CWE-829 (`SEC-INFRA-007`) so untrusted `pull_request` workflows can never execute on `[inferrence1]`, overwrite mutable `kanban-ci-base:latest`, poison shared cache volumes (`kanban-ci-cov`, `kanban-ci-locks`), or escalate repository token permissions:

1. **Minimal Least-Privilege Token & Isolated PR Runners (`.forgejo/workflows/ci.yml`):**
   - Added top-level `permissions: { contents: read }` (lines 7-8) and propagated explicit context env vars `GITHUB_EVENT_NAME` and `CI_RUNNER_SANDBOX_MODE` (lines 10-12).
   - Isolated all 11 T0 jobs (`lint-type` through `docker-build`) via conditional runner routing `runs-on: ${{ github.event_name == 'pull_request' && fromJSON('["ephemeral-pr-sandbox"]') || fromJSON('["inferrence1"]') }}` so `pull_request` jobs never execute on `[inferrence1]`.
   - Added maintainer/fork approval gating (`if: github.event_name == 'push' || (github.event_name == 'pull_request' && (github.event.pull_request.head.repo.full_name == github.repository || contains(github.event.pull_request.labels.*.name, 'ci:approved')))`) on all 11 T0 jobs, and restricted `coverage-gate` (`if: github.event_name == 'push'`) alongside `docker-push` (`if: github.ref == 'refs/heads/main' && github.event_name == 'push'`) strictly to trusted `push` runs on `[inferrence1]`.
2. **Eliminated Mutable `:latest` Tag, Host `--volumes-from`, & Shared Volume Poisoning (`scripts/ci/with_ci_base.sh`):**
   - Removed `-t "kanban-ci-base:latest"` from `_do_build()` (`with_ci_base.sh` lines 31-39) and pinned `_build_ci_base_locked()` exclusively to `LOCK_IMAGE="python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"` (line 63).
   - Added fail-closed metadata character validation (`_SAFE_TOKEN_RE='^[A-Za-z0-9_.-]*$'`, lines 9-15) rejecting unsafe `GITHUB_SHA`, `CI_JOB_NAME`, or `GITHUB_EVENT_NAME` injection attempts with exit code `2`.
   - Enforced `pull_request` / `ephemeral-pr` isolation (`_IS_UNTRUSTED_PR=1`, lines 17-26, 42-50, 102-140): isolated PR image tag `kanban-ci-base-pr:${LOCK_HASH}`, ephemeral per-run `${WORKDIR_PATH}/.ci-tmp/{cov,locks}` mounts instead of `kanban-ci-cov`/`kanban-ci-locks`, disabled `--volumes-from "${CID}"` in PR mode, and applied `--security-opt=no-new-privileges:true`.
3. **Aligned `scripts/tests/test_ci_workflow.py` (`SEC-INFRA-007` Parity):**
   - Updated `test_forgejo_jobs_t0_fanout_and_unique_job_names` and `test_forgejo_enforces_minimal_read_permissions` (`scripts/tests/test_ci_workflow.py` lines 208-235) to verify `permissions: { contents: read }` and `[ephemeral-pr-sandbox]`/`[inferrence1]` routing.

## Mapping of Ticket Requirements & Test Proof

| Requirement | Implementation Reference | Automated Proof |
| :--- | :--- | :--- |
| Top-level `permissions: { contents: read }` | `.forgejo/workflows/ci.yml` lines 7-8 | `tests/deploy/test_sec_infra_007.py::test_sec_infra_007_trusted_push_flow_and_permissions`, `scripts/tests/test_ci_workflow.py::test_forgejo_enforces_minimal_read_permissions` |
| Ephemeral PR runner + fork/`ci:approved` gate (no PRs on `inferrence1`) | `.forgejo/workflows/ci.yml` lines 10-480 | `tests/deploy/test_sec_infra_007.py::test_sec_infra_007_isolates_untrusted_pr_and_blocks_shared_volumes` |
| Remove `kanban-ci-base:latest` + shared PR volume / `--volumes-from` isolation | `scripts/ci/with_ci_base.sh` lines 17-140 | `tests/deploy/test_sec_infra_007.py::test_sec_infra_007_trusted_push_flow_and_permissions`, `test_sec_infra_007_isolates_untrusted_pr_and_blocks_shared_volumes` |
| Non-CI local compatibility + malicious CI metadata rejection | `scripts/ci/with_ci_base.sh` lines 9-15 | `tests/deploy/test_sec_infra_007.py::test_sec_infra_007_local_non_ci_invocation_compatibility`, `test_sec_infra_007_rejects_malicious_ci_metadata_injection` |

## Verification Metrics (`docs/qa/KAN-696/unit-test-results.txt` & `docs/qa/KAN-696/build-check.txt`)
- Deploy, CI Workflow & Coverage Suite (`tests/deploy/test_sec_infra_007.py`, `tests/deploy/test_sec_infra_006.py`, `scripts/tests/test_ci_workflow.py`, `-W error`): **30 passed** (0 warnings; **100%** statement+branch coverage on `tests/deploy/test_sec_infra_007.py`).
- Required KAN-696 + Storage Contracts Suite (`-W error`): **15 passed** (`tests/deploy/test_sec_infra_007.py` + `kanban/tests/contracts/test_storage_and_url_contracts.py`, 0 warnings).
- Static Gates (`docs/qa/KAN-696/build-check.txt` / `docs/qa/KAN-696/build-or-typecheck.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`, `python -m scripts.check_compose_networks`, and `python -m scripts.check_docs_taxonomy` all exited 0.
- `docs/qa/KAN-696/changed-files-manifest.txt`: verified via `sha256sum -c` (0 mismatches).
