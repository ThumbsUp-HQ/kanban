# KAN-972 Verification Packet (SEC-CICD-001)

Ticket: `KAN-972` (`[SEC-CICD-001] Restrict trusted-push Runner inferrence1 to main and Fail Closed in with_ci_base.sh`)
Branch: `fix/kan972-drift` (based on `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`)
Environment note: Read-only QA gate environment (verify directly from disk artifacts below; no write or network side effects required).
Visual proof: `screenshots/ = N/A - Non-UI Ticket` (CI/CD infrastructure security ticket; see `docs/qa/KAN-972/ui-specialist-review.md`).
Specialist review note: `docs/qa/KAN-972/api-specialist-review.md` is preserved intact for fresh replacement against merged HEAD.

## First-Step Direct Read List

Read these exact disk-verified files first (line counts measured directly via `wc -l`):

- `docs/qa/KAN-972/primary-source-excerpts.md` (220 lines; 197 checked source lines, `EXCERPT_MISMATCHES=0`)
- `docs/qa/KAN-972/build-check.txt` (54 lines; `make check` 7/7 `STEP_EXIT=0`, `EXIT=0`)
- `docs/qa/KAN-972/unit-test-results.txt` (616 lines; `bash -n` `STEP_EXIT=0`, `shellcheck` `STEP_EXIT=0`, `583 passed` `-v -W error` + `33 passed` `-q -W error` = `616 passed`, `local_parallel_gate.py` `98%` branch coverage, `EXIT=0`)
- `docs/qa/KAN-972/api-specialist-review.md` (33 lines; preserved prior review awaiting fresh replacement against merged HEAD)
- `docs/qa/KAN-972/ui-specialist-review.md` (1 line; `N/A - Non-UI CI/CD Infrastructure Security Ticket`)
- `.github/actionlint.yaml` (5 lines; full file)
- `scripts/ci/with_ci_base.sh` (227 lines; full file)
- `.forgejo/workflows/ci.yml` (843 lines; excerpted in `primary-source-excerpts.md` at L1-L28 and L590-L657)
- `docs/CI.md` (187 lines; updated trigger/runner documentation)
- `scripts/ci/local_parallel_gate.py` (600 lines; shard sync with `ci.yml`)

## Summary of Verified Invariants on `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`

1. **Main-Only `trusted-push` / `inferrence1` / `DASH_TOKEN` Routing (`.forgejo/workflows/ci.yml`, `.github/actionlint.yaml`, `docs/CI.md`):**
   - Preserves `on.push.branches: ["**"]` with zero `tags:` or `tags-ignore:` keys.
   - Restricts `CI_RUNNER_SANDBOX_MODE=trusted-push` (`.forgejo/workflows/ci.yml:15`), `runs-on: ["inferrence1"]`, `DASH_TOKEN` upload steps, and `coverage-gate` (`.forgejo/workflows/ci.yml:661`) strictly to `github.event_name == 'push' && github.ref == 'refs/heads/main'`. Non-`main` pushes and all `pull_request` events route to `["ephemeral-pr-sandbox"]` with `CI_RUNNER_SANDBOX_MODE=ephemeral-pr` and zero `DASH_TOKEN`.
   - Declares `ephemeral-pr-sandbox` alongside `inferrence1` in `.github/actionlint.yaml:1-5`.
   - Scopes `/ci-cov` paths and `docker-build` image tags by `${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}` to prevent cross-run tampering.
2. **Fork-PR SHA-Bound Approval, Trusted `run_and_log.sh` + Gate Execution, and `curl -K` Escaping (`.forgejo/workflows/ci.yml`):**
   - Enforces `format('ci:ok:{0}', github.event.pull_request.head.sha)` and blocks fork PR execution on `synchronize`.
   - `clear-stale-ci-approval` (`.forgejo/workflows/ci.yml:590-657`) runs on `["ephemeral-pr-sandbox"]` with zero `actions/checkout` and no `DASH_TOKEN`, validates `PR_NUMBER`, `HEAD_SHA`, and `FORGEJO_REPO`, rejects control chars in `GH_TOKEN`, escapes `\` and `"` before writing `curl_cfg`, and deletes stale `ci:approved*` / non-current `ci:ok:*` labels.
   - Extracts and executes `run_and_log.sh` (`chmod 0755`), `python_dep_audit.py` (L74-L92), `secret_scan_gate.py` (L465-L480), and `run_trivy_gate.py` (L548-L565) from regex-validated 40-hex `PR_BASE_SHA` under `python3 -I -B`.
