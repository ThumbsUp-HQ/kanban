# KAN-972 Verification Packet (SEC-CICD-001, Round 2)

Ticket: `KAN-972` (`[SEC-CICD-001] Restrict trusted-push Runner inferrence1 to main and Fail Closed in with_ci_base.sh`)
Branch: `fix/kan972-r2` (based on `dc2af21eb0113e0df62b5039006bd247cb7df520`)
Environment note: Read-only QA gate environment (verify directly from disk artifacts below; no write or network side effects required).
Visual proof: `screenshots/ = N/A - Non-UI Ticket` (CI/CD infrastructure security ticket; see `docs/qa/KAN-972/ui-specialist-review.md`).
Specialist review note: `docs/qa/KAN-972/api-specialist-review.md` is a substantive draft with `<MERGED_SHA>` placeholder awaiting final merge stamp; includes complete per-job secret and `DASH_TOKEN` scoping table across all 15 `.forgejo/workflows/ci.yml` jobs.

## First-Step Direct Read List

Read these exact disk-verified files first (line counts measured directly via `wc -l`):

- `docs/qa/KAN-972/primary-source-excerpts.md` (251 lines; 216 checked source lines, `EXCERPT_MISMATCHES=0`)
- `docs/qa/KAN-972/build-check.txt` (60 lines; `bash -n`, `shellcheck:v0.9.0`, SHA-pinned `actionlint` zero warnings on `ci.yml` and `release.yml`, and `make check` 7/7 all `STEP_EXIT=0`, `EXIT=0`)
- `docs/qa/KAN-972/unit-test-results.txt` (87 lines; all 5 modified test files via `pytest --noconftest -v -W error`, `74 passed in 4.87s`, `EXIT=0`)
- `docs/qa/KAN-972/api-specialist-review.md` (51 lines; complete secret & `DASH_TOKEN` scoping table + Round-2/Round-3 verification, `<MERGED_SHA>` placeholder)
- `docs/qa/KAN-972/ui-specialist-review.md` (1 line; `N/A - Non-UI CI/CD Infrastructure Security Ticket`)
- `docs/qa/KAN-972/git-diff.patch` (2775 lines; diff against `d017d4688` including `445fdafc2` and `docs/CI.md` updates, blob headers `776a94aa9` / `f1a7828a7`, `STALE_MKDIR=0`)
- `docs/qa/KAN-972/manifest-verify.txt` (created last; `FAILED_COUNT=0`, `SHA256SUM_EXIT=0`)
- `docs/CI.md` (187 lines; updated `11` release jobs, `docker-push` digest-verify-promote flow, and run-scoped `/ci-cov` path)
- `.github/actionlint.yaml` (5 lines; full file)
- `scripts/ci/with_ci_base.sh` (227 lines; full file)
- `.forgejo/workflows/ci.yml` (843 lines; key sections excerpted in `primary-source-excerpts.md`)
- `.forgejo/workflows/release.yml` (771 lines; `SC2174` fix at L568-L572 excerpted in `primary-source-excerpts.md`)

## Round-2 (`#c4`) Fixes Verified

1. **`SC2174` `actionlint` warnings eliminated (`.forgejo/workflows/ci.yml:751-755`, `.forgejo/workflows/release.yml:568-572`):**
   - Replaced `mkdir -p -m 0700 -- "${DOCKER_CONFIG}"` with `mkdir -p -- "${DOCKER_CONFIG}"` followed by the existing `chmod 0700 -- "${DOCKER_CONFIG}"` in both workflows.
   - SHA-pinned `rhysd/actionlint@sha256:887a259a5a534f3c4f36cb02dca341673c6089431057242cdc931e9f133147e9` exits `0` with zero warnings on both `.forgejo/workflows/ci.yml` and `.forgejo/workflows/release.yml`.
2. **`DASH_TOKEN` & Secret Scoping Audit Across All 15 `ci.yml` Jobs:**
   - All 12 PR-routable jobs (`lint-type`, `license-gate`, `py-unit-fast`, `web-check-build`, `web-unit`, `py-db-tests`, `py-kanban-api`, `py-kanban-core`, `stride-security-gate`, `perf-budgets`, `secret-history-gate`, and `docker-build` at L583-L588) step-scope `DASH_TOKEN` strictly inside `Upload logs to Dash` with `if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'`. Untrusted PR runs cannot execute that step or receive `DASH_TOKEN`.
   - `clear-stale-ci-approval` (L590-L659) runs on `["ephemeral-pr-sandbox"]` on all `pull_request` `synchronize` events with zero `actions/checkout`, zero `DASH_TOKEN`, and `GH_TOKEN: ${{ github.token }}` (L604).
   - `coverage-gate` (L663) and `docker-push` (L724) are job-level gated to `github.event_name == 'push' && github.ref == 'refs/heads/main'` on `["inferrence1"]`.
   - Full per-job table is in `docs/qa/KAN-972/api-specialist-review.md`.
3. **All 5 Modified Test Files Executed (`docs/qa/KAN-972/unit-test-results.txt`):**
   - Command: `uv run pytest --noconftest -v -W error kanban/tests/ci/test_github_workflows.py scripts/tests/test_with_ci_base.py scripts/tests/test_ci_workflow.py tests/deploy/test_sec_infra_007.py scripts/tests/test_trivy_gate.py`
   - Result: `74 passed in 4.87s`, literal `EXIT=0`.
   - Disclosure: `--noconftest` is passed to bypass the repo root Postgres readiness hook for pure CI/workflow unit tests that require zero database connection.

## AST-Verified Case-Level Test Mapping

