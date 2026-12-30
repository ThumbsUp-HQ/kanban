# KAN-972 Verification Packet (SEC-CICD-001)

Ticket: `KAN-972` (`[SEC-CICD-001] Restrict trusted-push Runner inferrence1 to main and Fail Closed in with_ci_base.sh`)
Branch: `feat/KAN-972` (forked from `047e3fcd9`)

## Turn-1 Primary Source Files

- `scripts/ci/with_ci_base.sh:1-222`
- `.github/actionlint.yaml:1-5`
- `.forgejo/workflows/ci.yml:1-47`
- `.forgejo/workflows/ci.yml:72-114`
- `.forgejo/workflows/ci.yml:585-650`

Turn-1 line total: `383` lines (`<= 420`).

## Summary of Changes

1. **Main-Only `trusted-push` / `inferrence1` / `DASH_TOKEN` Routing (`.forgejo/workflows/ci.yml`, `.github/actionlint.yaml`, `docs/CI.md`):**
   - Preserved `on.push.branches: ["**"]` with zero `tags:` or `tags-ignore:` keys (avoiding Forgejo's `tags-ignore` bug from `b5573207c`) and updated `docs/CI.md:5`.
   - Restricted `CI_RUNNER_SANDBOX_MODE=trusted-push`, `runs-on: ["inferrence1"]`, `DASH_TOKEN` upload steps, and `coverage-gate` (`kanban-ci-cov` writes) strictly to `github.event_name == 'push' && github.ref == 'refs/heads/main'`. Non-`main` branch pushes and all `pull_request` events route to `["ephemeral-pr-sandbox"]` with `CI_RUNNER_SANDBOX_MODE=ephemeral-pr` and zero `DASH_TOKEN`.
   - Declared `ephemeral-pr-sandbox` alongside `inferrence1` in `.github/actionlint.yaml`.
   - Scoped `/ci-cov` paths and `docker-build` image tags by `${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}` so concurrent or cross-branch runs cannot tamper with or delete each other's artifacts.
2. **Fork-PR SHA-Bound Approval and Trusted Gate Execution (`.forgejo/workflows/ci.yml`):**
   - Replaced bare unpinned `ci:approved` label checks with `format('ci:ok:{0}', github.event.pull_request.head.sha)` and blocked fork PR execution on `synchronize`.
   - Added `clear-stale-ci-approval` (`runs-on: ["ephemeral-pr-sandbox"]`, zero `actions/checkout`, no `DASH_TOKEN`) to remove stale `ci:approved*` and non-current `ci:ok:*` labels best-effort via Forgejo REST API on `pull_request` `synchronize`.
   - Extracted and executed `secret_scan_gate.py`, `python_dep_audit.py`, and `run_trivy_gate.py` (plus `security/openvex.json` and `.secret-scan-baseline.json`) from regex-validated `PR_BASE_SHA` on `pull_request` runs instead of untrusted PR workspace scripts.
3. **Fail-Closed Sandbox Mode and Container Hardening (`scripts/ci/with_ci_base.sh`, `scripts/ci/local_parallel_gate.py`):**
   - Validated `CI_RUNNER_SANDBOX_MODE`, `GITHUB_ACTIONS`, `GITHUB_RUN_ID`, `GITHUB_RUN_ATTEMPT`, `KB_TEST_PGHOST`, `KB_TEST_PGSOCKET_DIR`, `KB_TEST_DB_PREFIX`, `COVERAGE_FILE`, `CI_LOCK_DIR`, and `WORKDIR_PATH` fail-closed.
   - Defaulted unknown `CI_RUNNER_SANDBOX_MODE` (and unset mode under `CI=true`/`GITHUB_ACTIONS=true`/`GITHUB_EVENT_NAME`) fail-closed to `_IS_UNTRUSTED_PR=1`; `GITHUB_EVENT_NAME=pull_request` always forces `_IS_UNTRUSTED_PR=1`.
   - Removed `|| docker image inspect "${IMAGE_TAG}"` error masking from `_do_build`.
   - Isolated untrusted PR image tags via `kanban-ci-base-pr:${LOCK_HASH}-${PR_SCOPE}` (hash of run ID, run attempt, SHA, and workspace path), dropped `/usr/bin/ssh-keygen` overwrite in favor of `PATH`, and added `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--pids-limit=2048`, tmpfs mounts (`/tmp`, `/run`, `/root`), and anonymous writable `-v /opt/ci-venv` and `-v /opt/ci-cache/pnpm-store` volumes.
   - Verified `--read-only` + `--cap-drop=ALL` + tmpfs + anonymous volumes live against local `kanban-ci-base:latest` with both `uv sync --locked --no-build-isolation --offline --dry-run` (4.4s) and `pnpm install --frozen-lockfile --ignore-scripts --prefer-offline` (7.8s).
   - Synced `scripts/ci/local_parallel_gate.py` `py-unit-fast` ignore list and `py-kanban-api` targets with `ci.yml` (`mcp/tests/surfaces/test_manage_access_policies_lemmas.py`).
4. **Aligned Adjacent CI Contract Tests (`tests/deploy/test_sec_infra_007.py`, `scripts/tests/test_trivy_gate.py`):**
   - Updated `tests/deploy/test_sec_infra_007.py:70,110,113` to assert `coverage-gate.if` requires `refs/heads/main`, dual-runner `runs-on` gates `inferrence1` on `refs/heads/main`, `clear-stale-ci-approval` runs on `ephemeral-pr-sandbox` on `synchronize`, and fork PRs enforce SHA-bound `ci:ok:<head-sha>` + `action != 'synchronize'`.
   - Updated `scripts/tests/test_trivy_gate.py:606-608` to assert run-scoped `--runtime-image` and `--standalone-image` tags containing `-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}`.

## Verification Proof Artifacts

- `docs/qa/KAN-972/unit-test-results.txt` - verbatim `pytest` sweep (`tests/deploy --ignore=tests/deploy/test_standalone_container.py scripts/tests kanban/tests/ci -q -W error`): `553 passed in 56.81s`, `scripts/ci/local_parallel_gate.py` `98%` branch coverage. (The single `@pytest.mark.container` test `tests/deploy/test_standalone_container.py` is excluded in CI and requires a live standalone container.)
- `docs/qa/KAN-972/build-check.txt` - verbatim `bash -n`, `shellcheck`, SHA-pinned `actionlint`, `ruff check`, `ruff format --check`, `mypy` (6 files), and `scripts.check_no_dashes --all` output (all exit `0`).
- `docs/qa/KAN-972/ui-specialist-review.md` - `N/A - Non-UI Ticket`.
- Full repository diff archived at `docs/qa/KAN-972/git-diff.patch` (not listed in Turn-1 primary sources).