3. **Fail-Closed Sandbox Mode and Container Hardening (`scripts/ci/with_ci_base.sh`, `scripts/ci/local_parallel_gate.py`):**
   - Validates `CI_RUNNER_SANDBOX_MODE`, `GITHUB_ACTIONS`, `GITHUB_RUN_ID`, `GITHUB_RUN_ATTEMPT`, `KB_TEST_PGHOST`, `KB_TEST_PGSOCKET_DIR`, `KB_TEST_DB_PREFIX`, `COVERAGE_FILE`, `CI_LOCK_DIR`, and `WORKDIR_PATH` fail-closed.
   - Defaults unknown `CI_RUNNER_SANDBOX_MODE` (and unset mode under CI markers) fail-closed to `_IS_UNTRUSTED_PR=1`; `GITHUB_EVENT_NAME=pull_request` always forces `_IS_UNTRUSTED_PR=1` (`scripts/ci/with_ci_base.sh:65-75`).
   - Removes `|| docker image inspect "${IMAGE_TAG}"` error masking from `_do_build` (`scripts/ci/with_ci_base.sh:91-97`).
   - Isolates untrusted PR image tags via `kanban-ci-base-pr:${LOCK_HASH}-${PR_SCOPE}`, avoids overwriting `/usr/bin/ssh-keygen` by appending to `PATH`, isolates `/ci-cov` and `/locks` mounts under `${WORKDIR_PATH}/.ci-tmp/`, omits `--volumes-from` on untrusted runs, and applies `--read-only`, `--cap-drop=ALL`, `--cap-add=DAC_OVERRIDE` (plus `CHOWN`/`FOWNER` added in follow-up hardening), `--security-opt=no-new-privileges:true`, `--pids-limit=2048`, tmpfs mounts, and anonymous writable `/opt/ci-venv` and `/opt/ci-cache/pnpm-store` volumes (`scripts/ci/with_ci_base.sh:165-227`).
   - Keeps `scripts/ci/local_parallel_gate.py` shard lists synchronized with `.forgejo/workflows/ci.yml`.

## AST-Verified Case-Level Test Mapping

| Case / Category | DoD Requirement Covered | Exact Test Reference (`path::test_function_name`) | AST Line Range |
| :--- | :--- | :--- | :--- |
| Positive / Routing | Main-only `trusted-push`, `inferrence1`, `DASH_TOKEN`, `coverage-gate`, SHA-bound `ci:ok:<sha>`, and `PR_BASE_SHA` gate extraction | `scripts/tests/test_ci_workflow.py::test_forgejo_kan972_main_only_sandbox_sha_approval_and_trusted_gates` | L1103-L1171 |
| Negative / Trigger | Excludes `pull_request_target` trigger | `scripts/tests/test_ci_workflow.py::test_forgejo_triggers_exclude_pull_request_target` | L278-L288 |
| Negative / Secrets | Job-scoped secrets (`DASH_TOKEN` / registry credentials) | `scripts/tests/test_ci_workflow.py::test_forgejo_secrets_are_scoped_to_their_jobs` | L305-L319 |
| Positive / Fan-In | `coverage-gate` and `docker-push` fan-in integrity | `scripts/tests/test_ci_workflow.py::test_forgejo_coverage_gate_and_docker_push_fanin` | L322-L390 |
| Positive / Logs | Dash upload runs `always()` as last step | `scripts/tests/test_ci_workflow.py::test_forgejo_dash_upload_runs_always_as_last_step` | L470-L490 |
| Positive / Volumes | Shared lock and coverage volumes declared | `scripts/tests/test_ci_workflow.py::test_ci_scripts_declare_shared_lock_and_cov_volumes` | L621-L632 |
| Negative / Fail-Closed | Unknown `CI_RUNNER_SANDBOX_MODE` defaults to `ephemeral-pr` | `scripts/tests/test_with_ci_base.py::test_unknown_sandbox_mode_fails_closed_to_ephemeral_pr` | L75-L95 |
| Negative / Fail-Closed | Unset `CI_RUNNER_SANDBOX_MODE` in CI defaults to `ephemeral-pr` | `scripts/tests/test_with_ci_base.py::test_unset_sandbox_mode_in_ci_fails_closed_to_ephemeral_pr` | L98-L120 |
| Boundary / Override | `GITHUB_EVENT_NAME=pull_request` overrides `trusted-push` | `scripts/tests/test_with_ci_base.py::test_pull_request_overrides_trusted_push_mode` | L123-L144 |
| Boundary / Isolation | Distinct untrusted PR runs do not share image tag | `scripts/tests/test_with_ci_base.py::test_distinct_untrusted_pr_runs_do_not_share_image_tag` | L147-L176 |
| Negative / Error Masking | `_do_build` does not mask `docker build` failure | `scripts/tests/test_with_ci_base.py::test_do_build_does_not_mask_docker_build_failure` | L179-L195 |
| Negative / Injection | Rejects unsafe env vars fail-closed | `scripts/tests/test_with_ci_base.py::test_rejects_unsafe_env_vars_fail_closed` | L218-L240 |
| Positive / Hardening | Container hardening flags and no `/usr/bin/ssh-keygen` overwrite | `scripts/tests/test_with_ci_base.py::test_container_hardening_flags_and_no_ssh_keygen_overwrite` | L243-L294 |
| Boundary / Concurrency | Concurrent same-PR run builds once under local `flock` | `scripts/tests/test_with_ci_base.py::test_concurrent_same_pr_run_builds_once_under_local_flock` | L297-L326 |
| Positive / SEC-INFRA-007 | Trusted-push flow and permissions | `tests/deploy/test_sec_infra_007.py::test_sec_infra_007_trusted_push_flow_and_permissions` | L58-L97 |
| Negative / SEC-INFRA-007 | Untrusted PR isolated and blocked from shared volumes | `tests/deploy/test_sec_infra_007.py::test_sec_infra_007_isolates_untrusted_pr_and_blocks_shared_volumes` | L103-L160 |
| Boundary / SEC-INFRA-007 | Local non-CI invocation compatibility | `tests/deploy/test_sec_infra_007.py::test_sec_infra_007_local_non_ci_invocation_compatibility` | L166-L184 |
| Negative / SEC-INFRA-007 | Rejects malicious CI metadata injection | `tests/deploy/test_sec_infra_007.py::test_sec_infra_007_rejects_malicious_ci_metadata_injection` | L190-L211 |
| Positive / Trivy | `trusted-push` shared cache + `flock` | `scripts/tests/test_trivy_gate.py::test_run_trivy_gate_trusted_push_mounts_shared_cache_and_uses_flock` | L220-L274 |
| Positive / Trivy | Workflow and CI docs wire Trivy before Dash upload | `scripts/tests/test_trivy_gate.py::test_forgejo_workflow_and_ci_docs_wire_trivy_gate_before_dash_upload` | L797-L828 |
| Boundary / Trivy | Image pin, symlinks, `PR_BASE_SHA`, and lock timeout | `scripts/tests/test_trivy_gate.py::test_trivy_image_pin_ci_override_symlinks_pr_base_ref_and_lock_timeout` | L913-L1032 |