| Case / Category | DoD Requirement Covered | Exact Test Reference (`path::test_function_name`) | AST Line Range |
| :--- | :--- | :--- | :--- |
| Positive / Runner Config | `.github/actionlint.yaml` declares Forgejo runner | `kanban/tests/ci/test_github_workflows.py::test_actionlint_config_declares_forgejo_runner` | L128-L134 |
| Positive / Fallback | `upload_dash_log.sh` skips cleanly without `DASH_TOKEN` | `kanban/tests/ci/test_github_workflows.py::test_dash_upload_graceful_fallback` | L214-L240 |
| Negative / Triggers | Excludes `pull_request_target` trigger | `scripts/tests/test_ci_workflow.py::test_forgejo_triggers_exclude_pull_request_target` | L278-L288 |
| Negative / Action Pins | Every `uses:` pinned to full commit SHA | `scripts/tests/test_ci_workflow.py::test_forgejo_every_uses_is_pinned_to_a_full_commit_sha` | L291-L302 |
| Negative / Secrets | Job-scoped secrets (`DASH_TOKEN`, `SONAR_TOKEN`, registry/cosign) | `scripts/tests/test_ci_workflow.py::test_forgejo_secrets_are_scoped_to_their_jobs` | L305-L319 |
| Positive / Fan-In | `coverage-gate` and `docker-push` fan-in integrity | `scripts/tests/test_ci_workflow.py::test_forgejo_coverage_gate_and_docker_push_fanin` | L322-L390 |
| Positive / Logs | Dash upload runs `always()` as last step | `scripts/tests/test_ci_workflow.py::test_forgejo_dash_upload_runs_always_as_last_step` | L470-L490 |
| Positive / Volumes | Shared lock and coverage volumes declared | `scripts/tests/test_ci_workflow.py::test_ci_scripts_declare_shared_lock_and_cov_volumes` | L621-L632 |
| Positive / KAN-972 | Main-only `trusted-push`, `inferrence1`, `DASH_TOKEN`, `coverage-gate`, SHA-bound `ci:ok:<sha>`, and `PR_BASE_SHA` gate extraction | `scripts/tests/test_ci_workflow.py::test_forgejo_kan972_main_only_sandbox_sha_approval_and_trusted_gates` | L1103-L1171 |
| Negative / Fail-Closed | Unknown `CI_RUNNER_SANDBOX_MODE` defaults to `ephemeral-pr` | `scripts/tests/test_with_ci_base.py::test_unknown_sandbox_mode_fails_closed_to_ephemeral_pr` | L75-L95 |
| Negative / Fail-Closed | Unset `CI_RUNNER_SANDBOX_MODE` in CI defaults to `ephemeral-pr` | `scripts/tests/test_with_ci_base.py::test_unset_sandbox_mode_in_ci_fails_closed_to_ephemeral_pr` | L98-L120 |
| Boundary / Override | `GITHUB_EVENT_NAME=pull_request` overrides `trusted-push` | `scripts/tests/test_with_ci_base.py::test_pull_request_overrides_trusted_push_mode` | L123-L144 |
| Boundary / Isolation | Distinct untrusted PR runs do not share image tag | `scripts/tests/test_with_ci_base.py::test_distinct_untrusted_pr_runs_do_not_share_image_tag` | L147-L176 |
| Negative / Error Masking | `_do_build` does not mask `docker build` failure | `scripts/tests/test_with_ci_base.py::test_do_build_does_not_mask_docker_build_failure` | L179-L195 |
| Negative / Injection | Rejects unsafe env vars fail-closed | `scripts/tests/test_with_ci_base.py::test_rejects_unsafe_env_vars_fail_closed` | L218-L240 |
| Positive / Hardening | Container hardening flags and no `/usr/bin/ssh-keygen` overwrite | `scripts/tests/test_with_ci_base.py::test_container_hardening_flags_and_no_ssh_keygen_overwrite` | L243-L294 |
| Boundary / Concurrency | Concurrent same-PR run builds once under local `flock` | `scripts/tests/test_with_ci_base.py::test_concurrent_same_pr_run_builds_once_under_local_flock` | L297-L326 |

## Verification Proof Summary

- **`docs/qa/KAN-972/unit-test-results.txt`:** `74 passed in 4.87s` across all 5 modified test files (`pytest --noconftest -v -W error`), literal `EXIT=0`.
- **`docs/qa/KAN-972/build-check.txt`:** `bash -n scripts/ci/with_ci_base.sh`, `shellcheck:v0.9.0`, SHA-pinned `actionlint` (zero warnings on both `.forgejo/workflows/ci.yml` and `.forgejo/workflows/release.yml`), and full `make check` 7/7 (`ruff check .`, `ruff format --check .` on `5117` files, `mypy` on `1963` source files, `lint-imports` `2 kept, 0 broken`, `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, `database.migrations.cli check-migrations --static-only` on `139` migrations with single head `p6_72_customizable_rework_breaker_bounds`), all `STEP_EXIT=0` and literal `EXIT=0`.
- **`docs/qa/KAN-972/git-diff.patch`:** Scoped diff against `d017d4688` across all 10 KAN-972/SC2174 files (`2775` lines, blob headers `776a94aa9` for `ci.yml` and `f1a7828a7` for `release.yml`, `STALE_MKDIR=0`).
- **`docs/qa/KAN-972/changed-files-manifest.txt`:** SHA-256 manifest of all 10 source/test/doc files plus all 7 QA packet files (`17` entries), verified via `docs/qa/KAN-972/manifest-verify.txt` (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).
