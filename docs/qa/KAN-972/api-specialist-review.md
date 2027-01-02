# API & CI/CD Security Architecture Specialist Review - KAN-972

**Ticket:** KAN-972 (`[SEC-CICD-001]` Restrict `trusted-push` Runner `inferrence1` to `main` and Fail Closed in `with_ci_base.sh`)
**Reviewer:** backend-architect (Native Custom Subagent)
**Reviewed Code Commit:** `7a913ef76` (Note: the immediately following chore(qa) commit modifies ONLY docs/qa/* proof files and zero production/test files; verified via git diff --stat 7a913ef76..HEAD -- ':!docs/qa/' being empty.)
**Verdict: APPROVED**

## Executive Summary

All `[SEC-CICD-001]` requirements and Round-2 (`#c4`) findings are cleanly resolved. Privileged `trusted-push` execution, `runs-on: ["inferrence1"]`, `DASH_TOKEN` log uploads, and `coverage-gate` (`kanban-ci-cov` shared volume access) are strictly confined to `push` events on `refs/heads/main`. All 12 PR-routable jobs gate their `Upload logs to Dash` step (`DASH_TOKEN`) behind `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'`. Non-`main` pushes and `pull_request` runs route to `["ephemeral-pr-sandbox"]`, extract both `run_and_log.sh` and Python security gates from regex-validated `PR_BASE_SHA` under `python3 -I -B`, enforce SHA-bound `ci:ok:<head.sha>` fork approvals with `synchronize` label revocation, and execute inside fail-closed, capability-restricted, read-only `with_ci_base.sh` containers. Both `SC2174` `actionlint` warnings in `.forgejo/workflows/ci.yml:754` and `.forgejo/workflows/release.yml:571` are resolved, so SHA-pinned `actionlint` exits `0` with zero warnings.

## Complete Secret & `DASH_TOKEN` Scoping Table (`.forgejo/workflows/ci.yml`)

| Job | PR-Routable? | Runner Routing | Job `if:` Guard | Secrets Referenced | Step-Level Secret Guard |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `lint-type` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L45) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L42) |
| `license-gate` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L113) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L110) |
| `py-unit-fast` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L164) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L161) |
| `web-check-build` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L194) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L191) |
| `web-unit` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L223) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L220) |
| `py-db-tests` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L268) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L265) |
| `py-kanban-api` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L317) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L314) |
| `py-kanban-core` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L369) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L366) |
| `stride-security-gate` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L410) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L407) |
| `perf-budgets` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L447) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L444) |
| `secret-history-gate` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L497) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L494) |
| `docker-build` | Yes | `main` push -> `inferrence1`; else `ephemeral-pr-sandbox` | `push` or same-repo PR or non-`synchronize` `ci:ok:<head.sha>` | `DASH_TOKEN` (L587) | `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'` (L584) |
| `clear-stale-ci-approval` | Yes (`synchronize`) | `["ephemeral-pr-sandbox"]` only | All `pull_request` `synchronize` events (not only fork PRs); zero `actions/checkout` | `GH_TOKEN: ${{ github.token }}` (`ci.yml:604`; REST label cleanup, no `DASH_TOKEN`) | Token validated for zero control chars; escaped before `0600` `curl_cfg` |
| `coverage-gate` | No | `["inferrence1"]` only | `github.event_name == 'push' && github.ref == 'refs/heads/main'` (L663) | `SONAR_TOKEN` (L700), `DASH_TOKEN` (L719) | Job-level main-push gate; `SONAR_TOKEN` also step-guarded (L697) |
| `docker-push` | No | `["inferrence1"]` only | `github.ref == 'refs/heads/main' && github.event_name == 'push'` (L724) | `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN`, `DOCKERHUB_README_TOKEN`, `COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD`, `DASH_TOKEN` (L763-L842) | Job-level main-push gate |

## Requirement-by-Requirement Verification

1. **Main-Only `trusted-push`, `inferrence1`, `DASH_TOKEN` & `coverage-gate` Routing (`.forgejo/workflows/ci.yml:1-47, 583-589, 661-843`, `.github/actionlint.yaml:1-5`, `docs/CI.md`) - PASS**
   - Preserves `on.push.branches: ["**"]` with zero `tags:` or `tags-ignore:` keys.
   - Restricts `CI_RUNNER_SANDBOX_MODE=trusted-push` (`ci.yml:15`), `runs-on: ["inferrence1"]`, all `DASH_TOKEN` upload steps (including `docker-build` at `ci.yml:583-588`), `coverage-gate` (`ci.yml:661-720`), and `docker-push` (`ci.yml:722-843`) strictly to `refs/heads/main` pushes.
   - Scopes `/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}` paths and `docker-build` image tags per run attempt.

2. **SHA-Bound Fork PR Approval, `clear-stale-ci-approval` & Trusted `PR_BASE_SHA` Gate Extraction (`.forgejo/workflows/ci.yml:74-103, 465-491, 548-577, 590-659`) - PASS**
   - Enforces `format('ci:ok:{0}', github.event.pull_request.head.sha)` and blocks fork PR execution on `synchronize`.
   - `clear-stale-ci-approval` runs on `["ephemeral-pr-sandbox"]` without `actions/checkout` or `DASH_TOKEN`, rejects control chars in `GH_TOKEN`, escapes `\` and `"` before writing `0600` `curl_cfg`, and deletes stale `ci:approved*` / non-current `ci:ok:*` labels.
   - All three `pull_request` security gates (`python_dep_audit.py`, `secret_scan_gate.py`, `run_trivy_gate.py`) regex-validate 40-hex `PR_BASE_SHA` and execute `"${TRUSTED_DIR}/scripts/ci/run_and_log.sh"` with `python3 -I -B`.

3. **Fail-Closed Sandbox Selection & Container Isolation (`scripts/ci/with_ci_base.sh:1-227`) - PASS**
   - Validates CI metadata and path variables against strict allowlist regexes (`L10-L63`) and defaults `_IS_UNTRUSTED_PR=1` fail-closed (`L65-L75`) whenever `GITHUB_EVENT_NAME=pull_request` or `CI_RUNNER_SANDBOX_MODE` is unknown/unset in CI.
   - Removes `|| docker image inspect "${IMAGE_TAG}"` error masking (`_do_build`, `L91-L97`), scopes untrusted PR image tags to `kanban-ci-base-pr:${LOCK_HASH}-${PR_SCOPE}` (`L77-L82`), isolates untrusted `/ci-cov` and `/locks` mounts under `${WORKDIR_PATH}/.ci-tmp/`, omits `--volumes-from` on untrusted runs, and applies `--read-only`, `--cap-drop=ALL`, `--cap-add=DAC_OVERRIDE` (`+CHOWN`/`FOWNER`), `--security-opt=no-new-privileges:true`, `--pids-limit=2048`, tmpfs mounts, anonymous writable `/opt/ci-venv` and `/opt/ci-cache/pnpm-store` volumes, and `PATH` appending (`L165-L227`).

4. **`SC2174` Workflow Hardening & Static Checks (`.forgejo/workflows/ci.yml:751-755`, `.forgejo/workflows/release.yml:568-572`) - PASS**
   - Replaced `mkdir -p -m 0700 -- "${DOCKER_CONFIG}"` with `mkdir -p -- "${DOCKER_CONFIG}"` followed by the existing `chmod 0700 -- "${DOCKER_CONFIG}"` in both `ci.yml:754` and `release.yml:571`.
   - `docs/qa/KAN-972/build-check.txt`: `bash -n`, `shellcheck:v0.9.0`, SHA-pinned `actionlint` (zero warnings on both `ci.yml` and `release.yml`), and full `make check` (7/7) all exited `0`.
   - `docs/qa/KAN-972/unit-test-results.txt`: all 5 modified test files (`kanban/tests/ci/test_github_workflows.py`, `scripts/tests/test_with_ci_base.py`, `scripts/tests/test_ci_workflow.py`, `tests/deploy/test_sec_infra_007.py`, `scripts/tests/test_trivy_gate.py`) ran with `pytest --noconftest -v -W error` (`EXIT=0`).