## Verification Proof Summary

- **`docs/qa/KAN-972/unit-test-results.txt`:** `bash -n scripts/ci/with_ci_base.sh` (`STEP_EXIT=0`), `shellcheck:v0.9.0` (`STEP_EXIT=0`), `KB_TEST_SKIP_PG_CHECK=1 uv run pytest tests/deploy --ignore=tests/deploy/test_standalone_container.py scripts/tests --ignore=scripts/tests/test_workout_companions_security.py kanban/tests/ci --ignore=kanban/tests/ci/test_secret_scan_gate.py -v -W error --cov=scripts.ci.local_parallel_gate --cov-branch --cov-report=term-missing` (`583 passed in 59.13s`, `scripts/ci/local_parallel_gate.py` `98%` branch coverage, `STEP_EXIT=0`), and `KB_TEST_SKIP_PG_CHECK=1 uv run pytest kanban/tests/ci/test_secret_scan_gate.py -q -W error` (`33 passed in 2.84s`, `STEP_EXIT=0`; run with `-q` so synthetic parametrized token IDs do not trip `secret_scan_gate.py --staged`). Total: `616 passed`, literal `EXIT=0`. Note: `tests/deploy/test_standalone_container.py` requires a live standalone container and `scripts/tests/test_workout_companions_security.py` requires a live Postgres DB (run in CI `py-kanban-api` shard, excluded from `py-unit-fast` in both `ci.yml` and `local_parallel_gate.py`).
- **`docs/qa/KAN-972/build-check.txt`:** Full `make check` 7/7 steps (`ruff check .`, `ruff format --check .` on `5102` files, `mypy` on `1963` source files, `lint-imports` `2 kept, 0 broken`, `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, `database.migrations.cli check-migrations --static-only` on `139` migrations with single head `p6_72_customizable_rework_breaker_bounds`), all `STEP_EXIT=0` and literal `EXIT=0`.
- **`actionlint` note:** Running `rhysd/actionlint` reports a pre-existing `SC2174` warning on `ci.yml:753` (`mkdir -p -m 0700`) and `release.yml:570` introduced by unrelated commit `3d2dfb6f0`, outside KAN-972 scope; left untouched.
- **`docs/qa/KAN-972/git-diff.patch`:** Scoped diff for all 9 KAN-972 files across `047e3fcd9..HEAD` (`2249` lines).
- **`docs/qa/KAN-972/changed-files-manifest.txt`:** SHA-256 manifest of all 9 KAN-972 source/test/doc files plus all 7 QA packet files (`16` entries, verified via `sha256sum -c`, `0 FAILED`).
